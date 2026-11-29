"""No microphone/network: model the legacy worker and SDK job shutdown order."""

import asyncio
import threading
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from emi_agent.console_support import legacy_shutdown_guard, stop_audio, stop_session_audio
from emi_agent.provider import OfflineInterpreter
from emi_agent.voice import run_session


class ConsoleShutdownTests(unittest.TestCase):
    def module(self, loop):
        console = SimpleNamespace(set_microphone_enabled=Mock(), set_speaker_enabled=Mock())
        class Worker:
            def __init__(self):
                self._lock = threading.Lock()
                self._closed = False
                self._loop = loop
                self._server = SimpleNamespace(aclose=AsyncMock())
            def shutdown(self):
                raise AssertionError("unguarded shutdown")
        module = SimpleNamespace(_ConsoleWorker=Worker,
                                 AgentsConsole=SimpleNamespace(get_instance=lambda: console))
        return module, Worker(), console

    def test_repeated_requests_schedule_one_close_after_stopping_audio(self):
        module, worker, console = self.module(SimpleNamespace(is_closed=lambda: False, is_running=lambda: True))
        original = module._ConsoleWorker.shutdown
        def submit(coro, loop):
            console.set_microphone_enabled.assert_called_once_with(False)
            console.set_speaker_enabled.assert_called_once_with(False)
            coro.close()
            return "close-future"
        with legacy_shutdown_guard(module), patch("asyncio.run_coroutine_threadsafe", side_effect=submit) as send:
            for _ in range(10):
                worker.shutdown()
        send.assert_called_once()
        self.assertEqual(worker._emi_close_future, "close-future")
        self.assertIs(module._ConsoleWorker.shutdown, original)

    def test_shutdown_after_loop_closed_or_before_start_never_creates_coroutine(self):
        for closed in (False, True):
            module, worker, console = self.module(SimpleNamespace(is_closed=lambda: closed, is_running=lambda: False))
            with legacy_shutdown_guard(module):
                worker.shutdown()
                worker.shutdown()
            worker._server.aclose.assert_not_called()
            console.set_microphone_enabled.assert_called_once_with(False)

    def test_other_sdk_versions_are_not_patched_and_body_errors_propagate(self):
        with patch("emi_agent.console_support.importlib.metadata.version", return_value="1.9.1"), \
             patch("emi_agent.console_support.importlib.import_module") as imported:
            with self.assertRaises(ImportError):
                with legacy_shutdown_guard():
                    raise ImportError("body failure")
        imported.assert_not_called()

    def test_guard_is_restored_after_body_failure(self):
        module, worker, console = self.module(None)
        original = module._ConsoleWorker.shutdown
        with self.assertRaises(RuntimeError):
            with legacy_shutdown_guard(module):
                raise RuntimeError("test")
        self.assertIs(module._ConsoleWorker.shutdown, original)

    def test_loop_stopping_during_submission_closes_the_unscheduled_coroutine(self):
        states = iter((True, False))
        loop = SimpleNamespace(is_closed=lambda: False, is_running=lambda: next(states))
        module, worker, console = self.module(loop)
        captured = []
        def fail(coro, loop):
            captured.append(coro)
            raise RuntimeError("loop stopped")
        with legacy_shutdown_guard(module), patch("asyncio.run_coroutine_threadsafe", side_effect=fail):
            worker.shutdown()
        self.assertIsNone(captured[0].cr_frame)

    def test_audio_close_failure_still_attempts_other_stream(self):
        console = SimpleNamespace(set_microphone_enabled=Mock(side_effect=RuntimeError("device")), set_speaker_enabled=Mock())
        stop_audio(console)
        console.set_speaker_enabled.assert_called_once_with(False)

    def test_only_the_matching_existing_console_is_closed(self):
        session = object()
        console = SimpleNamespace(_io_session=session, set_microphone_enabled=Mock(), set_speaker_enabled=Mock())
        cli = SimpleNamespace(AgentsConsole=SimpleNamespace(_instance=console))
        with patch.dict("sys.modules", {"livekit.agents.cli.cli": cli}):
            stop_session_audio(object())
            console.set_microphone_enabled.assert_not_called()
            stop_session_audio(session)
        console.set_microphone_enabled.assert_called_once_with(False)


class SessionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_returns_while_session_runs_then_sdk_callback_cleans_once(self):
        callbacks, shutdown_callbacks = {}, []
        order = []
        loop_thread = threading.get_ident()
        close_threads = []
        def stop(session):
            close_threads.append(threading.get_ident())
            order.append("audio_stopped")
        component = SimpleNamespace(aclose=AsyncMock())
        class Session:
            agent_state = user_state = "listening"
            aclose = AsyncMock(side_effect=lambda: order.append("session_closed"))
            def on(self, name):
                def register(callback):
                    callbacks[name] = callback
                    return callback
                return register
            async def start(self, **kwargs):
                pass
        session = Session()
        ctx = SimpleNamespace(room=object(), add_shutdown_callback=shutdown_callbacks.append, shutdown=Mock())
        sdk = SimpleNamespace(Agent=type("Agent", (), {"__init__": lambda self, **kw: None}),
                              AgentSession=lambda **kw: session)
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict("os.environ", {"VOICE_OUTPUT_DIR": directory, "RAG_CALL_ENABLED": "false"}), \
             patch("emi_agent.voice.create_interpreter", return_value=OfflineInterpreter()), \
             patch("emi_agent.voice.speech_providers.create_asr", return_value=component), \
             patch("emi_agent.voice.speech_providers.create_tts", return_value=component), \
             patch("emi_agent.voice.stop_session_audio", side_effect=stop):
            await asyncio.wait_for(run_session(ctx, sdk, SimpleNamespace(VAD=SimpleNamespace(load=lambda: component))), 1)
            # SDK entrypoint has returned; the session and resources still belong to the job.
            session.aclose.assert_not_awaited()
            self.assertEqual(list(Path(directory).glob("*.json")), [])
            callbacks["close"](SimpleNamespace())
            ctx.shutdown.assert_called_once_with(reason="Voice session closed")
            await shutdown_callbacks[0]()
            await shutdown_callbacks[0]()
            self.assertEqual(len(list(Path(directory).glob("*.json"))), 1)
        session.aclose.assert_awaited_once()
        self.assertEqual(order, ["audio_stopped", "session_closed"])
        self.assertTrue(close_threads)
        self.assertNotIn(loop_thread, close_threads)

