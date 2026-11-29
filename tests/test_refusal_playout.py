"""Observed refusal regression, speech completion and nonblocking audio teardown."""

import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from emi_agent.engine import Call
from emi_agent.provider import Decision, OfflineInterpreter, is_payment_refusal
from emi_agent.voice import build_agent_class, finish_closing_speech, say
from emi_agent.voice_controller import VoiceController


NOW = datetime.fromisoformat("2026-11-29T06:18:51+00:00")


class RefusalTests(unittest.TestCase):
    def call(self):
        call = Call(None, OfflineInterpreter(), NOW)
        call.step("7364")
        return call

    def test_reported_refusals_never_call_model_or_become_stop(self):
        for text in ("Don't want to pay.", "I don't want to pay the amount.", "I dont want to pay", "I won’t pay", "I will not pay today"):
            with self.subTest(text=text):
                call = self.call()
                call.interpreter = SimpleNamespace(interpret=Mock(return_value=Decision("stop", date="2026-11-29")))
                reply = call.step(text)
                self.assertEqual(call.result.outcome, "payment_refused")
                self.assertIn("human follow-up", reply)
                self.assertFalse(call.done)
                self.assertIsNone(call.result.promise_to_pay_date)
                self.assertEqual(call.payments.receipts, [])
                call.interpreter.interpret.assert_not_called()

    def test_mixed_stop_hardship_and_dispute_keep_priority(self):
        for text, outcome in (("I don't want to pay, stop calling", "stopped"),
                              ("I won't pay because I cannot afford it", "hardship"),
                              ("I won't pay because the amount is wrong", "dispute")):
            self.assertFalse(is_payment_refusal(text))
            call = self.call()
            call.step(text)
            self.assertEqual(call.result.outcome, outcome)

    def test_link_decline_is_not_payment_refusal_and_keeps_promise(self):
        call = self.call()
        for text in ("2026-12-02", "yes", "no thanks"):
            call.step(text)
        self.assertEqual(call.result.outcome, "promise_to_pay")
        self.assertEqual(call.result.promise_to_pay_date, "2026-12-02")
        self.assertEqual(call.result.payment_link_status, "declined")

    def test_refusal_offers_one_followup_then_respects_acceptance_or_decline(self):
        for response, outcome, escalated in (("yes", "human_requested", True), ("no thanks", "payment_refused", False)):
            call = self.call()
            call.step("I don't want to pay")
            call.step(response)
            self.assertTrue(call.done)
            self.assertEqual(call.result.outcome, outcome)
            self.assertEqual(call.result.escalate_to_human, escalated)
            self.assertFalse(call.result.payment_link_sent)

    def test_refusal_with_priority_flags_does_not_erase_hardship(self):
        call = self.call()
        call.apply(Decision("refuse_payment", hardship=True))
        self.assertEqual(call.result.outcome, "hardship")
        self.assertTrue(call.result.escalate_to_human)

    def test_are_you_there_after_refusal_gets_local_acknowledgement(self):
        call = self.call()
        call.step("I don't want to pay")
        call.interpreter = SimpleNamespace(interpret=Mock(side_effect=AssertionError("not a model turn")))
        self.assertIn("Yes, I'm here", call.step("Are you there?"))
        self.assertFalse(call.done)

    def test_repeating_refusal_keeps_call_open_without_payment_pressure(self):
        call = self.call()
        call.step("Don't want to pay.")
        reply = call.step("I don't want to pay the amount.")
        self.assertFalse(call.done)
        self.assertEqual(call.result.outcome, "payment_refused")
        self.assertIn("won't press", reply)
        self.assertEqual(call.payments.receipts, [])

    def test_model_dates_are_kept_only_for_date_bearing_intents(self):
        fields = dict(intent="stop", date="2026-11-29", callback_at="2026-11-30T15:00:00+05:30",
                      language=None, hardship=False, dispute=False)
        decision = Decision.parse(fields)
        self.assertIsNone(decision.date)
        self.assertIsNone(decision.callback_at)
        self.assertEqual(Decision.parse(dict(fields, intent="promise")).date, "2026-11-29")

    def test_unverified_refusal_cannot_disclose_account_or_skip_lookup(self):
        call = Call(None, OfflineInterpreter(), NOW)
        reply = call.step("I don't want to pay")
        self.assertFalse(call.result.verified)
        self.assertIsNone(call.result.borrower_id)
        self.assertNotIn("8,000", reply)


class PlayoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_closing_speech_is_awaited_before_shutdown(self):
        release = asyncio.Event()
        class Agent:
            def __init__(self, **kwargs):
                pass
        class StopResponse(Exception):
            pass
        handle = SimpleNamespace(wait_for_playout=release.wait, exception=lambda: None, interrupted=False)
        controller = VoiceController(Call(None, OfflineInterpreter(), NOW))
        await controller.respond("7364")
        agent = build_agent_class(SimpleNamespace(Agent=Agent, StopResponse=StopResponse))(controller)
        agent.session = SimpleNamespace(say=Mock(return_value=handle), shutdown=Mock())
        task = asyncio.create_task(agent.on_user_turn_completed(None, SimpleNamespace(text_content="stop", content=[])))
        await asyncio.sleep(0.01)
        agent.session.shutdown.assert_not_called()
        release.set()
        with self.assertRaises(StopResponse):
            await task
        agent.session.shutdown.assert_called_once_with(drain=True)

    async def test_timeout_and_failure_do_not_claim_playout_success(self):
        handle = SimpleNamespace(wait_for_playout=asyncio.Event().wait)
        self.assertFalse(await finish_closing_speech(handle, timeout=.001))
        handle = SimpleNamespace(wait_for_playout=AsyncMock(), exception=lambda: RuntimeError("private provider text"))
        self.assertFalse(await finish_closing_speech(handle))

    async def test_speech_callback_reports_completion_and_interruption(self):
        for interrupted in (False, True):
            callbacks = []
            handle = SimpleNamespace(add_done_callback=callbacks.append, exception=lambda: None, interrupted=interrupted)
            controller = VoiceController(Call(None, OfflineInterpreter(), NOW))
            with patch("emi_agent.voice.event") as logged:
                say(SimpleNamespace(say=lambda *a, **kw: handle), controller, "Acknowledged.", reason="reply")
                callbacks[0](handle)
            self.assertIn("tts.playout_interrupted" if interrupted else "tts.playout_finished",
                          [call.args[1] for call in logged.call_args_list])

    async def test_pending_refusal_can_be_interrupted_without_sending_a_link(self):
        controller = VoiceController(Call(None, OfflineInterpreter(), NOW))
        await controller.respond("7364")
        controller.interrupt()
        await controller.respond("I don't want to pay the amount")
        self.assertFalse(controller.done)
        self.assertEqual(controller.call.payments.receipts, [])

