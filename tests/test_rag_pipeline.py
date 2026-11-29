import asyncio
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from emi_agent.config import ConfigError, LLMSettings
from emi_agent.engine import Call, borrowers
from emi_agent.errors import ProviderError
from emi_agent.pdf_ingest import chunks_from_docling
from emi_agent.provider import Decision
from emi_agent.rag import (Chunk, DocumentQA, LocalStore, PineconeStore, RagSettings,
                           call_knowledge, read_documents, search_lumen_knowledge)
from emi_agent.rag_eval import evaluate
from emi_agent.voice_controller import VoiceController


NOW = datetime.fromisoformat('2026-11-28T10:00:00+05:30')


class IngestionTests(unittest.TestCase):
    def test_docling_structure_preserves_provenance_and_bounds_large_elements(self):
        structural = SimpleNamespace(text='Payment dates must be confirmed. ' * 100,
            meta=SimpleNamespace(headings=['Payments', 'Later dates'],
                doc_items=[SimpleNamespace(prov=[SimpleNamespace(page_no=2), SimpleNamespace(page_no=3)])]))
        chunker = SimpleNamespace(chunk=lambda _: [structural])
        settings = RagSettings(chunk_chars=400)
        first = chunks_from_docling(object(), 'policy.pdf', 'v1', settings, chunker)
        second = chunks_from_docling(object(), 'policy.pdf', 'v1', settings, chunker)
        self.assertGreater(len(first), 1)
        self.assertEqual([c.id for c in first], [c.id for c in second])
        self.assertEqual(len(set(c.id for c in first)), len(first))
        for i, chunk in enumerate(first):
            self.assertLessEqual(len(chunk.text), 400)
            self.assertTrue(chunk.text.startswith('Payments > Later dates\n\n'))
            self.assertEqual(chunk.pages, (2, 3))
            self.assertIsNone(chunk.line)
            self.assertEqual(chunk.position, i)
        changed = chunks_from_docling(object(), 'policy.pdf', 'v2', settings, chunker)
        self.assertNotEqual(first[0].id, changed[0].id)

    def test_empty_pdf_and_oversized_headings_fail_clearly(self):
        with self.assertRaises(ConfigError):
            chunks_from_docling(None, 'empty.pdf', 'v', RagSettings(), SimpleNamespace(chunk=lambda _: []))
        structural = SimpleNamespace(text='abc', meta=SimpleNamespace(headings=['h' * 2000], doc_items=[]))
        with self.assertRaises(ConfigError):
            chunks_from_docling(None, 'bad.pdf', 'v', RagSettings(), SimpleNamespace(chunk=lambda _: [structural]))

    def test_markdown_headings_are_searchable_and_local_metadata_roundtrips(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'faq.md').write_text('# Payments\n## Receipts\nReceipts are unavailable.\n## Links\nLinks are mock.\n')
            chunks = read_documents(root)
            store = LocalStore(root / 'index.json')
            store.ingest(chunks)
            receipt = store.search('Receipts', 1)[0]
            self.assertIn('Receipts', receipt.headings)
            self.assertEqual(receipt.source, 'faq.md')
            self.assertTrue(receipt.version)
            self.assertIsNotNone(receipt.score)

    def test_pdf_dispatch_and_parse_failure_prevent_any_ingestion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'manual.pdf').write_bytes(b'%PDF-fixture')
            with patch('emi_agent.pdf_ingest.read_pdf', side_effect=ConfigError('incomplete')):
                with self.assertRaises(ConfigError):
                    read_documents(root)
            with patch('emi_agent.pdf_ingest.read_pdf', return_value=[Chunk('id', 'content', 'manual.pdf', None, pages=(1,))]):
                self.assertEqual(read_documents(root)[0].pages, (1,))

    def test_document_symlink_cannot_read_external_pdf(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            other = Path(outside) / 'private.pdf'
            other.write_bytes(b'%PDF')
            (root / 'link.pdf').symlink_to(other)
            with patch('emi_agent.pdf_ingest.read_pdf') as parse:
                with self.assertRaises(ConfigError):
                    read_documents(root)
                parse.assert_not_called()

    def test_offline_pdf_cannot_initialize_models_or_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'scan.pdf').write_bytes(b'%PDF')
            with patch('emi_agent.pdf_ingest.read_pdf') as parse:
                with self.assertRaises(ConfigError):
                    read_documents(root, allow_pdf=False)
                parse.assert_not_called()


