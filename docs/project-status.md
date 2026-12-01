# Current implementation and validation status

Updated December 2, 2026. This describes the current workspace;
[phase-1.md](phase-1.md) retains historical checkpoints and
[requirements-review.md](requirements-review.md) retains the assignment requirements.

## Implemented

| Component | Current behavior |
|---|---|
| Runtime | Python application in `emi_agent/` |
| Terminal calls | Four-digit lookup across five fictional borrowers; optional fixed outbound fixture; offline rules or selected LLM |
| Trusted state | Exact local verification, implemented reminder intent branches, confirmed dates/callback preferences, escalation/stop, mock payment receipts and JSON outcomes |
| LLMs | IFM K2 Horizon default/current selection; Groq, xAI Grok and OpenAI adapters available |
| Speech | Independent Deepgram/Azure factories; current selection Deepgram Nova-3 ASR and Azure TTS |
| Local voice | LiveKit microphone/speaker console, spoken-digit verification, VAD, cancellation, silence check-ins, cleanup and saved outcomes |
| Ingestion | Markdown/text plus optional Docling PDF parsing, heading-aware bounded chunks, page/source/version metadata |
| Retrieval | Pinecone Documents API with integrated embeddings; local lexical BM25 baseline retained |
| Knowledge answers | Standalone cited Q&A; brief answers in verified terminal/voice calls, preserving trusted state and discarding stale voice results |
| Retrieval evals | 16 EMI questions, repeated runs, source/heading recall, reciprocal rank, retrieval/total timing and optional answer abstention |
| Project guidance | Root AGENTS.md and two local skills under `skills/` |
| Application logging | JSON stderr plus private rotating DEBUG files; configurable levels/content/clipping, correlated IDs and redaction |

There is **no LangChain, Qdrant or SentenceTransformer dependency**. The Docling,
heading-aware chunking and retrieval-tool pattern runs through the application's own
RetrievalStore, LLMClient and Call interfaces. Pinecone's embedding model is
independent of the answer LLM. See [architecture](flowchart.md) and
[pipeline details](rag-pipeline.md).

## Update, December 2, 2026

Added since the last update: Hindi and English by turn (Deepgram `multi`, translated replies,
Azure voice switch), transcript gathering and a local turn detector, repeat handling, random
fillers, a RAG citation retry, and the S01 to S20 scripted runner (60 of 60 scripted runs pass).
All are covered by mocked tests only. See [design decisions](design-decisions.md) for reasons and
what is not yet verified with real audio.

## Recent setup and startup fixes

IFM is the runtime default as well as the configured LLM. The voice setup script
detects versioned Homebrew Python installations and supports `--install-python`
when a supported interpreter is missing. Setup instructions chain commands so a
failed setup stops subsequent steps.

Voice commands use `--log-level warn`; the entrypoint also accepts `warning` as an
alias. Selected speech plugins are preloaded on the main thread before LiveKit
workers start, fixing the reported plugin-registration exception. Startup errors
now identify the failing stage and exception type with credentials removed.
These fixes do not establish a completed audio call; see
[voice testing](voice-testing.md) for evidence and the next checks.

[Application logging](logging.md) now traces ASR input, LLM requests/decisions,
RAG retrieval/generation, trusted actions and TTS submissions. It defaults to
warnings; detailed text requires DEBUG plus `AGENT_LOG_CONTENT=true`. SDK logging
is controlled separately. Verification input and credentials remain redacted.

The November 29 shutdown fix returns the entrypoint after startup, letting
LiveKit own the running job and invoke registered cleanup. Session close requests
job shutdown; cleanup stops matching console audio, cancels background work,
closes providers and saves one outcome. A scoped compatibility guard for the
installed LiveKit 1.9.0 legacy console stops its audio streams before worker
teardown and submits at most one worker close. Other SDK versions are not patched.
No installed package or Go-server files were edited. See
[voice dataset and shutdown troubleshooting](voice-testing.md).

Interactive voice and terminal calls now default to borrower lookup. No borrower
is selected until a supplied four-digit demo suffix matches exactly one local
record. Unknown/ambiguous matches disclose no account details; duplicates are
flagged for human assistance. The demo stores no full phone numbers. Voice uses
`VOICE_BORROWER_MODE=lookup` by default and ignores stale `VOICE_BORROWER_ID` entries;
`fixed` mode and terminal `--borrower` preserve outbound fixtures. A never-identified
call saves a null borrower ID. Lookup and verification are trusted local checks,
not LLM decisions or Pinecone retrieval.

## Observed evidence

The November 29 refusal regression is fixed: explicit payment refusal has its own
`refuse_payment` intent and `payment_refused` outcome, offers human follow-up and
keeps the session open. Repetition does not mean stop. Known unambiguous refusal
phrases are handled locally without a slow LLM call; mixed hardship/dispute/stop
requests retain their separate handling. Declining a payment link stays distinct.
Non-promise model decisions cannot carry payment dates. Closing speech is awaited
with a bounded timeout and SDK playout status is logged. Audio and widget cleanup
run off the agent event loop. DEBUG files retain full content by default, beyond
the earlier 12,000-character limit and live-display truncation.

