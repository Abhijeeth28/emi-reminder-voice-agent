import asyncio
import unittest
from datetime import datetime
from unittest.mock import Mock

from emi_agent.engine import Call, borrowers
from emi_agent.errors import ProviderError
from emi_agent.identity import redact_speech, verification_digits
from emi_agent.language import HINDI_FILLERS, HindiTranslator, TTSVoice, normalize_language
from emi_agent.provider import Decision
from emi_agent.voice_controller import VoiceController

NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class Script:
    def __init__(self, *decisions):
        self.decisions = list(decisions)

    def interpret(self, text, context):
        return self.decisions.pop(0)


def controller(*decisions, translator=True, languages=("english", "hindi")):
    call = Call(borrowers()["B001"], Script(*decisions), NOW, languages=languages)
    c = VoiceController(call)
    if translator:
        c.translator = Mock()
        c.translator.translate.side_effect = lambda text: "हिंदी: " + text
    return c


class LanguageCodeTests(unittest.TestCase):
    def test_normalize(self):
        for raw, want in (("hi", "hi"), ("hi-IN", "hi"), ("EN_us", "en"), (None, ""), ("", "")):
            self.assertEqual(normalize_language(raw), want)


class HindiDigitTests(unittest.TestCase):
    def test_hindi_and_devanagari_digits_verify(self):
        for spoken in ("चार आठ दो एक", "char aath do ek", "४८२१", "चार, आठ, दो, एक"):
            self.assertEqual(verification_digits(spoken), "4821", spoken)

    def test_hindi_digits_are_redacted_from_logs(self):
        self.assertNotIn("चार", redact_speech("मेरे अंक चार आठ दो एक हैं", "4821"))

    def test_mixed_hindi_sentence_is_not_a_code(self):
        self.assertEqual(verification_digits("मुझे एक मिनट दीजिए"), "मुझे एक मिनट दीजिए")


class SplitDigitTests(unittest.TestCase):
    def call(self):
        return Call(None, Script(), NOW)

    def test_digits_split_across_two_transcripts_verify(self):
        call = self.call()
        self.assertEqual(call.step("four eight"), "")
        self.assertEqual(call.attempts, 0)
        self.assertIn("Thank you for verifying", call.step("two one"))
        self.assertTrue(call.result.verified)

    def test_hindi_split_digits_verify(self):
        call = self.call()
        self.assertEqual(call.step("चार आठ"), "")
        self.assertIn("Thank you for verifying", call.step("दो एक"))

    def test_non_digit_speech_clears_the_buffer(self):
        call = Call(None, Script(Decision()), NOW)
        call.step("four eight")
        call.step("who are you")  # classified, counts as one failed attempt
        self.assertEqual(call.digit_buffer, "")
        self.assertEqual(call.step("two one"), "")  # starts a new partial, no stale digits

    def test_too_many_digits_still_fail(self):
        call = self.call()
        self.assertIn("couldn't find", call.step("4821 5555"))


