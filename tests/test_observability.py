"""Logging contract checks: privacy, filtering, threads and voice/RAG boundaries."""

import asyncio
import io
import json
import logging
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from emi_agent.config import LLMSettings
from emi_agent.engine import Call, borrowers
from emi_agent.errors import ProviderError
from emi_agent.llm import LLMClient
from emi_agent.observability import configure_logging, event, log_context
from emi_agent.provider import OfflineInterpreter
from emi_agent.rag import DocumentQA, LocalStore, make_chunk
from emi_agent.voice import build_agent_class, run_session, say
from emi_agent.voice_controller import VoiceController


NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class LoggingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.output = io.StringIO()

    def tearDown(self):
        self.environment.stop()
        with patch.dict(os.environ, {"AGENT_LOG_LEVEL": "off"}):
            configure_logging()

    def configure(self, **env):
        os.environ.update(env)
        configure_logging(self.output)

    def records(self):
        return [json.loads(line) for line in self.output.getvalue().splitlines()]

    def call(self):
        return Call(borrowers()["B001"], OfflineInterpreter(), NOW)

    async def test_default_warn_and_component_override_without_sdk_noise(self):
        self.configure(AGENT_LOG_LLM_LEVEL="info")
        event("asr", "hidden")
        event("llm", "shown")
        logging.getLogger("livekit.agents").info("SDK noise")
        event("call", "warning", level=logging.WARNING)
        self.assertEqual([row["event"] for row in self.records()], ["shown", "warning"])
        self.assertEqual(self.records()[0]["logger"], "emi_agent.llm")
        self.assertIn("time", self.records()[0])

    async def test_debug_content_needs_opt_in_and_info_never_has_content(self):
        self.configure(AGENT_LOG_LEVEL="debug")
        event("asr", "asr.text", level=logging.DEBUG, content="private utterance")
        self.assertNotIn("content", self.records()[0])
        os.environ["AGENT_LOG_CONTENT"] = "true"
        event("asr", "metadata", content="not at info")
        event("tts", "tts.text", level=logging.DEBUG, content="spoken answer")
        self.assertNotIn("content", self.records()[1])
        self.assertEqual(self.records()[2]["content"], "spoken answer")

    async def test_redacts_credentials_spoken_digits_and_json_line_injection(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true", IFM_API_KEY="private-api-key")
        with log_context(call_id="demo", verification_secret="4821"):
            event("asr", "asr.text", level=logging.DEBUG, content={
                "text": 'private-api-key Bearer other-token 4-8-2-1 four eight two one 48 21\n{"event":"fake"}',
                "reasoning_content": "private trace", "authorization": "credential"})
        logged = self.output.getvalue()
        for secret in ("private-api-key", "other-token", "4-8-2-1", "four eight two one", "48 21", "private trace", '"verification_secret"'):
            self.assertNotIn(secret, logged)
        self.assertEqual(len(self.records()), 1)

    async def test_reconfigure_is_idempotent_and_invalid_config_fails(self):
        self.configure(AGENT_LOG_LEVEL="info")
        configure_logging(self.output)
        event("call", "once")
        self.assertEqual(len(self.records()), 1)
        for env in ({"AGENT_LOG_LEVEL": "verbose"}, {"AGENT_LOG_CONTENT": "maybe"}, {"AGENT_LOG_ASR_INTERIM": "yes"}):
            with patch.dict(os.environ, env):
                with self.assertRaises(ValueError):
                    configure_logging(self.output)

    async def test_content_off_and_component_off(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_LLM_LEVEL="off", AGENT_LOG_CONTENT="true")
        event("llm", "hidden", level=logging.CRITICAL)
        event("rag", "shown", level=logging.DEBUG)
        self.assertEqual([r["event"] for r in self.records()], ["shown"])

    async def test_context_propagates_to_threads_and_does_not_leak_between_calls(self):
        self.configure(AGENT_LOG_LEVEL="info")
        async def work(call_id):
            with log_context(call_id=call_id):
                await asyncio.to_thread(event, "rag", "thread")
        await asyncio.gather(work("first"), work("second"))
        event("rag", "outside")
        self.assertEqual({r["call_id"] for r in self.records()[:2]}, {"first", "second"})
        self.assertNotIn("call_id", self.records()[2])

    async def test_terminal_trace_hides_all_unverified_content_and_records_routes(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true")
        call = self.call()
        call.step("9999")
        call.step("4821")
        call.step("already paid")
        inputs = [r["content"] for r in self.records() if r["event"] == "turn.input"]
        self.assertEqual(inputs, ["[unverified content redacted]", "[unverified content redacted]", "already paid"])
        # Timestamps can contain "9999"; check logged content, not the whole line.
        self.assertNotIn("9999", str([r.get("content") for r in self.records()]))
        finished = [r for r in self.records() if r["event"] == "turn.finished"]
        self.assertEqual(finished[-1]["outcome"], "already_paid_reported")
        self.assertEqual(len({r["turn_id"] for r in finished}), 3)
        self.assertTrue(any(r["event"] == "call.route" for r in self.records()))

    async def test_llm_logs_only_answer_not_provider_reasoning_or_headers(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true")
        response = {"choices": [{"finish_reason": "stop", "message": {
            "content": '{"answer":"adapter-secret ok"}', "reasoning_content": "private provider reasoning"}}]}
        client = LLMClient(LLMSettings("ifm", "test-model", "adapter-secret"))
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            self.assertEqual(client.complete([], {}, name="document_answer")["answer"], "adapter-secret ok")
        self.assertNotIn("adapter-secret", self.output.getvalue())
        self.assertNotIn("private provider reasoning", self.output.getvalue())
        self.assertEqual([r["event"] for r in self.records()], ["llm.request", "llm.input", "llm.completed", "llm.output"])
        self.assertEqual(len({r["llm_request_id"] for r in self.records()}), 1)

    async def test_rag_search_answer_and_failure_events(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true")
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(Path(directory) / "index.json")
            store.ingest([make_chunk("policy.md", 1, "Payment links are simulated.")])
            DocumentQA(store).answer("payment links")
        events = {r["event"] for r in self.records()}
        self.assertTrue({"rag.search_started", "rag.search_completed", "rag.passages", "rag.answer_completed"} <= events)
        self.assertIn("Payment links are simulated.", self.output.getvalue())
        with self.assertRaises(ProviderError):
            DocumentQA(SimpleNamespace(search=Mock(side_effect=ProviderError("secret provider body")))).answer("payment")
        self.assertNotIn("secret provider body", self.output.getvalue())
        self.assertEqual(self.records()[-1]["event"], "rag.answer_failed")

    async def test_all_tts_submissions_are_logged_and_failed_queue_is_not_success(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true")
        controller = VoiceController(self.call())
        session = SimpleNamespace(say=Mock(return_value="speech-handle"))
        for reason in ("opening", "reply", "silence", "slow_response_notice"):
            say(session, controller, "Speak this", reason=reason)
        self.assertEqual(len([r for r in self.records() if r["event"] == "tts.queued"]), 4)
        session.say.side_effect = RuntimeError("queue failed")
        with self.assertRaises(RuntimeError):
            say(session, controller, "Not accepted", reason="reply")
        self.assertNotIn("Not accepted", self.output.getvalue())

    async def test_voice_hook_shares_turn_id_with_tts_and_redacts_verification(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true")
        class FakeAgent:
            def __init__(self, **kwargs):
                pass
        class StopResponse(Exception):
            pass
        agent = build_agent_class(SimpleNamespace(Agent=FakeAgent, StopResponse=StopResponse))(VoiceController(self.call()))
        agent.session = SimpleNamespace(say=Mock(), shutdown=Mock())
        with self.assertRaises(StopResponse):
            await agent.on_user_turn_completed(None, SimpleNamespace(text_content="four eight two one", content=[]))
        rows = self.records()
        started = next(r for r in rows if r["event"] == "turn.started")
        queued = next(r for r in rows if r["event"] == "tts.queued")
        self.assertEqual(started["turn_id"], queued["turn_id"])
        self.assertNotIn("four eight two one", self.output.getvalue())

    async def test_cancelled_voice_turn_logs_cancellation_without_applying_decision(self):
        self.configure(AGENT_LOG_LEVEL="info")
        controller = VoiceController(self.call())
        controller.call.step("4821")
        async def slow(*args, **kwargs):
            raise asyncio.CancelledError()
        with patch("emi_agent.voice_controller.asyncio.to_thread", side_effect=slow):
            with self.assertRaises(asyncio.CancelledError):
                await controller.respond("already paid")
        finished = [r for r in self.records() if r["event"] == "turn.finished"][-1]
        self.assertEqual(finished["status"], "cancelled")
        self.assertEqual(controller.call.result.outcome, "incomplete")
        self.assertFalse(any(r["event"] == "call.apply_decision" for r in self.records()))

    async def test_session_asr_callbacks_filter_interim_and_hide_unverified_text(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true", LLM_PROVIDER="offline")
        callbacks = {}
        class Session:
            agent_state = "listening"
            user_state = "listening"
            def on(self, name):
                def register(callback):
                    callbacks[name] = callback
                    return callback
                return register
            async def start(self, *, room, agent):
                callback = callbacks["user_input_transcribed"]
                callback(SimpleNamespace(transcript="interim hidden", is_final=False, language="en"))
                callback(SimpleNamespace(transcript="nine nine nine nine", is_final=True, language="en"))
                agent.controller.call.step("4821")
                callback(SimpleNamespace(transcript="already paid", is_final=True, language="en"))
                os.environ["AGENT_LOG_ASR_INTERIM"] = "true"
                callback(SimpleNamespace(transcript="interim visible", is_final=False, language="en"))
                callbacks["close"](SimpleNamespace())
            aclose = AsyncMock()
        session = Session()
        component = SimpleNamespace(aclose=AsyncMock())
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"VOICE_OUTPUT_DIR": directory}), \
             patch("emi_agent.voice.configure_logging", side_effect=lambda: configure_logging(self.output)), \
             patch("emi_agent.voice.speech_providers.create_asr", return_value=component), \
             patch("emi_agent.voice.speech_providers.create_tts", return_value=component):
            await run_session(SimpleNamespace(room=object(), add_shutdown_callback=Mock()),
                              SimpleNamespace(Agent=type("Agent", (), {"__init__": lambda self, **kw: None}),
                                              AgentSession=lambda **kw: session),
                              SimpleNamespace(VAD=SimpleNamespace(load=lambda: component)))
        texts = [r["content"] for r in self.records() if r["event"] == "asr.text"]
        self.assertEqual(texts, ["[unverified content redacted]", "already paid", "interim visible"])
        self.assertNotIn("nine nine nine nine", self.output.getvalue())

    async def test_complete_jsonl_file_survives_long_lines_and_console_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "voice.jsonl"
            self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true", AGENT_LOG_CONSOLE_LEVEL="info",
                           AGENT_LOG_FILE=str(path), IFM_API_KEY="sensitive-key")
            text = "x" * 20000 + " sensitive-key\nsecond line"
            event("llm", "llm.input", level=logging.DEBUG, content=text)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertNotIn("llm.input", self.output.getvalue())
            row = next(row for row in rows if row["event"] == "llm.input")
            self.assertEqual(row["content"], text.replace("sensitive-key", "[redacted]"))
            self.assertNotIn("[truncated]", row["content"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.configure(AGENT_LOG_LEVEL="off", AGENT_LOG_FILE="")

    async def test_log_rotation_keeps_complete_records_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "voice.jsonl"
            self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true", AGENT_LOG_FILE=str(path))
            for handler in logging.getLogger("emi_agent").handlers:
                if hasattr(handler, "maxBytes"):
                    handler.maxBytes = 1000
            event("llm", "first", level=logging.DEBUG, content="a" * 2000)
            event("llm", "second", level=logging.DEBUG, content="b" * 2000)
            self.configure(AGENT_LOG_LEVEL="off", AGENT_LOG_FILE="")
            rows = []
            for file in Path(directory).glob("voice.jsonl*"):
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                rows += [json.loads(line) for line in file.read_text().splitlines()]
            self.assertEqual(next(row for row in rows if row["event"] == "first")["content"], "a" * 2000)
            self.assertEqual(next(row for row in rows if row["event"] == "second")["content"], "b" * 2000)

    async def test_content_cap_is_explicit_and_does_not_clip_metadata(self):
        self.configure(AGENT_LOG_LEVEL="debug", AGENT_LOG_CONTENT="true", AGENT_LOG_MAX_CHARS="8")
        event("rag", "rag.long_event_name", level=logging.DEBUG, content="0123456789abcdef")
        row = self.records()[0]
        self.assertEqual(row["event"], "rag.long_event_name")
        self.assertEqual(row["content"], "01234567 [truncated]")
        with patch.dict(os.environ, {"AGENT_LOG_MAX_CHARS": "-1"}):
            with self.assertRaises(ValueError):
                configure_logging(self.output)

    async def test_file_reconfiguration_does_not_duplicate_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "voice.jsonl"
            self.configure(AGENT_LOG_LEVEL="info", AGENT_LOG_FILE=str(path))
            configure_logging(self.output)
            event("call", "only_once")
            self.configure(AGENT_LOG_LEVEL="off", AGENT_LOG_FILE="")
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(sum(row["event"] == "only_once" for row in rows), 1)


if __name__ == "__main__":
    unittest.main()
