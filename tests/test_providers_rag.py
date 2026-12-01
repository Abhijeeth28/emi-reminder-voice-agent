import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from emi_agent.config import ConfigError, LLMSettings, SpeechSettings
from emi_agent.errors import ProviderError
from emi_agent.llm import LLMClient, ResponsesClient
from emi_agent.provider import create_interpreter, OfflineInterpreter
from emi_agent.rag import Chunk, DocumentQA, LocalStore, PineconeStore, RagSettings, read_documents
from emi_agent.speech import SpeechProviders, speech_providers


class ConfigurationTests(unittest.TestCase):
    def test_llm_selection_uses_only_selected_key(self):
        env = {"LLM_PROVIDER": "openai", "LLM_MODEL": "test-gpt", "XAI_API_KEY": "wrong",
               "OPENAI_API_KEY": "right", "XAI_MODEL": "legacy"}
        settings = LLMSettings.from_env(env)
        self.assertEqual((settings.provider, settings.model, settings.api_key), ("openai", "test-gpt", "right"))
        self.assertNotIn("right", repr(settings))
        with self.assertRaises(ConfigError):
            ResponsesClient(LLMSettings.from_env({"LLM_PROVIDER": "openai", "XAI_API_KEY": "wrong", "LLM_MODEL": "test"}))

    def test_legacy_and_new_llm_settings_precedence(self):
        legacy = LLMSettings.from_env({"LLM_PROVIDER": "xai", "XAI_MODEL": "legacy", "XAI_TIMEOUT_SECONDS": "12"})
        self.assertEqual((legacy.model, legacy.timeout), ("legacy", 12))
        current = LLMSettings.from_env({"LLM_PROVIDER": "grok", "LLM_MODEL": "new", "XAI_MODEL": "old"})
        self.assertEqual((current.provider, current.model), ("xai", "new"))
        for env in ({"LLM_PROVIDER": "invalid"}, {"LLM_TIMEOUT_SECONDS": "nan"}, {"LLM_TIMEOUT_SECONDS": "0"}):
            with self.assertRaises(ConfigError):
                LLMSettings.from_env(env)
        self.assertIsInstance(create_interpreter(LLMSettings("offline", "")), OfflineInterpreter)

    def test_ifm_is_default_without_provider_or_model(self):
        settings = LLMSettings.from_env({"IFM_API_KEY": "test-ifm"})
        self.assertEqual(settings.provider, "ifm")
        self.assertEqual(settings.model, "IFM/K2-Horizon-375B-A23B")
        self.assertEqual(settings.api_key, "test-ifm")
        self.assertEqual(settings.max_output_tokens, 4096)
        self.assertEqual(LLMSettings.from_env({"LLM_MODEL": ""}).model, "")

    def test_both_llm_http_routes_and_credentials(self):
        for provider, endpoint in (("xai", "https://api.x.ai/v1/responses"),
                                   ("openai", "https://api.openai.com/v1/responses"),
                                   ("groq", "https://api.groq.com/openai/v1/responses")):
            response = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"answer":"ok"}'}]}]}
            with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
                answer = ResponsesClient(LLMSettings(provider, "test-model", "test-key")).complete([], {})
            self.assertEqual(answer, {"answer": "ok"})
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, endpoint)
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key")

    def test_groq_and_ifm_keys_are_independent(self):
        env = {"GROQ_API_KEY": "groq-only", "IFM_API_KEY": "ifm-only", "XAI_API_KEY": "xai-only",
               "OPENAI_API_KEY": "openai-only", "LLM_MODEL": "test-model"}
        for name in ("groq", "ifm"):
            settings = LLMSettings.from_env(dict(env, LLM_PROVIDER=name))
            self.assertEqual(settings.api_key, name + "-only")
            self.assertEqual(settings.max_output_tokens, 4096)
        settings = LLMSettings.from_env({"LLM_PROVIDER": "groq", "LLM_MODEL": "test", "XAI_API_KEY": "wrong"})
        with self.assertRaises(ConfigError):
            LLMClient(settings)
        self.assertEqual(LLMSettings.from_env({"LLM_PROVIDER": "grok"}).provider, "xai")

    def test_ifm_chat_contract_ignores_reasoning_and_rejects_truncation(self):
        messages = [{"role": "user", "content": "hello"}]
        schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}
        response = {"choices": [{"finish_reason": "stop", "message": {
            "content": '{"answer":"hello"}', "reasoning_content": "private reasoning"}}]}
        settings = LLMSettings("ifm", "IFM/K2-Horizon-375B-A23B", "test-ifm-key", max_output_tokens=4096)
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
            answer = LLMClient(settings).complete(messages, schema)
        self.assertEqual(answer, {"answer": "hello"})
        request = send.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.ifm.ai/v1/chat/completions")
        self.assertEqual(payload["messages"], messages)
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertNotIn("input", payload)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-ifm-key")
        response["choices"][0]["finish_reason"] = "length"
        for value in (response, {"choices": []}, {"choices": [{"finish_reason": "stop", "message": {"content": "bad-json"}}]}):
            with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(value).encode())):
                with self.assertRaises(ProviderError):
                    LLMClient(settings).complete(messages, schema)

    def test_groq_reasoning_budget_and_incomplete_output(self):
        settings = LLMSettings("groq", "openai/gpt-oss-20b", "test-key", max_output_tokens=4096)
        response = {"status": "incomplete", "output": []}
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
            with self.assertRaises(ProviderError):
                LLMClient(settings).complete([], {}, max_tokens=400)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload["max_output_tokens"], 4096)
        self.assertEqual(payload["reasoning"], {"effort": "low"})


