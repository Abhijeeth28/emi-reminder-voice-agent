"""Microphone/speaker LiveKit console entrypoint. Imports SDK only at startup."""

import asyncio
import contextlib
import importlib.metadata
import inspect
import json
import logging
import os
import re
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from uuid import uuid4

from .config import ConfigError, LLMSettings, SpeechSettings, number
from .console_support import audio_levels_provider, legacy_shutdown_guard, stop_session_audio
from .engine import Call, MockPayments, borrowers
from .errors import ProviderError
from .language import HindiTranslator, TTSVoice
from .llm import LLMClient
from .observability import configure_logging, event, log_context
from .provider import create_interpreter, load_env
from .rag import call_knowledge
from .speech import speech_providers
from .voice_controller import VoiceController, is_backchannel
from .widget import CallWidget


def say(session, controller, text, *, reason, **kwargs):
    """Log accepted TTS input, not a claim that audio reached the speaker."""
    with log_context(call_id=controller.call.call_id,
                     verification_secrets=controller.call.verification_secrets):
        hook = getattr(controller, "voice_hook", None)
        if hook is not None:
            hook(controller.language)
        try:
            handle = session.say(text, **kwargs)
        except Exception as error:
            event("tts", "tts.queue_failed", level=logging.ERROR, reason=reason, error_type=type(error).__name__)
            raise
        event("tts", "tts.queued", reason=reason, characters=len(text))
        event("tts", "tts.text", level=logging.DEBUG, content=text, reason=reason)
        if callable(getattr(handle, "add_done_callback", None)):
            started = time.monotonic()
            timer = asyncio.get_running_loop().call_later(
                30, lambda: event("tts", "tts.playout_pending", level=logging.WARNING, reason=reason,
                                  elapsed_seconds=30))
            def finished(speech):
                timer.cancel()
                error = speech.exception()
                status = "failed" if error is not None else "interrupted" if speech.interrupted else "finished"
                event("tts", "tts.playout_" + status,
                      level=logging.WARNING if error is not None else logging.INFO,
                      reason=reason, elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                      error_type=type(error).__name__ if error is not None else None)
            handle.add_done_callback(finished)
        return handle


async def finish_closing_speech(handle, timeout=30):
    """Await SDK playout before intentional shutdown, with a bounded provider wait."""
    wait = getattr(handle, "wait_for_playout", None)
    if not callable(wait):
        return True
    pending = wait()
    if not inspect.isawaitable(pending):
        return True
    try:
        await asyncio.wait_for(pending, timeout)
        error = getattr(handle, "exception", None)
        return not callable(error) or error() is None
    except asyncio.TimeoutError:
        event("tts", "tts.playout_timeout", level=logging.WARNING, reason="closing", timeout_seconds=timeout)
        return False
    except Exception as error:
        event("tts", "tts.playout_failed", level=logging.WARNING, reason="closing", error_type=type(error).__name__)
        return False


def turn_handling_options():
    """Decide end of turn from the speech itself, not only a silence timer.

    The SDK's local `v1-mini` audio detector covers Hindi and English. The minimum delay
    still merges pauses inside one mixed-language sentence. VOICE_TURN_DETECTOR=vad turns
    the model off. Preemptive generation stays off until turns are stable.
    """
    options = {"turn_detection": "vad",
               "endpointing": {"min_delay": number(os.environ, "VOICE_MIN_ENDPOINTING_SECONDS", 0.5, 0.3, 3.0),
                               "max_delay": number(os.environ, "VOICE_MAX_ENDPOINTING_SECONDS", 4.0, 1.0, 10.0)},
               "preemptive_generation": {"enabled": False},
               "interruption": {"enabled": True, "mode": "vad"}}
    if os.environ.get("VOICE_TURN_DETECTOR", "model").strip().lower() != "vad":
        try:
            from livekit.agents import inference
            options["turn_detection"] = inference.TurnDetector(version="v1-mini")
        except Exception as error:  # keep the call working on the silence timer
            event("voice", "voice.turn_detector_unavailable", level=logging.WARNING,
                  error_type=type(error).__name__)
    return options


