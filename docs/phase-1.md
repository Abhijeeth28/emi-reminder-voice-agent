# Phase 1: terminal foundation

> **Historical record.** This describes the first, text-only phase. Statements below about
> English-only support, missing audio and test counts were true at that checkpoint. Current scope and
> evidence are in [project-status.md](project-status.md) and [design-decisions.md](design-decisions.md).

This is a **historical implementation record**. Provider selections, future-tense
statements and test counts below describe their respective checkpoints, not the
current runtime. See [current status](project-status.md) for the maintained view,
[RAG pipeline](rag-pipeline.md) for knowledge integration and
[voice testing](voice-testing.md) for local audio setup.

The developer's instruction to start implementation authorizes this phase. The prior
review documents remain useful requirements; their original status describes
the state before this phase.

Implemented: a Python standard-library terminal app, five fictional borrowers,
local verification, a configurable Grok Responses API intent adapter, an offline
rule-based demo, explicit conversation state, confirmed dates/callback preferences,
mock link outcomes, and per-call JSON records. The first phase supported English text only.

Validation uses the standard-library unittest runner. Fourteen fixed-input local
branch scenarios repeat three times to check state isolation; additional tests
cover backend verification, privacy boundaries, corrections, tool failure,
provider errors, configuration and the mocked xAI HTTP contract. Repetition of
deterministic tests is not evidence of stochastic conversational reliability.

Observed validation: all 13 unittest methods passed, including the 42 repeated
scenario executions. Four subprocess CLI smoke checks passed: on-time payment,
mock-send timeout, immediate stop, and EOF. Each produced one outcome JSON file;
the verification answer was absent from the saved record.

One actual defect found and fixed: an ownership dispute before verification
entered the follow-up state, but a later closing answer was routed back into
verification. Closing the follow-up is now handled before the verification gate.
This is a backend regression finding, not an observed Grok or audio failure.

No live Grok calls, paid provider evaluation, real delivery, microphone input,
TTS, barge-in, or audio latency have been validated in this phase. Model access
and actual network integration must be checked with local credentials. Text
processing timings are not speech latency. The full 20-scenario matrix is not
yet an adaptive automated evaluation suite.

## Provider and RAG extension

The developer subsequently requested environment-selected providers and document RAG.
Python is retained. A shared LLM client supports Groq, IFM, xAI Grok and OpenAI; independent
speech factories support Microsoft/Azure and Deepgram, and document Q&A supports
local lexical retrieval or a Pinecone document index with integrated embeddings.
See [configuration and setup](providers-and-rag.md). Speech is not yet connected
to terminal audio; Q&A remains separate from borrower verification.

Validation now includes all four LLM routes, four speech constructor mappings,
registry extension, lazy dependency failures, local retrieval, citations, and
mocked Pinecone requests. These do not establish live integration or relevance.
No live LLM/speech calls or Pinecone document uploads were made.

Initial extension validation: all 27 test methods passed, including the existing 42
repeated offline branch executions. Subprocess smoke checks passed for safe
configuration display, local document ingestion and cited excerpt retrieval,
and the existing EMI terminal stop/outcome flow. Temporary indexes/outcomes were
used for those checks. Live credentials were not exercised.

The later Groq/IFM extension passes 30 test methods. Groq uses Responses API and
GPT-OSS 20B; IFM uses Chat Completions and K2 Horizon with JSON-schema output.
Each provider uses its own credential. At this checkpoint Groq was selected; IFM was available
through LLM_PROVIDER=ifm and its model ID. Minimal connection checks for both
were attempted but did not succeed in this environment. Authentication, account
model access, output quality and live latency therefore remain unverified.

## Local voice adapter

The developer then authorized the microphone/speaker flow and selected IFM as the
active LLM. `emi_agent.voice` provides a local LiveKit console entrypoint, generic
ASR/TTS components, Silero VAD, backend-owned turns, cancellation of stale
classification, silence check-ins and outcome persistence. See
[voice-testing.md](voice-testing.md). This is a separate executable from the
original text CLI; no LiveKit Cloud or Pinecone connection is needed for it.

Validation: 39 test methods passed, including fake full-session execution,
spoken verification, family/ambiguous-code rejection, stale-send cancellation,
silence/provider failure recovery, redaction and resource cleanup. Real audio,
STT quality, TTS playback, barge-in effectiveness and audible latency have not
been tested. The readiness check reports Python 3.9, missing speech dependencies
and failed DNS for the selected providers in this environment.

Remaining: real-provider smoke conversations and measured failure analysis;
adaptive repeated scenarios with expected outcomes, scoring and honest report;
flexible speech-friendly responses; English/Hindi handling; real provider timeout
and barge-in probes; a 3–5 minute recorded demo.

Voice startup regression: cold plugin imports inside the console worker raised
`Plugins must be registered on the main thread`. Selected providers are now
preloaded on the main thread. The original failure was reproduced with the real
installed SDK, and worker-thread model/session construction passed after the fix.
The suite now passes 46 methods, including startup import ordering and prevention
of worker-thread registration. Audio capture/playback remains unverified.

## Docling and Pinecone knowledge integration

The RAG work added: Docling
PDF parsing, heading-aware bounded chunks, Pinecone integrated embeddings,
source/page/version metadata, a retrieval tool and brief knowledge answers in
verified terminal/voice calls. LangChain was not added; existing interfaces and
the trusted state machine provide orchestration. Call knowledge was enabled in
the local `.env`, preserving provider credentials and namespace.

At that checkpoint the regression run passed 61 tests on Python 3.9 and 3.11. A
16-question local lexical benchmark repeated three times produced 48 runs,
zero errors and supported source/heading recall@4 and MRR@4 of 1.0. These are
small deterministic retrieval results, not generated-answer or audio accuracy.

Actual PDF conversion/OCR remains unverified because Docling could not be
installed in the restricted session. No Pinecone documents were uploaded. The
user's earlier normal-terminal search succeeded with zero matches; the latest
agent-side real read-only query failed DNS before reaching Pinecone. See
[retrieval evidence](rag-evaluation-report.md) and
[Pinecone diagnosis](pinecone-connectivity.md).
