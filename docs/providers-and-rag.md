# Provider configuration and RAG

Python remains the backend. Create .env from .env.example only for first setup;
preserve existing credentials. Shell variables override .env; loading never
executes shell expressions.
`--show-config` prints selections without keys and makes no network requests.
IFM K2 Horizon is the default when LLM_PROVIDER and LLM_MODEL are absent; explicit
environment settings still take precedence. Only IFM_API_KEY is needed for that
default LLM selection.

## LLM

| Provider | LLM_PROVIDER | LLM_MODEL example | Credential |
|---|---|---|---|
| Groq | groq | openai/gpt-oss-20b | GROQ_API_KEY |
| IFM (current choice) | ifm | IFM/K2-Horizon-375B-A23B | IFM_API_KEY |
| xAI Grok | xai (alias grok) | An available Grok text model | XAI_API_KEY |
| OpenAI | openai | An available Responses/structured-output model | OPENAI_API_KEY |

Groq and xAI Grok are separate services. The `openai/` prefix on Groq's GPT-OSS
model describes its model family; it does not require an OpenAI API key. Only
the selected provider's key is used; there is no automatic fallback. Set
LLM_PROVIDER=offline for the local EMI rules.
LLM_TIMEOUT_SECONDS defaults to 30. Legacy XAI_MODEL/XAI_TIMEOUT_SECONDS are
fallbacks only when generic settings are absent, not explicitly empty.