class PineconeAndAnswerTests(unittest.TestCase):
    def test_pinecone_metadata_filter_scores_and_threshold(self):
        store = PineconeStore(RagSettings(api_key='private-key', host='test.pinecone.io', min_score=.7, timeout=3))
        response = {'matches': [{'_id':'a','chunk_text':'Pay safely','source':'faq.pdf','pages':[3],
                                 'headings':['Payments'],'version':'v1','_score':.9},
                                {'_id':'b','chunk_text':'Other','source':'faq.pdf','_score':.4}]}
        with patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as send:
            result = store.search('How do I pay?', 4)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].pages, (3,))
        self.assertEqual(result[0].score, .9)
        self.assertEqual(send.call_args.kwargs['timeout'], 3)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload['filter'], {'audience':{'$eq':'borrower'}})
        self.assertIn('pages', payload['include_fields'])
        with patch.object(store, 'request', return_value={}) as upload:
            store.ingest(result)
        self.assertEqual(upload.call_args.args[1]['documents'][0]['pages'], ['3'])
        self.assertNotIn('line', upload.call_args.args[1]['documents'][0])

    def test_tool_returns_evidence_without_generation(self):
        store = Mock()
        store.search.return_value = [Chunk('id','Evidence','faq.pdf',None,pages=(2,))]
        result = search_lumen_knowledge(store, 'Question', 2)
        self.assertEqual(result['chunks'][0].pages, (2,))
        self.assertGreaterEqual(result['retrieval_seconds'], 0)
        store.search.assert_called_once_with('Question', 2)

    def test_brief_answer_citations_abstention_and_no_tool_claims(self):
        store, client = Mock(), Mock()
        store.search.return_value = [Chunk('id','No receipt service.','faq.pdf',None,pages=(2,))]
        qa = DocumentQA(store, client)
        client.complete.return_value = {'answer':'There is no receipt service. [S1]', 'citations':['S1']}
        result = qa.answer('Can I get a receipt?', brief=True)
        self.assertEqual(result['sources'][0]['pages'], (2,))
        self.assertIn('answer_seconds', result['timings'])
        for answer in ('word ' * 80 + '[S1]', "I'll waive the charge. [S1]"):
            client.complete.return_value = {'answer':answer, 'citations':['S1']}
            with self.assertRaises(ProviderError):
                qa.answer('Question', brief=True)
        client.complete.return_value = {'answer':'No evidence.', 'citations':[]}
        self.assertFalse(qa.answer('Question', brief=True)['sources'])

    def test_eval_counts_errors_and_ranks_and_labels_unsupported(self):
        store = Mock()
        store.search.side_effect = [[Chunk('id','Text','faq.pdf',None,headings=('Dates',))], ProviderError('failure')]
        report = evaluate(store, [{'id':'date','question':'When?','source':'faq.pdf','heading':'Dates'}], repeats=2)
        self.assertEqual(report['summary']['errors'], 1)
        self.assertEqual(report['summary']['recall_at_k'], .5)
        self.assertIsNone(report['summary']['unsupported_abstention_rate'])