class SpeechTests(unittest.TestCase):
    def test_preload_registers_each_selected_provider_once(self):
        registry = SpeechProviders()
        adapter = SimpleNamespace(preload=Mock())
        registry.register("azure", adapter)
        registry.preload(SpeechSettings("microsoft"), SpeechSettings("azure"))
        adapter.preload.assert_called_once_with()

    def test_preload_refuses_worker_thread_registration(self):
        registry = SpeechProviders()
        adapter = SimpleNamespace(preload=Mock())
        registry.register("custom", adapter)
        errors = []
        def worker():
            try:
                registry.preload(SpeechSettings("custom"))
            except ConfigError as error:
                errors.append(error)
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        adapter.preload.assert_not_called()

    def test_all_four_provider_components_map_configuration(self):
        for provider in ("deepgram", "microsoft"):
            env = {"ASR_PROVIDER": provider, "TTS_PROVIDER": provider, "DEEPGRAM_API_KEY": "dg-key",
                   "AZURE_SPEECH_KEY": "azure-key", "AZURE_SPEECH_REGION": "eastus"}
            asr, tts = SpeechSettings.from_env("ASR", env), SpeechSettings.from_env("TTS", env)
            fake = SimpleNamespace(STT=Mock(return_value="asr"), TTS=Mock(return_value="tts"))
            with patch("emi_agent.speech.import_module", return_value=fake) as imported:
                self.assertEqual(speech_providers.create_asr(asr), "asr")
                self.assertEqual(speech_providers.create_tts(tts), "tts")
            self.assertIn("livekit.plugins." + ("azure" if provider == "microsoft" else provider), imported.call_args.args)
            if provider == "deepgram":
                self.assertEqual(fake.STT.call_args.kwargs["model"], "nova-3")
                self.assertEqual(fake.TTS.call_args.kwargs["model"], "aura-2-asteria-en")
            else:
                self.assertEqual(fake.STT.call_args.kwargs["language"], ["en-US"])
                self.assertEqual(fake.TTS.call_args.kwargs["voice"], "en-US-JennyNeural")
            self.assertNotIn("key", json.dumps(asr.public()))
            self.assertNotIn("dg-key", repr(asr))

    def test_missing_credentials_and_invalid_combinations_fail_before_import(self):
        cases = [SpeechSettings("azure"), SpeechSettings("deepgram", model="nova-3"),
                 SpeechSettings("azure", model="nova-3", api_key="key", region="region")]
        with patch("emi_agent.speech.import_module") as imported:
            for settings in cases:
                with self.assertRaises(ConfigError):
                    speech_providers.create_asr(settings)
            with self.assertRaises(ConfigError):
                speech_providers.create_tts(SpeechSettings("deepgram", "aura-2-asteria-en", voice="azure-voice", api_key="key"))
            imported.assert_not_called()

    def test_azure_streaming_is_adapted_only_when_needed(self):
        component = SimpleNamespace(capabilities=SimpleNamespace(streaming=False))
        fake_plugin = SimpleNamespace(TTS=Mock(return_value=component))
        adapter = Mock(return_value="adapted")
        settings = SpeechSettings("azure", voice="en-US-JennyNeural", sample_rate=24000, api_key="key", region="eastus")
        with patch("emi_agent.speech.import_module", side_effect=[fake_plugin, SimpleNamespace(StreamAdapter=adapter)]):
            self.assertEqual(speech_providers.create_tts(settings, streaming=True), "adapted")
        adapter.assert_called_once_with(tts=component)

    def test_registry_accepts_a_new_provider_without_changing_callers(self):
        registry = SpeechProviders()
        adapter = SimpleNamespace(create_asr=Mock(return_value="custom-asr"), create_tts=Mock(return_value="custom-tts"))
        registry.register("custom", adapter)
        self.assertEqual(registry.create_asr(SpeechSettings("custom")), "custom-asr")
        self.assertEqual(registry.create_tts(SpeechSettings("custom")), "custom-tts")
        with self.assertRaises(ConfigError):
            registry.register("custom", adapter)
        with self.assertRaises(ConfigError):
            registry.create_asr(SpeechSettings("unknown"))

    def test_missing_optional_packages_are_actionable(self):
        with patch("emi_agent.speech.import_module", side_effect=ImportError("private-details")):
            with self.assertRaises(ProviderError) as caught:
                speech_providers.create_asr(SpeechSettings("deepgram", "nova-3", api_key="key"))
        self.assertIn("requirements-voice.txt", str(caught.exception))
        self.assertNotIn("private-details", str(caught.exception))


