"""Async voice turns without importing audio libraries or mutating state in threads."""

import asyncio
import json
import logging
import random
import re
import time
import unicodedata
from pathlib import Path

from .errors import ProviderError
from .language import HINDI_FILLERS, normalize_language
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


def _norm(text):
    """Case-folded text without punctuation. Keeps Devanagari vowel signs, unlike a \\w filter."""
    kept = "".join(ch for ch in text.casefold() if not unicodedata.category(ch).startswith("P"))
    return " ".join(kept.split())


FILLERS = (
    "One moment while I check that.",
    "Just a second, I'm looking into that.",
    "Bear with me for a moment.",
    "Let me check that for you.",
    "Give me a moment, please.",
    "One second, I'm on it.",
    "Thanks for waiting, almost there.",
)


class VoiceController:
    def __init__(self, call):
        self.call = call
        self._last_filler = None
        self.language = "en"          # language of the reply being prepared or last spoken
        self.translator = None        # HindiTranslator; None disables Hindi replies
        self._asr_languages = []
        # Transcript gathering: finals are joined until the caller is quiet, then handled once.
        self.gather_quiet = 2.0       # seconds without a transcript or speech before the turn is processed
        self.gather_max = 8.0         # hard cap, counted from the first transcript of the turn
        self.finals = []              # (monotonic time, text) of final transcripts not yet handled
        self.processing = False       # True from the end of gathering until the reply is queued
        self.user_speaking = False
        self._activity = 0.0
        self._processed = []          # normalized text of recently handled turns
        self._late = []               # normalized text of transcripts dropped as late
        self.backchannel_phrases = frozenset()
        self._lock = asyncio.Lock()
        self._revision = 0
        self._pending = None
        self._saved = None
        self.closed = False
        self.events = []

    @property
    def hindi_enabled(self):
        return self.translator is not None

    def note_asr_language(self, code):
        """Remember the language Deepgram heard in a final transcript of the current turn."""
        language = normalize_language(code)
        if language:
            self._asr_languages.append(language)

    def note_final(self, text, language=None):
        """A final transcript arrived. One that arrives while a turn is being processed is late and dropped."""
        if self.processing:
            self._late = (self._late + [_norm(text)])[-6:]
            self.events.append({"event": "late_transcript_ignored"})
            event("turn", "turn.late_transcript_ignored", characters=len(text))
            return
        self.finals.append((time.monotonic(), text))
        if language:
            self.note_asr_language(language)

    def note_user_state(self, state):
        self.user_speaking = state == "speaking"
        self._activity = time.monotonic()

    def is_consumed(self, text):
        """True for a turn the SDK delivers after its words were already gathered or dropped as late."""
        value = _norm(text)
        return not value or any(value in done for done in self._processed + self._late)

    async def gather(self, text):
        """Wait until the caller has been quiet for `gather_quiet` seconds, then return all finals joined.

        Without any buffered final (for example in tests) the SDK's own text is used and nothing waits.
        """
        started = time.monotonic()
        count = len(self.finals)
        if self.finals:
            first = self.finals[0][0]
            while True:
                now = time.monotonic()
                if now >= first + self.gather_max:
                    break
                last = max(self.finals[-1][0], self._activity)
                if not self.user_speaking and now >= last + self.gather_quiet:
                    break
                await asyncio.sleep(0.05)
            count = len(self.finals)
        combined = " ".join(part.strip() for _, part in self.finals if part.strip())
        if _norm(text) not in _norm(combined):
            combined = (text.strip() + " " + combined).strip()
        self.finals = []
        self.processing = True
        self._processed = (self._processed + [_norm(combined)])[-6:]
        event("turn", "turn.gathered", fragments=count, characters=len(combined),
              waited_ms=round((time.monotonic() - started) * 1000, 1))
        return combined

    def end_processing(self):
        self.processing = False

    def begin_turn(self):
        """Pick this turn's language from its transcripts. Hindi is used only for a turn that was Hindi."""
        heard, self._asr_languages = self._asr_languages, []
        self.language = "hi" if self.hindi_enabled and "hi" in heard else "en"
        if "hi" in heard:
            self.call.record_turn_language("hi")
        return self.language

    async def localize(self, reply):
        """Render an approved reply in this turn's language; fall back to English on any failure."""
        request, self.call.language_request = self.call.language_request, None
        if request == "en":
            self.language = "en"
        elif request == "hi" and self.hindi_enabled:
            self.language = "hi"
        if self.language != "hi" or not reply:
            return reply
        try:
            hindi = await asyncio.wait_for(asyncio.to_thread(self.translator.translate, reply), timeout=8)
        except (ProviderError, asyncio.TimeoutError):
            self.language = "en"
            self.events.append({"event": "hindi_translation_failed"})
            event("voice", "voice.hindi_fallback_english", level=logging.WARNING)
            return reply
        self.events.append({"event": "reply_language", "language": "hi"})
        return hindi

    def next_filler(self):
        """Random wait notice, never the same one twice in a row."""
        if self.language == "hi":
            choice = random.choice([f for f in HINDI_FILLERS if f != self._last_filler])
            self._last_filler = choice
            return choice
        choice = random.choice([f for f in FILLERS if f != self._last_filler])
        self._last_filler = choice
        return choice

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
                self.call.remember_unless_repeat(text, reply)
                return await self.localize(spoken(reply))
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