class CallKnowledgeTests(unittest.TestCase):
    def test_offline_or_disabled_calls_do_not_construct_remote_store(self):
        with patch.dict('os.environ', {'RAG_CALL_ENABLED':'true'}, clear=True), patch('emi_agent.rag.create_store') as create:
            self.assertIsNone(call_knowledge(LLMSettings('ifm','model'), offline=True))
            create.assert_not_called()
        with patch.dict('os.environ', {'RAG_CALL_ENABLED':'true', 'RAG_AUDIENCE':'project'}, clear=True):
            with self.assertRaises(ConfigError):
                call_knowledge(LLMSettings('ifm','model'))

    def make(self, decision=None):
        self.interpreter = Mock(model='test')
        self.interpreter.interpret.return_value = decision or Decision('knowledge')
        self.knowledge = Mock()
        self.knowledge.answer.return_value = {'answer':'No real SMS is sent. [S1]',
            'sources':[{'id':'S1','source':'faq.pdf','pages':[1]}], 'timings':{'retrieval_seconds':.02}}
        return Call(borrowers()['B001'], self.interpreter, NOW, knowledge=self.knowledge)

    def test_no_lookup_before_verification_and_no_mutation_after_answer(self):
        call = self.make()
        call.step('What is an EMI?')
        self.knowledge.answer.assert_not_called()
        call.step('4821')
        call.pending_date, call.stage = '2026-12-02', 'confirm_date'
        result = call.step('Do you send a real SMS? My digits were 4821')
        self.assertNotIn('[S1]', result)
        self.assertNotIn('4821', self.knowledge.answer.call_args.args[0])
        self.assertEqual(call.stage, 'confirm_date')
        self.assertEqual(call.pending_date, '2026-12-02')
        self.assertIsNone(call.result.promise_to_pay_date)
        self.assertEqual(call.payments.receipts, [])

    def test_hardship_dispute_stop_and_failure_preserve_trusted_state(self):
        for decision in (Decision('hardship', hardship=True), Decision('dispute', dispute=True), Decision('stop')):
            call = self.make(decision)
            call.step('4821')
            call.step('Priority intent')
            self.knowledge.answer.assert_not_called()
        call = self.make()
        call.step('4821')
        self.knowledge.answer.side_effect = ProviderError('private exception')
        result = call.step('What is an EMI?')
        self.assertNotIn('private', result)
        self.assertFalse(call.done)
        self.assertEqual(call.result.outcome, 'incomplete')


class VoiceKnowledgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupted_lookup_cannot_speak_or_commit_stale_answer(self):
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        def delayed(*args, **kwargs):
            started.set()
            try:
                release.wait(2)
                return {'answer':'Stale answer [S1]', 'sources':[{'id':'S1'}]}
            finally:
                finished.set()
        interpreter = Mock(model='test')
        interpreter.interpret.return_value = Decision('knowledge')
        knowledge = SimpleNamespace(answer=delayed)
        call = Call(borrowers()['B001'], interpreter, NOW, knowledge=knowledge)
        controller = VoiceController(call)
        await controller.respond('4821')
        task = asyncio.create_task(controller.respond('What is an EMI?'))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            controller.interrupt()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await controller.respond('stop')
        finally:
            release.set()
            await asyncio.to_thread(finished.wait, 1)
        self.assertEqual(call.result.outcome, 'stopped')
        self.assertFalse(any(e.get('tool') == 'search_lumen_knowledge' for e in call.events))
        self.assertEqual(call.payments.receipts, [])

    async def test_voice_knowledge_response_hides_sources_and_failure_recovers(self):
        interpreter = Mock(model='test')
        interpreter.interpret.return_value = Decision('knowledge')
        knowledge = Mock()
        knowledge.answer.return_value = {'answer':'No real SMS is sent. [S1]', 'sources':[{'id':'S1'}]}
        call = Call(borrowers()['B001'], interpreter, NOW, knowledge=knowledge)
        controller = VoiceController(call)
        await controller.respond('4821')
        reply = await controller.respond('Are links real?')
        self.assertNotIn('[S1]', reply)
        knowledge.answer.side_effect = OSError('network')
        self.assertIn("couldn't check", await controller.respond('Are links real?'))
        self.assertFalse(call.done)
