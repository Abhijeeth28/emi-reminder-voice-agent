import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from emi_agent.rag import AnswerCache, Chunk, DocumentQA


class FakeStore:
    def __init__(self):
        self.calls = 0
        self.settings = SimpleNamespace(namespace="ns", audience="borrower")

    def search(self, question, top_k):
        self.calls += 1
        return [Chunk(id="a", source="faq.md", line=1, text="Late fee is 2 percent.", audience="borrower")]


class FakeClient:
    model = "m1"

    def __init__(self, answer="Late fee is 2 percent. [S1]", citations=("S1",)):
        self.calls, self.answer, self.citations = 0, answer, list(citations)

    def complete(self, messages, schema, name="x", max_tokens=0):
        self.calls += 1
        return {"answer": self.answer, "citations": self.citations}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class AnswerCacheTests(unittest.TestCase):
    def qa(self, cache, client=None, store=None, version=""):
        return DocumentQA(store or FakeStore(), client or FakeClient(), 4, cache, version)

    def test_hit_skips_retrieval_and_llm_and_normalizes_question(self):
        qa = self.qa(AnswerCache())
        first = qa.answer("What is the late fee?", brief=True)
        second = qa.answer("  what IS the late-fee ??", brief=True)
        self.assertEqual((qa.store.calls, qa.client.calls), (1, 1))
        self.assertEqual(second["answer"], first["answer"])
        self.assertEqual(second["sources"], first["sources"])
        self.assertEqual(second["timings"]["cache"], "hit")

    def test_brief_and_full_answers_are_cached_separately(self):
        qa = self.qa(AnswerCache())
        qa.answer("late fee?", brief=True)
        qa.answer("late fee?", brief=False)
        self.assertEqual(qa.client.calls, 2)

    def test_failures_and_no_evidence_are_not_cached(self):
        cache = AnswerCache()
        bad = self.qa(cache, FakeClient(answer="Fee. [S1]", citations=()))  # mismatch raises
        with self.assertRaises(Exception):
            bad.answer("late fee?", brief=True)
        empty = self.qa(cache, FakeClient(answer="Unknown.", citations=()))
        self.assertEqual(empty.answer("late fee?")["sources"], [])
        self.assertEqual(len(cache), 0)

    def test_ttl_expiry(self):
        clock = Clock()
        cache = AnswerCache(ttl=60, clock=clock)
        qa = self.qa(cache)
        qa.answer("late fee?")
        clock.now += 61
        qa.answer("late fee?")
        self.assertEqual(qa.client.calls, 2)

    def test_version_change_invalidates(self):
        cache = AnswerCache()
        self.qa(cache, version="v1").answer("late fee?")
        other = self.qa(cache, version="v2")
        other.answer("late fee?")
        self.assertEqual(other.client.calls, 1)

    def test_model_change_invalidates(self):
        cache = AnswerCache()
        self.qa(cache).answer("late fee?")
        changed = FakeClient()
        changed.model = "m2"
        qa = self.qa(cache, changed)
        qa.answer("late fee?")
        self.assertEqual(changed.calls, 1)

    def test_file_persists_across_instances_and_clear_removes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sub" / "cache.json"
            self.qa(AnswerCache(path)).answer("late fee?", brief=True)
            self.assertTrue(path.is_file())
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
            reopened = self.qa(AnswerCache(path))
            reopened.answer("late fee?", brief=True)
            self.assertEqual((reopened.store.calls, reopened.client.calls), (0, 0))
            AnswerCache(path).clear()
            self.assertFalse(path.exists())

    def test_corrupt_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            path.write_text("{not json")
            qa = self.qa(AnswerCache(path))
            qa.answer("late fee?")
            self.assertEqual(qa.client.calls, 1)

    def test_offline_extractive_mode_is_not_cached(self):
        cache = AnswerCache()
        qa = DocumentQA(FakeStore(), None, 4, cache)
        qa.answer("late fee?")
        qa.answer("late fee?")
        self.assertEqual((qa.store.calls, len(cache)), (2, 0))


if __name__ == "__main__":
    unittest.main()
