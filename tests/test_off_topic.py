import unittest
from datetime import datetime

from emi_agent.engine import Call, borrowers
from emi_agent.provider import Decision

NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class Script:
    """Returns the queued decision; stands in for the LLM, no provider call."""
    def __init__(self, *decisions):
        self.decisions = list(decisions)

    def interpret(self, text, context):
        return self.decisions.pop(0)


def verified_call(*decisions):
    call = Call(borrowers()["B001"], Script(*decisions), NOW)
    call.step("4821")
    return call


class OffTopicTests(unittest.TestCase):
    def test_declines_politely_and_returns_to_open_question(self):
        call = verified_call(Decision("off_topic"))
        reply = call.step("Who is the prime minister of India?")
        self.assertIn("can only help with this EMI reminder", reply)
        self.assertIn("payment date", reply)
        self.assertEqual((call.stage, call.result.outcome, call.done), ("intent", "incomplete", False))
        self.assertNotIn("prime minister", reply.lower())

    def test_does_not_decline_a_pending_link_offer_or_end_call(self):
        call = verified_call(Decision("promise", date="2026-12-02"), Decision("confirm"), Decision("off_topic"))
        call.step("December 2nd")
        call.step("yes")
        self.assertEqual(call.stage, "link")
        reply = call.step("Who is the prime minister?")
        self.assertIn("payment link", reply)
        self.assertFalse(call.done)
        self.assertEqual(call.result.payment_link_status, "offered")
        self.assertEqual(call.result.promise_to_pay_date, "2026-12-02")

    def test_repeats_offer_exit_options_without_ending(self):
        call = verified_call(*[Decision("off_topic")] * 3)
        replies = [call.step("cricket score?") for _ in range(3)]
        self.assertNotIn("say stop", replies[1])
        self.assertIn("say stop to end", replies[2])
        self.assertFalse(call.done)
        self.assertEqual(call.off_topic_count, 3)

    def test_priority_flags_still_escalate_with_off_topic_text(self):
        call = verified_call(Decision("off_topic", hardship=True))
        call.step("I lost my job and also who won the match")
        self.assertTrue(call.result.escalate_to_human)
        self.assertEqual(call.result.outcome, "hardship")


class EscalationTests(unittest.TestCase):
    def test_dispute_hardship_and_human_set_flag(self):
        for decision, outcome in ((Decision("dispute", dispute=True), "dispute"),
                                  (Decision("hardship", hardship=True), "hardship"),
                                  (Decision("human"), "human_requested")):
            call = verified_call(decision)
            call.step("text")
            self.assertTrue(call.result.escalate_to_human, outcome)
            self.assertEqual(call.result.outcome, outcome)


if __name__ == "__main__":
    unittest.main()