class TurnLanguageTests(unittest.TestCase):
    def test_language_follows_each_turn(self):
        c = controller()
        c.note_asr_language("hi")
        self.assertEqual(c.begin_turn(), "hi")
        c.note_asr_language("en")
        self.assertEqual(c.begin_turn(), "en")
        self.assertEqual(c.begin_turn(), "en")  # no transcript: English default

    def test_hindi_segment_anywhere_in_turn_makes_turn_hindi(self):
        c = controller()
        for code in ("en", "hi-IN"):
            c.note_asr_language(code)
        self.assertEqual(c.begin_turn(), "hi")

    def test_hindi_ignored_when_not_enabled(self):
        c = controller(translator=False)
        c.note_asr_language("hi")
        self.assertEqual(c.begin_turn(), "en")

    def test_hindi_turn_is_translated_then_next_turn_is_english(self):
        c = controller(Decision("on_time"), Decision("on_time"))
        c.call.step("4821")
        c.note_asr_language("hi")
        c.begin_turn()
        reply = asyncio.run(c.respond("main time par pay karunga"))
        self.assertTrue(reply.startswith("हिंदी: "))
        self.assertEqual(c.language, "hi")
        c.note_asr_language("en")
        c.begin_turn()
        self.assertFalse(asyncio.run(c.respond("I will pay on time")).startswith("हिंदी"))
        self.assertEqual(c.language, "en")

    def test_translation_failure_falls_back_to_english_voice(self):
        c = controller(Decision("on_time"))
        c.translator.translate.side_effect = ProviderError("down")
        c.call.step("4821")
        c.note_asr_language("hi")
        c.begin_turn()
        reply = asyncio.run(c.respond("kal pay karunga"))
        self.assertNotIn("हिंदी", reply)
        self.assertEqual(c.language, "en")
        self.assertIn({"event": "hindi_translation_failed"}, c.events)

    def test_hindi_request_makes_only_that_reply_hindi(self):
        c = controller(Decision("language", language="Hindi"))
        c.call.step("4821")
        c.note_asr_language("en")  # "Can we speak Hindi?" is heard as English
        c.begin_turn()
        reply = asyncio.run(c.respond("Can we speak in Hindi?"))
        self.assertTrue(reply.startswith("हिंदी: Sure, we can continue in Hindi."))
        self.assertTrue(c.call.result.verified)
        self.assertFalse(c.done)

    def test_filler_matches_turn_language(self):
        c = controller()
        c.language = "hi"
        picks = {c.next_filler() for _ in range(30)}
        self.assertTrue(picks <= set(HINDI_FILLERS))
        self.assertGreater(len(picks), 1)

    def test_hindi_note_recorded_once(self):
        c = controller()
        for _ in range(3):
            c.note_asr_language("hi")
            c.begin_turn()
        self.assertEqual(c.call.result.notes.count("Borrower spoke Hindi."), 1)

    def test_hindi_request_unsupported_without_hindi_stays_phase1(self):
        c = controller(Decision("language", language="Hindi"), translator=False, languages=("english",))
        c.call.step("4821")
        asyncio.run(c.respond("Hindi please"))
        self.assertEqual(c.call.result.outcome, "language_unsupported")


class TranslatorGuardTests(unittest.TestCase):
    def translate(self, english, hindi):
        client = Mock()
        client.complete.return_value = {"hindi": hindi}
        return HindiTranslator(client).translate(english)

    def test_accepts_faithful_translation(self):
        text = "Your EMI of 12,500 rupees is due."
        self.assertIn("12,500", self.translate(text, "आपकी 12,500 रुपये की EMI देय है।"))

    def test_rejects_changed_number_latin_only_and_empty(self):
        for bad in ("आपकी 12,000 रुपये की EMI देय है।", "Your EMI is due 12,500", ""):
            with self.assertRaises(ProviderError):
                self.translate("Your EMI of 12,500 rupees is due.", bad)


class TTSVoiceTests(unittest.TestCase):
    def test_switches_only_when_language_changes(self):
        tts = Mock()
        voice = TTSVoice(tts, "azure", ("en-US-JennyNeural", "en-US"), ("hi-IN-SwaraNeural", "hi-IN"))
        voice.set("en")
        tts.update_options.assert_not_called()
        voice.set("hi")
        voice.set("hi")
        tts.update_options.assert_called_once_with(voice="hi-IN-SwaraNeural", language="hi-IN")
        voice.set("en")
        tts.update_options.assert_called_with(voice="en-US-JennyNeural", language="en-US")

    def test_other_providers_are_left_alone(self):
        tts = Mock()
        voice = TTSVoice(tts, "deepgram", ("x", "en"), ("y", "hi"))
        self.assertFalse(voice.available)
        voice.set("hi")
        tts.update_options.assert_not_called()


if __name__ == "__main__":
    unittest.main()
