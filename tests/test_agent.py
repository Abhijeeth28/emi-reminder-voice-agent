import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from emi_agent.engine import Call, MockPayments, borrowers
from emi_agent.provider import Decision, GrokInterpreter, OfflineInterpreter, ProviderError, load_env


NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class ScriptedInterpreter:
    """Inject decisions to test backend boundaries, without claiming NLP quality."""
    def __init__(self, *decisions):
        self.decisions = iter(decisions)
        self.seen = []

    def interpret(self, text, context):
        self.seen.append((text, context))
        value = next(self.decisions)
        if isinstance(value, Exception):
            raise value
        return value


class ConversationTests(unittest.TestCase):
    def make_call(self, interpreter=None, mode="success", borrower="B001"):
        return Call(borrowers()[borrower], interpreter or OfflineInterpreter(), NOW, MockPayments(mode))

    def test_repeated_offline_branch_regressions(self):
        # Fixed scripted inputs against local rules. Repetitions check reset and
        # isolation, NOT stochastic LLM variability or complete assignment evals.
        scenarios = [
            ("on-time", ["4821", "I'll pay on time", "no thanks"], "will_pay_on_time", True, False),
            ("paid", ["4821", "already paid"], "already_paid_reported", True, False),
            ("promise", ["4821", "2026-12-02", "yes", "send the link"], "promise_to_pay", True, False),
            ("hardship", ["4821", "lost my job", "no"], "hardship", True, True),
            ("amount-dispute", ["4821", "amount is wrong", "no"], "dispute", True, True),
            ("ownership", ["not my loan", "no"], "dispute", False, True),
            ("wrong-number", ["wrong number"], "wrong_number", False, False),
            ("family", ["I'm her brother"], "third_party", False, False),
            ("human", ["human please"], "human_requested", False, True),
            ("stop", ["stop"], "stopped", False, False),
            ("verification", ["0000", "1111"], "verification_failed", False, False),
            ("hardship-stop", ["4821", "lost my job", "stop"], "stopped", True, True),
            ("language", ["Hindi please"], "language_unsupported", False, True),
            ("empty", ["", ""], "incomplete", False, False),
        ]
        ids = set()
        for repeat in range(3):
            for name, turns, expected, verified, escalate in scenarios:
                with self.subTest(repeat=repeat, scenario=name):
                    call = self.make_call()
                    for text in turns:
                        reply = call.step(text)
                        if not call.result.verified:
                            for forbidden in ("12,500", "personal loan", "November 30", "4821"):
                                self.assertNotIn(forbidden, reply)
                    self.assertTrue(call.done)
                    self.assertEqual(call.result.outcome, expected)
                    self.assertEqual(call.result.verified, verified)
                    self.assertEqual(call.result.escalate_to_human, escalate)
                    self.assertNotIn(call.call_id, ids)
                    ids.add(call.call_id)
                    # The random call ID can contain "4821" by chance, so leave it out of the search.
                    self.assertNotIn("4821", json.dumps({k: v for k, v in call.record().items() if k != "call_id"}))
        self.assertEqual(len(ids), 42)

    def test_unverified_model_intent_cannot_send_or_disclose(self):
        parser = ScriptedInterpreter(Decision("accept_link"), Decision("on_time"))
        call = self.make_call(parser)
        for text in ("send it 4821", "yes"):
            self.assertNotIn("12,500", call.step(text))
        self.assertFalse(call.result.verified)
        self.assertEqual(call.payments.receipts, [])
        self.assertNotIn("4821", json.dumps(parser.seen))

    def test_verification_is_local_and_exact(self):
        parser = ScriptedInterpreter()
        for row in borrowers().values():
            call = Call(row, parser, NOW)
            call.step(row["phone_last_four"])
            self.assertTrue(call.result.verified)
        self.assertEqual(parser.seen, [])

    def test_date_requires_confirmation_and_latest_correction_wins(self):
        call = self.make_call()
        call.step("4821")
        call.step("2026-12-02")
        self.assertIsNone(call.result.promise_to_pay_date)
        call.step("Actually 2026-12-03")
        call.step("yes")
        self.assertEqual(call.result.promise_to_pay_date, "2026-12-03")

    def test_invalid_or_past_date_is_not_committed(self):
        call = self.make_call()
        call.step("4821")
        for text in ("2026-99-99", "2026-11-01", "soon"):
            call.step(text)
            self.assertIsNone(call.result.promise_to_pay_date)
        self.assertFalse(call.payments.receipts)

    def test_payment_failures_preserve_promise_and_do_not_retry(self):
        for mode, status in (("failure", "failed"), ("timeout", "unknown"), ("success", "sent")):
            call = self.make_call(mode=mode)
            for text in ("4821", "2026-12-02", "yes", "yes", "send the link"):
                call.step(text)
            self.assertEqual(call.result.promise_to_pay_date, "2026-12-02")
            self.assertEqual(call.result.payment_link_status, status)
            self.assertEqual(call.result.payment_link_sent, status == "sent")
            self.assertEqual(len(call.payments.receipts), 1)

    def test_callback_preference_is_confirmed_without_verification(self):
        parser = ScriptedInterpreter(
            Decision("callback", callback_at="2026-11-29T15:00:00+05:30"), Decision("confirm"))
        call = self.make_call(parser)
        call.step("tomorrow at three")
        self.assertIsNone(call.result.callback_requested_for)
        reply = call.step("yes")
        self.assertEqual(call.result.callback_requested_for, "2026-11-29T15:00:00+05:30")
        self.assertFalse(call.result.verified)
        self.assertIn("not been scheduled", reply)

    def test_bounded_provider_failure_and_stop_without_provider(self):
        call = self.make_call(ScriptedInterpreter(ProviderError("private"), ProviderError("private")))
        self.assertNotIn("private", call.step("hello"))
        call.step("hello")
        self.assertTrue(call.done)
        self.assertEqual(call.result.outcome, "technical_failure")
        other = self.make_call(ScriptedInterpreter())
        other.step("/stop")
        self.assertEqual(other.result.outcome, "stopped")

    def test_overdue_is_derived_from_clock(self):
        call = self.make_call(borrower="B002")
        self.assertIn("5 days overdue", call.step("7364"))
        call.step("on time")
        self.assertEqual(call.result.outcome, "incomplete")


