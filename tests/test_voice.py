import asyncio
import contextlib
import importlib.metadata
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from emi_agent.config import LLMSettings
from emi_agent.engine import Call, borrowers
from emi_agent.errors import ProviderError
from emi_agent.provider import Decision, OfflineInterpreter
from emi_agent.voice import build_agent_class, main, readiness, run_session, startup_error
from emi_agent.voice_controller import VoiceController, verification_digits, voice_input


NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class StopReply(Exception):
    pass


class FakeAgent:
    def __init__(self, **kwargs):
        self.session = None


class FakeSession:
    """Framework stand-in: no audio devices, STT, TTS or provider inference."""
    def __init__(self, **kwargs):
        self.options = kwargs
        self.callbacks = {}
        self.said = []
        self.agent_state = "listening"
        self.user_state = "listening"
        self.aclose = AsyncMock()
        self.messages = []

    def on(self, name):
        def register(callback):
            self.callbacks[name] = callback
            return callback
        return register

    def say(self, text, **kwargs):
        self.said.append(text)

    def shutdown(self, **kwargs):
        self.callbacks["close"](SimpleNamespace())

    async def start(self, *, room, agent):
        agent.session = self
        await agent.on_enter()
        for text in ("four eight two one", "I already paid"):
            message = SimpleNamespace(text_content=text, content=[text])
            self.messages.append(message)
            with contextlib.suppress(StopReply):
                await agent.on_user_turn_completed(None, message)


class VoiceControllerTests(unittest.IsolatedAsyncioTestCase):
    def make(self, interpreter=None):
        return VoiceController(Call(borrowers()["B001"], interpreter or OfflineInterpreter(), NOW))

    async def test_spoken_verification_then_reminder_and_stop(self):
        controller = self.make()
        self.assertIn("please say", controller.opening)
        reply = await controller.respond("four, eight, two, one.")
        self.assertTrue(controller.call.result.verified)
        self.assertIn("12,500", reply)
        await controller.respond("please stop.")
        self.assertEqual(controller.call.result.outcome, "stopped")
        self.assertTrue(controller.done)

    async def test_family_and_ambiguous_digit_speech_do_not_unlock_account(self):
        for text in ("I'm her brother, four eight two one", "forty eight twenty one"):
            controller = self.make()
            reply = await controller.respond(text)
            self.assertFalse(controller.call.result.verified)
            self.assertNotIn("12,500", reply)
        self.assertEqual(verification_digits("one two three four five"), "one two three four five")
        self.assertEqual(voice_input("do not stop"), "do not stop")

    async def test_interrupted_inference_never_commits_stale_send(self):
        controller = self.make()
        for text in ("4821", "2026-12-02", "yes"):
            await controller.respond(text)
        started, release, finished = threading.Event(), threading.Event(), threading.Event()

        def delayed(text, context):
            started.set()
            try:
                release.wait(2)
                return Decision("accept_link")
            finally:
                finished.set()

        controller.call.interpreter = SimpleNamespace(interpret=delayed)
        task = asyncio.create_task(controller.respond("yes"))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            controller.interrupt()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            release.set()
            await asyncio.to_thread(finished.wait, 1)
        self.assertEqual(controller.call.payments.receipts, [])
        self.assertFalse(controller.call.result.payment_link_sent)
        await controller.respond("stop please")
        self.assertEqual(controller.call.result.outcome, "stopped")
        self.assertEqual(controller.call.result.promise_to_pay_date, "2026-12-02")

    async def test_spoken_secret_is_not_sent_to_model_or_saved(self):
        seen = []
        def classify(text, context):
            seen.append(text)
            return Decision("already_paid")
        controller = self.make(SimpleNamespace(interpret=classify))
        await controller.respond("4821")
        await controller.respond("my digits were four eight two one and I already paid")
        self.assertNotIn("four eight two one", seen[0])
        self.assertNotIn("4821", seen[0])
        with tempfile.TemporaryDirectory() as directory:
            path = controller.save(directory)
            self.assertEqual(path, controller.save(directory))
            self.assertEqual(len(list(Path(directory).glob("*.json"))), 1)
            content = path.read_text()
            self.assertNotIn("four eight two one", content)
            self.assertNotIn('"phone_last_four"', content)
            self.assertEqual(json.loads(content)["outcome"]["outcome"], "already_paid_reported")

    async def test_silence_and_provider_failure_are_bounded(self):
        silent = self.make()
        await silent.respond("")
        await silent.respond("")
        self.assertTrue(silent.done)
        self.assertFalse(silent.call.result.verified)
        def fail(text, context):
            raise ProviderError("private details")
        controller = self.make(SimpleNamespace(interpret=fail))
        first = await controller.respond("hello")
        second = await controller.respond("hello")
        self.assertNotIn("private details", first + second)
        self.assertNotIn("type /stop", first)
        self.assertTrue(controller.done)
        self.assertEqual(controller.call.result.outcome, "technical_failure")


class VoiceIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_console_preloads_selected_plugins_before_launching_workers(self):
        order = []
        server = SimpleNamespace(rtc_session=lambda **kwargs: lambda fn: fn)
        sdk = SimpleNamespace(AgentServer=lambda: server,
                              cli=SimpleNamespace(run_app=lambda server: order.append("worker")))
        packages = {"livekit": SimpleNamespace(agents=sdk),
                    "livekit.plugins": SimpleNamespace(silero=object())}
        with patch.dict(sys.modules, packages), \
             patch("sys.argv", ["voice", "console"]), \
             patch("sys.version_info", (3, 11)), \
             patch("emi_agent.voice.load_env"), \
             patch.dict(os.environ, {"ASR_PROVIDER": "deepgram", "TTS_PROVIDER": "azure"}), \
             patch("emi_agent.voice.speech_providers.preload", side_effect=lambda *args: order.append("plugins")) as preload:
            self.assertEqual(main(), 0)
        self.assertEqual(order, ["plugins", "worker"])
        self.assertEqual([s.provider for s in preload.call_args.args], ["deepgram", "azure"])

    async def test_startup_diagnostic_identifies_stage_and_removes_credentials(self):
        with patch.dict(os.environ, {"IFM_API_KEY": "private-ifm-value"}):
            message = startup_error(TypeError("unexpected keyword=private-ifm-value; Bearer another-secret"), "LiveKit session startup")
        self.assertIn("LiveKit session startup", message)
        self.assertIn("TypeError", message)
        self.assertIn("unexpected keyword", message)
        self.assertNotIn("private-ifm-value", message)
        self.assertNotIn("another-secret", message)
        self.assertNotIn("raw provider body", startup_error(ProviderError("raw provider body"), "TTS initialization"))

    async def test_sdk_hooks_use_only_controller_and_redact_chat(self):
        agents = SimpleNamespace(Agent=FakeAgent, StopResponse=StopReply)
        controller = VoiceController(Call(borrowers()["B001"], OfflineInterpreter(), NOW))
        agent = build_agent_class(agents)(controller)
        agent.session = SimpleNamespace(say=Mock(), shutdown=Mock())
        await agent.on_enter()
        message = SimpleNamespace(text_content="four eight two one", content=[])
        with self.assertRaises(StopReply):
            await agent.on_user_turn_completed(None, message)
        self.assertTrue(controller.call.result.verified)
        self.assertNotIn("four eight two one", str(message.content))
        self.assertTrue(agent.session.say.called)

    async def test_fake_full_session_closes_resources_and_saves_outcome(self):
        session = FakeSession()
        agents = SimpleNamespace(Agent=FakeAgent, StopResponse=StopReply, AgentSession=Mock(return_value=session))
        silero = SimpleNamespace(VAD=SimpleNamespace(load=Mock(return_value=SimpleNamespace(aclose=AsyncMock()))))
        asr, tts = SimpleNamespace(aclose=AsyncMock()), SimpleNamespace(aclose=AsyncMock())
        ctx = SimpleNamespace(room=object(), add_shutdown_callback=Mock())
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"VOICE_OUTPUT_DIR": directory, "VOICE_BORROWER_ID": "B001"}):
                with patch("emi_agent.voice.create_interpreter", return_value=OfflineInterpreter()), \
                     patch("emi_agent.voice.speech_providers.create_asr", return_value=asr), \
                     patch("emi_agent.voice.speech_providers.create_tts", return_value=tts):
                    await run_session(ctx, agents, silero)
            record = json.loads(next(Path(directory).glob("*.json")).read_text())
            self.assertTrue(record["outcome"]["verified"])
            self.assertEqual(record["outcome"]["outcome"], "already_paid_reported")
            self.assertTrue(any("12,500" in speech for speech in session.said))
            options = agents.AgentSession.call_args.kwargs
            self.assertIsNone(options["llm"])
            self.assertTrue(options["turn_handling"]["interruption"]["enabled"])
            asr.aclose.assert_awaited_once()
            tts.aclose.assert_awaited_once()
            session.aclose.assert_awaited_once()

    async def test_initialization_failure_saves_failure_and_closes_partial_resources(self):
        asr = SimpleNamespace(aclose=AsyncMock())
        ctx = SimpleNamespace(room=object(), add_shutdown_callback=Mock())
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"VOICE_OUTPUT_DIR": directory, "VOICE_BORROWER_ID": "B001"}):
                with patch("emi_agent.voice.create_interpreter", return_value=OfflineInterpreter()), \
                     patch("emi_agent.voice.speech_providers.create_asr", return_value=asr), \
                     patch("emi_agent.voice.speech_providers.create_tts", side_effect=ProviderError("private")):
                    with self.assertRaises(ProviderError) as caught:
                        await run_session(ctx, None, None)
            self.assertNotIn("private", str(caught.exception))
            record = json.loads(next(Path(directory).glob("*.json")).read_text())
            self.assertEqual(record["outcome"]["outcome"], "technical_failure")
            asr.aclose.assert_awaited_once()

    async def test_doctor_has_no_inference_and_no_credentials_in_output(self):
        env = {"LLM_PROVIDER": "ifm", "LLM_MODEL": "test-model", "IFM_API_KEY": "private-ifm",
               "ASR_PROVIDER": "deepgram", "DEEPGRAM_API_KEY": "private-dg",
               "TTS_PROVIDER": "azure", "AZURE_SPEECH_KEY": "private-azure", "AZURE_SPEECH_REGION": "eastus"}
        with patch.dict(os.environ, env, clear=True), \
             patch("emi_agent.voice.importlib.metadata.version", side_effect=importlib.metadata.PackageNotFoundError), \
             patch("urllib.request.urlopen") as send:
            checks = readiness()
        send.assert_not_called()
        self.assertNotIn("private-", json.dumps(checks))
        self.assertTrue(any(not row["ok"] for row in checks))


if __name__ == "__main__":
    unittest.main()
