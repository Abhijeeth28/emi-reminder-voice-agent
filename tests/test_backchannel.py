import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from emi_agent.engine import Call, borrowers
from emi_agent.provider import OfflineInterpreter
from emi_agent.voice import build_agent_class
from emi_agent.voice_controller import VoiceController, is_backchannel

NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30")


class StopResponse(Exception):
    pass


class BackchannelDetection(unittest.TestCase):
    def test_fillers_detected(self):
        for text in ("Mhmm.", "mm", "Mmm", "hmm", "Hm?", "uh huh", "Uh-huh.", "um", "Umm...", "ah", "oh",
                     "mm-hmm", "uh, um", "erm"):
            self.assertTrue(is_backchannel(text), text)

    def test_real_answers_are_not_fillers(self):
        for text in ("yes", "Yes.", "no", "okay", "ok", "sure", "right", "huh?", "stop", "um four eight two one",
                     "mm I will pay tomorrow", "", "   ", "who is it", "oh no"):
            self.assertFalse(is_backchannel(text), text)

    def test_extra_phrases_from_config(self):
        self.assertFalse(is_backchannel("I see"))
        self.assertTrue(is_backchannel("I see.", frozenset({"i see"})))


class BackchannelTurns(unittest.IsolatedAsyncioTestCase):
    def agent(self):
        agents = SimpleNamespace(Agent=type("Agent", (), {"__init__": lambda self, **kw: None}),
                                 StopResponse=StopResponse)
        controller = VoiceController(Call(borrowers()["B001"], OfflineInterpreter(), NOW))
        agent = build_agent_class(agents)(controller)
        agent.session = SimpleNamespace(say=lambda *a, **k: None)
        return agent, controller

    async def test_backchannel_skips_controller_and_keeps_pending_turn(self):
        agent, controller = self.agent()
        controller.respond = AsyncMock(return_value="x")
        controller.interrupt = lambda: self.fail("backchannel must not cancel a pending turn")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(SimpleNamespace(text_content="Mhmm.", content=["Mhmm."]))
        controller.respond.assert_not_called()
        self.assertIn({"event": "backchannel_ignored"}, controller.events)

    async def test_real_utterance_is_handled_once_without_cancelling(self):
        agent, controller = self.agent()
        controller.respond = AsyncMock(return_value="")
        controller.interrupt = lambda: self.fail("a gathered turn is never cancelled by a new transcript")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(SimpleNamespace(text_content="Yes.", content=["Yes."]))
        controller.respond.assert_awaited_once()
        self.assertFalse(controller.processing)


class GatheredTurns(unittest.IsolatedAsyncioTestCase):
    def agent(self, quiet=0.2, cap=2.0):
        agents = SimpleNamespace(Agent=type("Agent", (), {"__init__": lambda self, **kw: None}),
                                 StopResponse=StopResponse)
        controller = VoiceController(Call(borrowers()["B001"], OfflineInterpreter(), NOW))
        controller.gather_quiet, controller.gather_max = quiet, cap
        controller.respond = AsyncMock(return_value="")
        agent = build_agent_class(agents)(controller)
        agent.session = SimpleNamespace(say=lambda *a, **k: None)
        return agent, controller

    @staticmethod
    def message(text):
        return SimpleNamespace(text_content=text, content=[text])

    async def test_fragments_are_clubbed_into_one_turn_and_later_ones_dropped(self):
        agent, controller = self.agent()
        controller.note_final("Madam,", "en")
        controller.note_final("मैं रम्या का माँ हूं.", "hi")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("Madam,"))
        controller.respond.assert_awaited_once_with("Madam, मैं रम्या का माँ हूं.")
        # The SDK later delivers the second fragment as its own turn: already handled.
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("मैं रम्या का माँ हूं."))
        controller.respond.assert_awaited_once()
        self.assertIn({"event": "fragment_already_handled"}, controller.events)

    async def test_a_transcript_inside_the_quiet_window_extends_it(self):
        agent, controller = self.agent(quiet=0.3)
        controller.note_final("I cannot pay", "en")

        async def later():
            await asyncio.sleep(0.2)
            controller.note_final("the EMI this month", "en")
        task = asyncio.create_task(later())
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("I cannot pay"))
        await task
        controller.respond.assert_awaited_once_with("I cannot pay the EMI this month")

    async def test_transcript_after_processing_starts_is_ignored_not_sent_to_llm(self):
        agent, controller = self.agent(quiet=0.0)

        async def slow_respond(text):
            controller.note_final("late words", "en")   # arrives while the LLM is working
            return ""
        controller.respond = AsyncMock(side_effect=slow_respond)
        controller.note_final("first part", "en")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("first part"))
        self.assertEqual(controller.respond.await_count, 1)
        self.assertIn({"event": "late_transcript_ignored"}, controller.events)
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("late words"))
        self.assertEqual(controller.respond.await_count, 1)

    async def test_hard_cap_stops_a_caller_who_never_pauses(self):
        agent, controller = self.agent(quiet=5.0, cap=0.3)
        controller.note_final("talking", "en")
        controller.user_speaking = True
        started = asyncio.get_running_loop().time()
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("talking"))
        self.assertLess(asyncio.get_running_loop().time() - started, 1.0)
        controller.respond.assert_awaited_once()

    async def test_new_speech_after_the_reply_is_a_new_turn(self):
        agent, controller = self.agent(quiet=0.0)
        controller.note_final("first", "en")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("first"))
        controller.note_final("second answer", "en")
        with self.assertRaises(StopResponse):
            await agent.handle_turn(self.message("second answer"))
        self.assertEqual(controller.respond.await_count, 2)


if __name__ == "__main__":
    unittest.main()