def startup_error(error, phase):
    """Keep startup diagnostics while removing configured credentials."""
    detail = ("Provider initialization failed; verify its settings and connectivity."
              if isinstance(error, ProviderError) else str(error))
    for name, value in os.environ.items():
        if value and any(marker in name.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            detail = detail.replace(value, "[redacted]")
    detail = re.sub(r"(?i)bearer\s+\S+", "Bearer [redacted]", detail)
    detail = " ".join(detail.split())[:500]
    return "Voice failed during %s (%s): %s" % (phase, type(error).__name__, detail)


def readiness(*, network=False):
    """No inference or audio capture. Network checks resolve DNS only."""
    checks = [{"check": "Python 3.11", "ok": sys.version_info[:2] == (3, 11)}]
    try:
        llm = LLMSettings.from_env()
        LLMClient(llm)
        checks.append({"check": "selected LLM configuration", "ok": True})
        asr, tts = SpeechSettings.from_env("ASR"), SpeechSettings.from_env("TTS")
        for kind, settings in (("ASR", asr), ("TTS", tts)):
            speech_providers.adapter(settings).validate(settings)
            checks.append({"check": kind + " credentials", "ok": True})
        distributions = {"livekit-agents", "sounddevice", "livekit-plugins-silero",
                         "livekit-plugins-" + asr.provider, "livekit-plugins-" + tts.provider}
        for package in sorted(distributions):
            try:
                importlib.metadata.version(package)
                installed = True
            except importlib.metadata.PackageNotFoundError:
                installed = False
            checks.append({"check": package, "ok": installed})
        if network:
            hosts = {"LLM": {"ifm": "api.ifm.ai", "groq": "api.groq.com", "xai": "api.x.ai", "openai": "api.openai.com"}[llm.provider]}
            for kind, settings in (("ASR", asr), ("TTS", tts)):
                hosts[kind] = ("api.deepgram.com" if settings.provider == "deepgram" else
                               settings.region + (".stt.speech.microsoft.com" if kind == "ASR" else ".tts.speech.microsoft.com"))
            for label, host in hosts.items():
                try:
                    socket.getaddrinfo(host, 443)
                    resolved = True
                except socket.gaierror:
                    resolved = False
                checks.append({"check": label + " DNS only (not authentication)", "ok": resolved})
    except (ConfigError, ProviderError, KeyError, AttributeError):
        checks.append({"check": "provider settings; inspect .env and provider docs", "ok": False})
    return checks


def build_agent_class(agents):
    """Kept injectable so the hook contract can be checked without audio packages."""
    class ReminderAgent(agents.Agent):
        def __init__(self, controller):
            super().__init__(instructions="Use the backend reminder controller. Never generate account information independently.")
            self.controller = controller

        async def on_enter(self):
            say(self.session, self.controller, self.controller.opening, reason="opening", add_to_chat_ctx=False)

        async def on_user_turn_completed(self, turn_ctx, new_message):
            with log_context(call_id=self.controller.call.call_id, turn_id=uuid4().hex[:12],
                             verification_secrets=self.controller.call.verification_secrets):
                await self.handle_turn(new_message)

        async def handle_turn(self, new_message):
            text = new_message.text_content or ""
            # The backend keeps no raw verification value in persistent chat context. Redact every
            # SDK turn, including fragments that are dropped below.
            new_message.content = (["[unverified turn redacted]"] if not self.controller.call.result.verified else
                                   [self.controller.call.safe_input(text)])
            if is_backchannel(text, self.controller.backchannel_phrases):
                # Filler only: no LLM call, no state change, pending turns keep running.
                self.controller.events.append({"event": "backchannel_ignored"})
                event("turn", "turn.backchannel_ignored", characters=len(text))
                raise agents.StopResponse()
            if self.controller.is_consumed(text):
                # The SDK split one utterance into several turns. Its words were already handled.
                self.controller.events.append({"event": "fragment_already_handled"})
                event("turn", "turn.fragment_already_handled", characters=len(text))
                raise agents.StopResponse()
            text = await self.controller.gather(text)
            try:
                await self.process_gathered(text)
            finally:
                self.controller.end_processing()
            raise agents.StopResponse()

        async def process_gathered(self, text):
            self.controller.begin_turn()

            async def delayed_notice():
                await asyncio.sleep(1.5)
                say(self.session, self.controller, self.controller.next_filler(),
                    reason="slow_response_notice", add_to_chat_ctx=False)

            notice = asyncio.create_task(delayed_notice())
            try:
                reply = await self.controller.respond(text)
            finally:
                notice.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await notice
            if reply:
                handle = say(self.session, self.controller, reply, reason="reply",
                             allow_interruptions=True, add_to_chat_ctx=False)
            self.controller.end_processing()
            if self.controller.done:
                drained = await finish_closing_speech(handle) if reply else True
                self.session.shutdown(drain=drained)
            # All responses are backend-controlled. The caller raises StopResponse so the SDK
            # does not run its default LLM generation.

    return ReminderAgent


async def run_session(ctx, agents, silero):
    # Worker processes/threads must configure their own application handler too.
    configure_logging()
    settings = LLMSettings.from_env()
    borrower_mode = os.environ.get("VOICE_BORROWER_MODE", "lookup").strip().lower()
    if borrower_mode not in ("lookup", "fixed"):
        raise ConfigError("VOICE_BORROWER_MODE must be lookup or fixed.")
    borrower_id = os.environ.get("VOICE_BORROWER_ID", "B001") if borrower_mode == "fixed" else None
    data = borrowers()
    if borrower_mode == "fixed" and borrower_id not in data:
        raise ConfigError("VOICE_BORROWER_ID is not in the fictional borrower dataset.")
    silence = number(os.environ, "VOICE_SILENCE_SECONDS", 20, 5, 120)
    payment_mode = os.environ.get("VOICE_PAYMENT_MODE", "success")
    if payment_mode not in ("success", "failure", "timeout"):
        raise ConfigError("VOICE_PAYMENT_MODE must be success, failure, or timeout.")
    asr_settings, tts_settings = SpeechSettings.from_env("ASR"), SpeechSettings.from_env("TTS")
    # Hindi turns need ASR that can hear Hindi and a TTS voice we can switch per utterance.
    hindi_enabled = (os.environ.get("VOICE_HINDI", "true").strip().lower() != "false"
                     and asr_settings.language.split("-")[0].lower() in ("multi", "hi")
                     and tts_settings.provider == "azure")
    call = Call(data[borrower_id] if borrower_id is not None else None,
                create_interpreter(settings), datetime.now(ZoneInfo("Asia/Kolkata")),
                MockPayments(payment_mode), knowledge=call_knowledge(settings), borrower_records=data,
                languages=("english", "hindi") if hindi_enabled else ("english",))
    controller = VoiceController(call)
    controller.gather_quiet = number(os.environ, "VOICE_GATHER_QUIET_SECONDS", 0.7, 0.0, 10.0)
    controller.gather_max = number(os.environ, "VOICE_GATHER_MAX_SECONDS", 8.0, 1.0, 30.0)
    controller.backchannel_phrases = frozenset(
        " ".join(item.lower().split()) for item in os.environ.get("VOICE_BACKCHANNEL_WORDS", "").split(",")
        if item.strip())
    with log_context(call_id=call.call_id):
        event("voice", "voice.session_configured", llm_provider=settings.provider, llm_model=settings.model,
              llm_fallback=(settings.fallback.provider + "/" + settings.fallback.model) if settings.fallback else "disabled",
              llm_fallback_after_seconds=settings.fallback_after if settings.fallback else None,
              borrower_mode=borrower_mode, borrower_id=borrower_id, borrower_dataset="emi_agent/data/borrowers.json",
              asr=asr_settings.public(), tts=tts_settings.public(), hindi_enabled=hindi_enabled,
              knowledge_enabled=call.knowledge is not None)
    resources = []
    tasks = []
    closed = asyncio.Event()
    saved = False
    session = None
    widget = None

    async def cleanup():
        nonlocal saved
        if saved:
            return
        saved = True
        controller.shutdown()
        if widget is not None:
            await asyncio.to_thread(widget.stop)
        if session is not None:
            await asyncio.to_thread(stop_session_audio, session)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if session is not None:
            with contextlib.suppress(Exception):
                await session.aclose()
        try:
            path = controller.save(os.environ.get("VOICE_OUTPUT_DIR", "runs"))
            with log_context(call_id=call.call_id):
                event("voice", "voice.outcome_saved", path=str(path), outcome=call.result.outcome)
        finally:
            for component in reversed(resources):
                with contextlib.suppress(Exception):
                    await component.aclose()

    ctx.add_shutdown_callback(cleanup)
    phase = "ASR initialization"
    try:
        asr = speech_providers.create_asr(asr_settings)
        resources.append(asr)
        phase = "TTS initialization"
        tts = speech_providers.create_tts(tts_settings)
        resources.append(tts)
        if hindi_enabled:
            switcher = TTSVoice(tts, tts_settings.provider, (tts_settings.voice, tts_settings.language),
                                (os.environ.get("TTS_HINDI_VOICE", "hi-IN-SwaraNeural").strip(),
                                 os.environ.get("TTS_HINDI_LANGUAGE", "hi-IN").strip()))
            if switcher.available:
                controller.translator = HindiTranslator(LLMClient(settings))
                controller.voice_hook = switcher.set
            else:
                event("voice", "voice.hindi_unavailable", level=logging.WARNING, reason="tts_not_switchable")
        phase = "VAD model loading"
        vad = silero.VAD.load()
        resources.append(vad)
        phase = "LiveKit session construction"
        session = agents.AgentSession(stt=asr, tts=tts, vad=vad, llm=None,
            turn_handling=turn_handling_options(),
            user_away_timeout=None)
        last_activity = time.monotonic()
        if os.environ.get("VOICE_WIDGET", "false").strip().lower() == "true":
            loop = asyncio.get_running_loop()

            def end_from_widget():
                def stop():
                    controller.events.append({"event": "call_ended_from_widget"})
                    call.note("Call ended from the local widget.")
                    controller.interrupt()
                    session.shutdown(drain=False)
                loop.call_soon_threadsafe(stop)

            widget = CallWidget(end_from_widget, audio_levels_provider(),
                                int(number(os.environ, "VOICE_WIDGET_PORT", 8765, 1024, 65535, integer=True)))
            widget.start(open_window=os.environ.get("VOICE_WIDGET_OPEN", "true").lower() != "false")
        phase = "session event registration"

        @session.on("user_input_transcribed")
        def transcript(transcription):
            if not transcription.is_final and os.environ.get("AGENT_LOG_ASR_INTERIM", "false").lower() != "true":
                return
            with log_context(call_id=call.call_id, verification_secrets=call.verification_secrets,
                             unverified=not call.result.verified):
                level = logging.INFO if transcription.is_final else logging.DEBUG
                event("asr", "asr.transcript", level=level, final=transcription.is_final,
                      characters=len(transcription.transcript), language=transcription.language)
                event("asr", "asr.text", level=logging.DEBUG, content=transcription.transcript,
                      final=transcription.is_final)
                if transcription.is_final:
                    controller.note_final(transcription.transcript, transcription.language)

        @session.on("user_state_changed")
        def user_state(event):
            nonlocal last_activity
            last_activity = time.monotonic()
            if widget is not None:
                widget.update(user=event.new_state)
            controller.note_user_state(event.new_state)
            if event.new_state == "speaking":
                if session.agent_state == "speaking":
                    controller.events.append({"event": "user_speech_over_agent_output"})

        @session.on("agent_state_changed")
        def agent_state(state_event):
            nonlocal last_activity
            last_activity = time.monotonic()
            if widget is not None:
                widget.update(agent=state_event.new_state)
            with log_context(call_id=call.call_id):
                event("voice", "voice.agent_state", level=logging.DEBUG, state=state_event.new_state)

        @session.on("close")
        def on_close(event):
            closed.set()
            # End the LiveKit job after the session (including its goodbye) closes.
            shutdown = getattr(ctx, "shutdown", None)
            if shutdown is not None:
                shutdown(reason="Voice session closed")

        @session.on("error")
        def on_error(error_event):
            # Avoid persisting exception reprs that may contain provider/transcript data.
            controller.events.append({"event": "session_provider_error"})
            with log_context(call_id=call.call_id):
                event("voice", "voice.provider_error", level=logging.ERROR,
                      error_type=type(error_event.error).__name__, recoverable=getattr(error_event.error, "recoverable", False))
            if not getattr(error_event.error, "recoverable", False):
                if call.result.outcome == "incomplete":
                    call.result.outcome = "technical_failure"
                call.note("Voice provider failure ended the session.")
                session.shutdown(drain=False)

        async def silence_watchdog():
            nonlocal last_activity
            while not controller.done:
                await asyncio.sleep(1)
                if controller.busy or session.user_state == "speaking" or session.agent_state in ("speaking", "thinking"):
                    continue
                if time.monotonic() - last_activity >= silence:
                    reply = await controller.respond("")
                    last_activity = time.monotonic()
                    if reply:
                        say(session, controller, reply, reason="silence", add_to_chat_ctx=False)
                    if controller.done:
                        session.shutdown(drain=True)

        Agent = build_agent_class(agents)
        phase = "LiveKit session startup"
        await session.start(room=ctx.room, agent=Agent(controller))
        phase = "active voice session"
        if widget is not None:
            widget.update(connected=True)
        tasks.append(asyncio.create_task(silence_watchdog()))
        # LiveKit owns the job lifetime after startup. Waiting here for close would
        # deadlock shutdown: the SDK waits for entrypoint return before closing it.
        if closed.is_set():
            await cleanup()
    except asyncio.CancelledError:
        call.note("Voice startup cancelled; no further intent inferred.")
        await cleanup()
        raise
    except Exception as error:
        if call.result.outcome == "incomplete":
            call.result.outcome = "technical_failure"
        call.note("Voice initialization or session failed; no success inferred.")
        controller.events.append({"event": "session_failure", "stage": phase,
                                  "error_type": type(error).__name__})
        # Active-session errors may include user speech; only startup errors show details.
        message = (startup_error(error, phase) if phase != "active voice session" else
                   "Voice session failed (%s); check provider connectivity and audio devices." % type(error).__name__)
        with log_context(call_id=call.call_id):
            event("voice", "voice.session_failed", level=logging.ERROR, stage=phase,
                  error_type=type(error).__name__)
        await cleanup()
        raise ProviderError(message) from None


def main():
    load_env()
    try:
        configure_logging()
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    # LiveKit's CLI calls this level "warn"; accept Python's spelling too.
    for index, argument in enumerate(sys.argv):
        if argument == "--log-level" and index + 1 < len(sys.argv):
            if sys.argv[index + 1].lower() == "warning":
                sys.argv[index + 1] = "warn"
        elif argument.lower() == "--log-level=warning":
            sys.argv[index] = "--log-level=warn"
    if os.environ.get("LIVEKIT_LOG_LEVEL", "").lower() == "warning":
        os.environ["LIVEKIT_LOG_LEVEL"] = "warn"
    if "--widget" in sys.argv:
        sys.argv.remove("--widget")
        os.environ["VOICE_WIDGET"] = "true"
    if "--check" in sys.argv:
        checks = readiness(network="--network" in sys.argv)
        print(json.dumps({"checks": checks, "microphone_tested": False,
                          "provider_authentication_tested": False}, indent=2))
        return 0 if all(item["ok"] for item in checks) else 2
    if sys.version_info[:2] != (3, 11):
        print("Voice requires Python 3.11. Create a voice venv and install requirements-voice.txt.", file=sys.stderr)
        return 2
    try:
        from livekit import agents
        from livekit.plugins import silero
        # Plugin imports register with LiveKit and must happen before its worker
        # thread starts. Model objects still belong to the worker's async loop.
        speech_providers.preload(SpeechSettings.from_env("ASR"), SpeechSettings.from_env("TTS"))
    except ImportError:
        print("Install voice dependencies: python -m pip install -r requirements-voice.txt", file=sys.stderr)
        return 2
    except (ConfigError, ProviderError) as error:
        print(str(error), file=sys.stderr)
        return 2
    logging.getLogger("livekit.agents").setLevel(logging.WARNING)
    server = agents.AgentServer()

    @server.rtc_session(agent_name="lumen-reminder")
    async def entrypoint(ctx):
        await run_session(ctx, agents, silero)

    with legacy_shutdown_guard() if "console" in sys.argv else contextlib.nullcontext():
        agents.cli.run_app(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