| Check | Result | Limit |
|---|---|---|
| Latest regression checks | 175 tests passed on Python 3.11 (December 2), including widget HTTP, language, turn-gathering and refusal/playout tests | Mocks and simulated sessions; not live provider, PDF or audio validation. Earlier sandbox runs could not bind localhost for the widget tests |
| Scripted reminder branches | 14 fixed-input cases × 3, included in the suite | Not adaptive/stochastic coverage |
| S01 to S20 scripted runner | 20 cases × 3 = 60 runs, 60 passed in `scripted` mode (fixed classifier decisions) | Tests state, disclosure, conduct and outcomes only. no audio, tone rubric or adaptive borrower |
| S01 to S20 with the real classifier | `--mode llm` (IFM): 48 of 60 runs passed. No disclosure or conduct failures; 12 failed runs are outcome-label or flow problems, analysed in [evaluation-results.md](evaluation-results.md) | Fixed borrower lines, three runs per case, text only. Failures not yet fixed |
| Local RAG baseline | 16 queries × 3; zero errors; supported recall@4=1.0, MRR@4=1.0 | Tiny lexical corpus, not hosted semantic or answer accuracy |
| Local retrieval time | Median ~0.121 ms; p90 ~0.133 ms | Not network, generation or audible latency |
| Markdown preview | 8 chunks from two bundled files; no upload | Not PDF parsing or remote ingestion |
| Developer's earlier Pinecone request | Successful search with zero matches in the normal terminal | Does not establish current remote contents |
| Agent's earlier real Pinecone request | DNS failure before authentication/HTTP response | Does not establish bad keys, empty index or service outage |
| Live call `d073c89b` (December 1) | Search of namespace `lumen-docs-v1`, audience `borrower`, returned 4 passages from `emi-payments.md` (top score about 0.31). The answer step then failed a citation check, which was later fixed with one retry | Shows the namespace holds data. Corpus completeness and ingestion method not verified |
| Docling install | Package unavailable in this restricted session | Actual conversion, OCR and dependency compatibility unverified |
| Voice SDK | Earlier construction/startup/plugin checks passed; session/network checks use mocks where stated | No completed real microphone/speaker call |
| Developer's November 29 voice logs | Deepgram final transcription events, successful IFM completion (~1.285 s), TTS submissions and speaking state | Verification did not pass; no RAG execution or independent audible validation; shutdown errors preceded the fix |
| Legacy worker shutdown check | Installed LiveKit 1.9.0 worker: 10 requests, one server close, no pending tasks | Fake audio/server; real microphone Ctrl+C rerun still needed |
| Developer's subsequent refusal run | Lookup matched B002; IFM classified one refusal as decline (~1.206 s), another as stop with an irrelevant date (~13.561 s); user reported no response | Observed defects before this fix; queue logs alone did not establish audible output; live retest still required |

The latest run includes logging/privacy/filtering and simulated voice checks.
See [RAG results](rag-evaluation-report.md),
[Pinecone diagnosis](pinecone-connectivity.md) and [voice checks](voice-testing.md).

## Corpus and remote changes

The borrower corpus contains `knowledge/demo.md` and `knowledge/emi-payments.md`,
both fictional Markdown. It contains no PDF. The project brief is not part of the borrower knowledge and was not uploaded.

**This agent has not created Pinecone infrastructure, uploaded documents or
deleted remote records.** Configuration, local preview and mocked tests do not
insert data. Independent changes to the remote database are unknown from this
restricted environment.

The local `.env` was updated to RAG_CALL_ENABLED=true, preserving existing keys
and namespace. Shell variables override `.env`; do not publish credentials or
overwrite the credential file with the example. See [setting names](../.env.example).

## Remaining work

1. Install Docling in the supported environment, preview chosen PDFs, inspect
   text/headings/pages and determine OCR needs.
2. Confirm what is in the `lumen-docs-v1` namespace (it returned passages in a live call) and verify
   readiness/audience metadata from a network-enabled terminal.
3. Run repeated hosted retrieval and generated-answer evaluation; review factual
   support, unsupported questions, incorrect citations and hostile instructions.
4. Complete real audio/provider checks, audible latency, true/false interruption,
   failure and reconnection probes. New calls do not restore prior session state.
5. Fix the issues found by the LLM-mode run (see [evaluation-results.md](evaluation-results.md)), adaptive borrower simulation, the observed-failure report,
   Hindi audio checks and the required 3–5 minute demo recording. (English/Hindi handling and the
   scripted S01 to S20 runner are implemented.)

Real payments/SMS, settlement verification, scheduled callbacks and live handoffs
remain mocked or unimplemented. The 20-scenario matrix has a scripted runner but
no adaptive evaluation suite yet.