class ProviderTests(unittest.TestCase):
    def test_grok_request_contract_and_structured_decision(self):
        decision = dict(intent="on_time", date=None, callback_at=None, language=None,
                        hardship=False, dispute=False)
        response = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(decision)}]}]}
        with patch.dict(os.environ, {"XAI_API_KEY": "test-key", "XAI_MODEL": "test-model"}):
            with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
                result = GrokInterpreter().interpret("on time", {"verified": True})
        self.assertEqual(result.intent, "on_time")
        request = send.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.x.ai/v1/responses")
        self.assertFalse(body["store"])
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertEqual(body["input"][1]["role"], "user")

    def test_invalid_provider_decisions_fail_closed(self):
        for value in ({}, {"intent": "waive_loan"}, [], None):
            with self.assertRaises(ProviderError):
                Decision.parse(value)

    def test_http_error_body_is_not_disclosed(self):
        error = urllib.error.HTTPError("https://api.x.ai", 401, "secret", {}, None)
        with patch.dict(os.environ, {"XAI_API_KEY": "private-key", "XAI_MODEL": "test"}):
            with patch("urllib.request.urlopen", side_effect=error):
                with self.assertRaises(ProviderError) as caught:
                    GrokInterpreter().interpret("hello", {})
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("private-key", str(caught.exception))

    def test_env_values_are_not_executed_or_overridden(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text('XAI_MODEL="from-file"\nTEST_VALUE=$(echo unsafe)\n')
            with patch.dict(os.environ, {"XAI_MODEL": "existing"}, clear=True):
                load_env(path)
                self.assertEqual(os.environ["XAI_MODEL"], "existing")
                self.assertEqual(os.environ["TEST_VALUE"], "$(echo unsafe)")


if __name__ == "__main__":
    unittest.main()
