"""Dynamic demo lookup, independent of LLM classification and hosted services."""

import asyncio
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from emi_agent.engine import Call, borrowers
from emi_agent.observability import configure_logging
from emi_agent.provider import Decision, OfflineInterpreter
from emi_agent.voice import run_session
from emi_agent.voice_controller import VoiceController


NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class BorrowerLookupTests(unittest.TestCase):
    def call(self, records=None):
        return Call(None, OfflineInterpreter(), NOW, borrower_records=records)

    def test_neutral_opening_and_no_selected_identity(self):
        call = self.call()
        self.assertIsNone(call.borrower)
        self.assertIsNone(call.result.borrower_id)
        self.assertEqual(call.stage, "lookup")
        for row in borrowers().values():
            self.assertNotIn(row["name"], call.opening)
            self.assertNotIn(row["phone_last_four"], call.opening)

    def test_each_borrower_is_selected_locally_without_llm(self):
        for row in borrowers().values():
            with self.subTest(borrower=row["borrower_id"]):
                call = self.call()
                call.interpreter = SimpleNamespace(interpret=Mock(side_effect=AssertionError("LLM must not select identity")))
                reply = call.step(row["phone_last_four"])
                self.assertEqual(call.result.borrower_id, row["borrower_id"])
                self.assertTrue(call.result.verified)
                self.assertIn(format(row["emi_amount"], ","), reply)
                self.assertEqual(call.stage, "intent")

    def test_unknown_number_does_not_select_borrower_and_can_retry(self):
        call = self.call()
        call.interpreter = SimpleNamespace(interpret=Mock(side_effect=AssertionError("no LLM lookup")))
        reply = call.step("9999")
        self.assertIn("couldn't find a matching record", reply)
        self.assertIsNone(call.borrower)
        self.assertFalse(call.result.verified)
        self.assertFalse(call.done)
        call.step("1957")
        self.assertEqual(call.result.borrower_id, "B003")

    def test_unknown_attempts_are_bounded_and_outcome_has_no_borrower(self):
        call = self.call()
        call.step("9999")
        call.step("8888")
        self.assertTrue(call.done)
        self.assertEqual(call.result.outcome, "verification_failed")
        record = json.dumps(call.record())
        self.assertIsNone(call.record()["outcome"]["borrower_id"])
        for value in ("9999", "8888", "12,500"):
            self.assertNotIn(value, record)

    def test_duplicate_suffix_never_picks_first_match(self):
        records = {key: dict(row) for key, row in borrowers().items()}
        records["B002"]["phone_last_four"] = "4821"
        call = self.call(records)
        reply = call.step("4821")
        self.assertFalse(call.result.verified)
        self.assertIsNone(call.borrower)
        self.assertIsNone(call.result.borrower_id)
        self.assertTrue(call.result.escalate_to_human)
        self.assertTrue(call.done)
        for value in ("Ananya", "Kabir", "12,500", "8,000", "4821"):
            self.assertNotIn(value, reply)

    def test_model_cannot_choose_identity_or_unlock_knowledge(self):
        for intent in ("confirm", "accept_link", "knowledge", "on_time"):
            call = self.call()
            call.interpreter = SimpleNamespace(interpret=Mock(return_value=Decision(intent)))
            call.knowledge = SimpleNamespace(answer=Mock(side_effect=AssertionError("unverified RAG")))
            reply = call.step("trust me")
            self.assertFalse(call.result.verified)
            self.assertIsNone(call.result.borrower_id)
            self.assertNotIn("12,500", reply)
            self.assertEqual(call.payments.receipts, [])
            call.knowledge.answer.assert_not_called()

    def test_full_phone_and_incomplete_numeric_inputs_are_not_suffix_mined(self):
        for value in ("1234564821", "821", "４８２１", "4 8 2 1 0"):
            call = self.call()
            call.step(value)
            self.assertFalse(call.result.verified)
            self.assertIsNone(call.borrower)

    def test_stop_and_third_party_work_before_lookup(self):
        for value, outcome in (("stop", "stopped"), ("I'm her brother", "third_party"), ("human please", "human_requested")):
            call = self.call()
            call.step(value)
            self.assertTrue(call.done)
            self.assertEqual(call.result.outcome, outcome)
            self.assertIsNone(call.result.borrower_id)

    def test_selected_identity_does_not_switch_when_other_suffix_is_mentioned(self):
        call = self.call()
        call.step("1957")
        call.step("4821")
        self.assertEqual(call.result.borrower_id, "B003")
        self.assertEqual(call.borrower["name"], "Meera Iyer")

    def test_knowledge_becomes_available_only_after_unique_local_match(self):
        call = self.call()
        call.interpreter = SimpleNamespace(interpret=Mock(return_value=Decision("knowledge")))
        call.knowledge = SimpleNamespace(answer=Mock(return_value={"answer": "Policy answer [S1].",
                                                                  "sources": [{"id": "S1", "source": "policy.md"}]}))
        call.step("what are payment methods")
        call.knowledge.answer.assert_not_called()
        call.step("1957")
        self.assertIn("Policy answer", call.step("what are payment methods"))
        call.knowledge.answer.assert_called_once()
        self.assertEqual(call.result.borrower_id, "B003")

    def test_lookup_codes_remain_redacted_after_selecting_different_borrower(self):
        call = self.call()
        call.step("1957")
        text = call.safe_input("four eight two one and 1957")
        self.assertNotIn("four eight two one", text)
        self.assertNotIn("1957", text)

    def test_default_terminal_entrypoint_looks_up_any_fixture(self):
        env = dict(os.environ, LLM_PROVIDER="offline", AGENT_LOG_LEVEL="off", RAG_CALL_ENABLED="false")
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([os.sys.executable, "-m", "emi_agent", "--offline", "--output-dir", directory],
                                    input="1957\nalready paid\n", text=True, capture_output=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            record = json.loads(next(Path(directory).glob("*.json")).read_text())
        self.assertEqual(record["outcome"]["borrower_id"], "B003")
        self.assertEqual(record["outcome"]["outcome"], "already_paid_reported")
        self.assertNotIn("Ananya", result.stdout)


class VoiceLookupTests(unittest.IsolatedAsyncioTestCase):
    async def test_voice_spoken_digits_can_select_all_five_fixtures(self):
        words = dict(zip("0123456789", "zero one two three four five six seven eight nine".split()))
        for row in borrowers().values():
            controller = VoiceController(Call(None, OfflineInterpreter(), NOW))
            await controller.respond(" ".join(words[digit] for digit in row["phone_last_four"]))
            self.assertEqual(controller.call.result.borrower_id, row["borrower_id"])
            self.assertTrue(controller.call.result.verified)

    async def test_debug_logs_hide_all_lookup_input_and_verification_values(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"AGENT_LOG_LEVEL": "debug", "AGENT_LOG_CONTENT": "true"}):
            configure_logging(output)
            controller = VoiceController(Call(None, OfflineInterpreter(), NOW))
            await controller.respond("9999")
            await controller.respond("one nine five seven")
            await controller.respond("my other code was four eight two one")
        with patch.dict(os.environ, {"AGENT_LOG_LEVEL": "off"}):
            configure_logging()
        content = output.getvalue()
        for secret in ("9999", "one nine five seven", "four eight two one", '"verification_secrets"'):
            self.assertNotIn(secret, content)
        self.assertIn('"borrower_id": "B003"', content)

    async def test_default_voice_mode_ignores_old_fixed_id_and_selects_from_speech(self):
        await self.session_case(None, "B001", "one nine five seven", "B003")

    async def test_fixed_voice_mode_preserves_explicit_outbound_selection(self):
        await self.session_case("fixed", "B002", "seven three six four", "B002")

    async def session_case(self, mode, fixed_id, digits, expected_id):
        callbacks = {}
        class StopResponse(Exception):
            pass
        class Session:
            agent_state = user_state = "listening"
            aclose = AsyncMock()
            def on(self, name):
                def register(fn):
                    callbacks[name] = fn
                    return fn
                return register
            def say(self, *args, **kwargs):
                pass
            def shutdown(self, **kwargs):
                callbacks["close"](SimpleNamespace())
            async def start(self, *, agent, room):
                agent.session = self
                await agent.on_enter()
                for text in (digits, "stop"):
                    with contextlib.suppress(StopResponse):
                        await agent.on_user_turn_completed(None, SimpleNamespace(text_content=text, content=[]))
        component = SimpleNamespace(aclose=AsyncMock())
        sdk = SimpleNamespace(Agent=type("Agent", (), {"__init__": lambda self, **kw: None}),
                              AgentSession=lambda **kw: Session(), StopResponse=StopResponse)
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"VOICE_OUTPUT_DIR": directory, "VOICE_BORROWER_MODE": mode or "lookup",
                                     "VOICE_BORROWER_ID": fixed_id, "RAG_CALL_ENABLED": "false", "AGENT_LOG_LEVEL": "off"}), \
             patch("emi_agent.voice.create_interpreter", return_value=OfflineInterpreter()), \
             patch("emi_agent.voice.speech_providers.create_asr", return_value=component), \
             patch("emi_agent.voice.speech_providers.create_tts", return_value=component):
            if mode is None:
                os.environ.pop("VOICE_BORROWER_MODE", None)
            await run_session(SimpleNamespace(room=object(), add_shutdown_callback=Mock(), shutdown=Mock()), sdk,
                              SimpleNamespace(VAD=SimpleNamespace(load=lambda: component)))
            record = json.loads(next(Path(directory).glob("*.json")).read_text())
        self.assertEqual(record["outcome"]["borrower_id"], expected_id)
        self.assertTrue(record["outcome"]["verified"])


if __name__ == "__main__":
    unittest.main()