LLMClient.complete(messages, schema, ...) is shared by EMI intent extraction
and document answers (ResponsesClient remains a compatibility alias). IFM uses
Chat Completions with response_format; Groq, xAI and OpenAI use Responses with
text.format. Completed decisions are validated before backend state
changes. Model availability must be checked against the actual account.
LLM_MAX_OUTPUT_TOKENS overrides the per-task limit; the default for Groq/IFM is
4096 to leave room for reasoning. Groq GPT-OSS uses low reasoning effort. IFM's
reasoning remains at its provider default and is not displayed or persisted.
Truncated/incomplete outputs are rejected without acting on partial JSON.
References: [xAI](https://docs.x.ai/developers/model-capabilities/text/structured-outputs),
[OpenAI](https://developers.openai.com/api/reference/resources/responses/methods/create),
[Groq Responses](https://console.groq.com/docs/responses-api),
[Groq structured models](https://console.groq.com/docs/structured-outputs),
[IFM Chat Completions](https://docs.ifm.ai/docs/chat-completions.md), and
[IFM structured output](https://docs.ifm.ai/docs/structured-output.md).

## Microsoft and Deepgram speech wrappers

ASR and TTS can select different providers. `microsoft` aliases `azure`.

| Component | Settings |
|---|---|
| Deepgram ASR | ASR_PROVIDER=deepgram, ASR_MODEL=nova-3, ASR_LANGUAGE=en-US, DEEPGRAM_API_KEY |
| Azure ASR | ASR_PROVIDER=azure, ASR_MODEL empty, ASR_LANGUAGE=en-US, AZURE_SPEECH_KEY and AZURE_SPEECH_REGION |
| Azure TTS | TTS_PROVIDER=azure, TTS_MODEL empty, TTS_VOICE=en-US-JennyNeural, TTS_LANGUAGE=en-US, Azure key/region |
| Deepgram TTS | TTS_PROVIDER=deepgram, TTS_MODEL=aura-2-asteria-en, TTS_VOICE empty, DEEPGRAM_API_KEY |

Azure selects languages/voices rather than generic model IDs. Azure ASR accepts
comma-separated candidate languages. Deepgram TTS model IDs include the voice and
language; no separate TTS language parameter is passed to its plugin. Configure
ASR_SAMPLE_RATE/TTS_SAMPLE_RATE as supported by the chosen provider.

speech.py defines SpeechAdapter and a registry. New providers implement
create_asr/create_tts and call speech_providers.register(name, adapter); callers
keep the same interface. Components implement LiveKit's standard STT/TTS APIs:

```python
from emi_agent.config import SpeechSettings
from emi_agent.provider import load_env
from emi_agent.speech import speech_providers

load_env()
# Run on the main thread, before starting any LiveKit worker threads.
speech_providers.preload(SpeechSettings.from_env("ASR"), SpeechSettings.from_env("TTS"))

async def build_voice_components():
    asr = speech_providers.create_asr(SpeechSettings.from_env("ASR"))
    tts = speech_providers.create_tts(SpeechSettings.from_env("TTS"), streaming=True)
    return asr, tts  # The worker owns streams and awaits aclose() on shutdown.
```

Plugin registration runs during import and LiveKit requires it on the main
thread. The voice entrypoint preloads selected providers before launching the
worker. Models and their async resources are still created inside the worker.
Custom adapters with registration-time imports should implement preload().

When native incremental-text TTS is unavailable, streaming=True adds LiveKit's
sentence-buffered StreamAdapter. This does not give Azure native text streaming
or establish latency. Use one adaptation layer when connecting AgentSession.
The local voice console uses these factories and SDK interruption handling;
see [voice testing](voice-testing.md) for setup and unverified audio behavior.

Optional installation: `python -m pip install -r requirements-voice.txt` with
**Python 3.11**. `.venv-voice` (created by `scripts/setup-voice.sh`) has Python 3.11 and the speech
packages; the system `python3` may be older and is not supported. Earlier SDK/plugin construction
checks passed; real hardware and provider audio remain unverified. Lazy imports
keep speech packages out of terminal execution.
API references: [Azure](https://docs.livekit.io/reference/python/livekit/plugins/azure/index.html),
[Deepgram](https://docs.livekit.io/reference/python/livekit/plugins/deepgram/index.html),
[stream adapter](https://docs.livekit.io/reference/python/livekit/agents/tts/index.html).

## Document answers

Flow: selected files → source/line/page-aware chunks → retrieval → top passages →
selected LLM → answer with citations. RetrievalStore exposes ingest/search.
LocalStore persists a JSON corpus and uses lexical BM25, not semantic embeddings.
PineconeStore uses integrated embedding search independently of the answer LLM.

Pinecone is the selected hosted backend. For the local lexical baseline, set
RAG_BACKEND=local, RAG_DOCUMENTS_DIR=knowledge, RAG_INDEX_PATH=.rag/index.json
and RAG_TOP_K=4. Run --rag-ingest, then --mode documents. Local ingestion replaces
the index. Supported files: UTF-8 .md/.txt (1 MB) and PDFs (20 MB/100 pages),
at most 200 files. PDFs need optional requirements-rag.txt and Docling models.
Hidden/unsupported files are skipped; escaping symlinks are rejected.
Select a knowledge directory intentionally; borrower fixtures, secrets and source
code are not required. The bundled corpus contains fictional demo information.

No-match queries skip generation. Answers must use retrieved source IDs inline;
missing or unavailable citations are rejected. Document content is passed as
untrusted data. Citation validation establishes source membership, **not factual
entailment**; relevance/grounding and prompt-injection robustness need real evals.
Standalone Q&A does not execute reminder tools or persist borrower outcomes.
With RAG_CALL_ENABLED=true, verified terminal/voice calls can also answer general
EMI knowledge questions while preserving trusted call state. See
[the current pipeline](rag-pipeline.md) for Docling PDF ingestion, provenance,
retrieval evaluation and the framework decision (no LangChain dependency).

## Pinecone

Pinecone is appropriate for a hosted/shared application. Local retrieval keeps
the laptop demo independent of a service. No index was created and no documents
were uploaded during implementation.

The developer's earlier normal-terminal request succeeded with zero matches. The
latest agent-side real query failed DNS before reaching the service. Neither
that failure nor local tests establish current remote contents. See
[connectivity and ingestion checks](pinecone-connectivity.md).

Use an existing **document index** with integrated embedding on chunk_text:

```json
{"fields": {"chunk_text": {"type": "string", "embed": {}}}}
```

The embedding model is selected in the Pinecone index schema, not LLM_MODEL;
Pinecone embeds documents and queries consistently. This adapter targets Documents
API **2026-07**, not legacy vector indexes. See [index setup](https://docs.pinecone.io/guides/get-started/quickstart)
and [semantic search](https://docs.pinecone.io/guides/search/semantic-search).

```dotenv
RAG_BACKEND=pinecone
PINECONE_API_KEY=your-local-key
PINECONE_INDEX_HOST=your-index-host.pinecone.io
PINECONE_NAMESPACE=lumen-docs-v1
RAG_AUDIENCE=borrower
RAG_CALL_ENABLED=true
RAG_TIMEOUT_SECONDS=8
RAG_MIN_SCORE=
RAG_PDF_OCR=false
RAG_CHUNK_CHARS=1800
```

--rag-ingest now uploads chunks and may incur costs. It does not provision or
delete infrastructure/documents. Re-ingesting identical content uses stable IDs.
Use a new namespace for changed/removed documents to avoid retaining stale chunks.
Writes are eventually searchable; successful upsert does not prove search readiness.
Failures/timeouts are surfaced without automatic retries. Use a dedicated corpus
namespace; this prototype does not implement multi-tenant access control.

Search uses an audience metadata filter by default. Older untagged records need
re-ingestion before they appear in borrower results. RAG_MIN_SCORE is optional
and requires calibration; it is not a correctness probability. Configuration,
preview and evaluation commands do not upload documents.

--offline requires RAG_BACKEND=local, prevents remote retrieval/uploads, and
returns excerpts instead of a generated answer. Offline parsing requires a
text-only corpus; it does not initialize PDF models. Local vector embeddings
remain outside scope. Use --rag-preview in normal mode to inspect Docling output
without uploading it; first use may download parsing/OCR model assets.

## LLM fallback

The fallback is on by default (provider `openai`, model `gpt-4o-mini`) when
the provider's key is set. If the flag is unset and the key is missing, it stays
off. `LLM_FALLBACK_ENABLED=false` turns it off. Override with
`LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_MODEL`
(for example `gpt-4o-mini`) and the provider's key (`OPENAI_API_KEY`). The
primary request keeps running. If it has not answered after
`LLM_FALLBACK_AFTER_SECONDS` (default 4), or fails sooner, the same request goes
to the fallback and the first valid answer wins. Both requests can be billed:
a slow primary is not cancelled. Logs show `llm.fallback_started` and
`llm.winner` (with `fallback_used`). The fallback receives the same redacted
intent input or document excerpts as the primary. With the flag false, no fallback client is created and no fallback request is
made. With the flag explicitly true, a missing model or key fails at startup. Mocked tests do not prove the
live OpenAI request; check a real call before relying on it.