class RetrievalTests(unittest.TestCase):
    def test_ingestion_retrieval_and_no_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manual.md").write_text("Payment links are simulated.\nNo SMS is delivered.\n")
            (root / ".hidden.txt").write_text("private hidden")
            (root / "ignored.json").write_text('{"secret":"no"}')
            chunks = read_documents(root)
            self.assertEqual(len(chunks), 1)
            self.assertEqual((chunks[0].source, chunks[0].line), ("manual.md", 1))
            store = LocalStore(root / "index.json")
            store.ingest(chunks)
            self.assertEqual(store.search("payment links", 3)[0].id, chunks[0].id)
            self.assertEqual(store.search("volcanology", 3), [])
            store.ingest(chunks)
            self.assertEqual(len(store.search("payment", 3)), 1)

    def test_long_lines_chunked_and_external_symlinks_refused(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            (root / "long.md").write_text("x" * 6000)
            chunks = read_documents(root)
            self.assertGreater(len(chunks), 1)
            self.assertTrue(all(len(chunk.text) <= 1800 for chunk in chunks))
            external = Path(outside) / "secret.txt"
            external.write_text("outside")
            (root / "link.txt").symlink_to(external)
            with self.assertRaises(ConfigError):
                read_documents(root)

    def test_cited_answer_and_excerpts_are_data_not_system_instructions(self):
        store = Mock()
        store.search.return_value = [Chunk("id", "Mock sends never deliver SMS.", "faq.md", 7)]
        client = Mock()
        client.complete.return_value = {"answer": "No real SMS is sent. [S1]", "citations": ["S1"]}
        result = DocumentQA(store, client).answer("Is SMS delivered?")
        self.assertEqual(result["sources"], [{"id": "S1", "source": "faq.md", "line": 7}])
        messages = client.complete.call_args.args[0]
        self.assertNotIn("Mock sends never", messages[0]["content"])
        self.assertIn("Mock sends never", messages[1]["content"])

    def test_missing_sources_skip_generation_and_bad_citations_withhold_answer(self):
        store, client = Mock(), Mock()
        store.search.return_value = []
        self.assertFalse(DocumentQA(store, client).answer("anything")["sources"])
        client.complete.assert_not_called()
        store.search.return_value = [Chunk("id", "text", "file.md", 1)]
        for value in ({"answer": "False [S9]", "citations": ["S9"]},
                      {"answer": "Missing inline", "citations": ["S1"]}):
            client.complete.return_value = value
            with self.assertRaises(ProviderError):
                DocumentQA(store, client).answer("question")
        client.complete.side_effect = [{"answer": "Missing inline", "citations": ["S1"]},
                                       {"answer": "Fixed [S1]", "citations": ["S1"]}]
        self.assertEqual(DocumentQA(store, client).answer("question")["answer"], "Fixed [S1]")
        client.complete.side_effect = None
        client.complete.return_value = {"answer": "Unsupported invented response", "citations": []}
        self.assertNotIn("invented", DocumentQA(store, client).answer("question")["answer"])

    def test_pinecone_routes_namespace_and_embedding_contract(self):
        settings = RagSettings(backend="pinecone", api_key="pc-key", host="example.svc.region.pinecone.io", namespace="corpus-v1")
        store = PineconeStore(settings)
        response = {"matches": [{"_id": "id", "_score": 0.9, "chunk_text": "answer", "source": "faq.md", "line": 2}]}
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as send:
            results = store.search("question", 4)
        self.assertEqual(results[0].source, "faq.md")
        request = send.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/namespaces/corpus-v1/documents/search"))
        payload = json.loads(request.data)
        self.assertEqual(payload["score_by"][0]["type"], "embed")
        self.assertNotIn("pc-key", repr(settings))
        with self.assertRaises(ConfigError):
            PineconeStore(RagSettings(backend="pinecone", api_key="pc-key", host="attacker.example"))

    def test_pinecone_batches_and_ids_are_stable(self):
        store = PineconeStore(RagSettings(api_key="key", host="example.pinecone.io"))
        chunks = [Chunk(str(i), "body", "source.md", i + 1) for i in range(100)]
        with patch.object(store, "request", return_value={}) as request:
            self.assertEqual(store.ingest(chunks), 100)
        self.assertEqual([len(call.args[1]["documents"]) for call in request.call_args_list], [96, 4])


if __name__ == "__main__":
    unittest.main()
