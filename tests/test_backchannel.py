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

    async def test_real_utterance_cancels_pending_and_responds(self):
        agent, controller = self.agent()
        controller.respond = AsyncMock(return_value="")
        calls = []
        controller.interrupt = lambda: calls.append(1)
        with self.assertRaises(StopResponse):
            await agent.handle_turn(SimpleNamespace(text_content="Yes.", content=["Yes."]))
        self.assertEqual(calls, [1])
        controller.respond.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
