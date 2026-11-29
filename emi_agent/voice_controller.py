"""Async voice turns without importing audio libraries or mutating state in threads."""

import asyncio
import json
import re
import time
from pathlib import Path

from .errors import ProviderError
from .identity import DIGITS, redact_speech, verification_digits
from .observability import event, log_context, trace_turn


def spoken(text):
    return text.replace("please enter", "please say").replace("Please enter", "Please say").replace("type /stop", "say stop")


def voice_input(text, *, verifying=False):
    value = text.strip().lower().rstrip(".!?")
    if re.fullmatch(r"(?:please )?(?:stop(?: calling)?|end (?:the )?call|goodbye)(?: please)?", value):
        return "/stop"
    return verification_digits(text) if verifying else text


_FILLER = re.compile(r"(?:m+h*m*|h+m+|u+h+|u+m+|e+r+m*|a+h+|o+h+)")


def is_backchannel(text, extra=()):
    """True for filler-only utterances such as 'mhmm' or 'uh huh'.

    Real answers (yes, no, okay, sure) are never fillers; add other phrases to
    `extra` (lowercase, whole-utterance matches) through VOICE_BACKCHANNEL_WORDS.
    """
    value = re.sub(r"[^a-z\s]", " ", text.lower().replace("-", " "))
    value = " ".join(value.split())
    if not value:
        return False
    if value in extra:
        return True
    value = re.sub(r"\buh ?huh\b", "uh", value)
    words = value.split()
    return len(words) <= 3 and all(_FILLER.fullmatch(word) for word in words)


class VoiceController:
    def __init__(self, call):
        self.call = call
        self.backchannel_phrases = frozenset()
        self._lock = asyncio.Lock()
        self._revision = 0
        self._pending = None
        self._saved = None
        self.closed = False
        self.events = []

    @property
    def opening(self):
        return spoken(self.call.opening)

    @property
    def done(self):
        return self.closed or self.call.done

    @property
    def busy(self):
        return self._pending is not None

    def interrupt(self):
        """A new speech onset makes pending classification obsolete."""
        self._revision += 1
        if self._pending and not self._pending.done():
            with log_context(call_id=self.call.call_id):
                event("voice", "voice.turn_cancel_requested")
            self._pending.cancel()

    @trace_turn("voice")
    async def respond(self, text):
        async with self._lock:
            if self.done:
                return ""
            revision = self._revision
            started = time.perf_counter()
            self._pending = asyncio.current_task()
            try:
                text = voice_input(text, verifying=self.call.stage in ("lookup", "verify"))
                reply = self.call.local_step(text)
                if reply is None:
                    context = self.call.context()
                    safe_text = self.call.safe_input(text)
                    try:
                        decision = await asyncio.to_thread(self.call.interpreter.interpret, safe_text, context)
                    except ProviderError:
                        if self.closed or revision != self._revision:
                            return ""
                        reply = self.call.provider_failed()
                    else:
                        if self.closed or revision != self._revision:
                            return ""
                        if self.call.should_search_knowledge(decision):
                            try:
                                result = await asyncio.wait_for(asyncio.to_thread(
                                    self.call.knowledge.answer, safe_text, brief=True), timeout=15)
                            except (ProviderError, ValueError, OSError, asyncio.TimeoutError):
                                if self.closed or revision != self._revision:
                                    return ""
                                reply = self.call.knowledge_failed()
                            else:
                                if self.closed or revision != self._revision:
                                    return ""
                                reply = self.call.knowledge_reply(result)
                        else:
                            # No await between freshness checking and trusted actions.
                            reply = self.call.apply(decision)
                self.call.events.append({"turn": len(self.call.events) + 1,
                                         "voice_turn_processing_seconds": round(time.perf_counter() - started, 4)})
                return spoken(reply)
            finally:
                self._pending = None

    def shutdown(self):
        self.closed = True
        self.interrupt()

    def save(self, directory):
        if self._saved:
            return self._saved
        path = Path(directory) / (self.call.call_id + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        record = self.call.record()
        record["evidence"] = "voice adapter run; not proof of audible quality or successful delivery"
        record["voice_events"] = self.events
        with path.open("x", encoding="utf-8") as output:
            json.dump(record, output, indent=2)
            output.write("\n")
        path.chmod(0o600)
        self._saved = path
        return path
