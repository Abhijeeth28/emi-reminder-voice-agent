import unittest
from datetime import datetime

from emi_agent.engine import Call, borrowers
from emi_agent.voice_controller import FILLERS, VoiceController

NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class NoLLM:
    def interpret(self, text, context):
        raise AssertionError("repeat must not call the LLM")


class RepeatTests(unittest.TestCase):
    def test_repeat_at_lookup_replays_opening_not_off_topic(self):
        call = Call(None, NoLLM(), NOW)
        reply = call.step("repeat")
        self.assertTrue(reply.startswith("Sure. "))
        self.assertIn("last four digits", reply)
        self.assertNotIn("can't help", reply)
        self.assertEqual(call.off_topic_count, 0)

    def test_repeat_replays_last_reply_after_retry_prompt(self):
        call = Call(None, NoLLM(), NOW)
        first = call.step("9999")
        self.assertEqual(call.step("Can you say that again?"), "Sure. " + first)
        self.assertEqual(call.step("pardon"), "Sure. " + first)
        self.assertEqual(call.attempts, 1)

    def test_filler_varies_and_never_repeats_back_to_back(self):
        controller = VoiceController(Call(None, NoLLM(), NOW))
        picks = [controller.next_filler() for _ in range(40)]
        self.assertTrue(all(a != b for a, b in zip(picks, picks[1:])))
        self.assertGreater(len(set(picks)), 2)
        self.assertTrue(set(picks) <= set(FILLERS))


if __name__ == "__main__":
    unittest.main()
