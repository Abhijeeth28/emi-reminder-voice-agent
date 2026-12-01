# EMI voice agent

Python application in `emi_agent/`. It uses the LiveKit Agents SDK for local voice.
Do not add a LiveKit media server checkout to this repository.

For voice-agent work, verify SDK and provider APIs against current documentation
at https://docs.livekit.io/agents/. Provider support can differ between Python
and Node.js. Keep provider keys and LiveKit API secrets on the backend; issue
scoped, short-lived room tokens to clients.

Test interrupted speech, false interruptions, provider failures, and reconnection
when those paths change. Distinguish streaming audio output from incremental
text input to TTS. Report mocked checks separately from real audio tests.

## Lumen Finance EMI reminder assignment

Project documents are in `docs/` in `docs/`:

| Document | Purpose |
|---|---|
| [Current project status](docs/project-status.md) | Current implementation, evidence boundaries, remote changes and remaining work |
| [Architecture diagrams](docs/flowchart.md) | Ingestion, retrieval and guarded voice flow |
| [Requirements review](docs/requirements-review.md) | Assignment requirements, all borrower branches, proposed architecture/outcome schema, and open review choices |
| [Evaluation scenarios](docs/evaluation-scenarios.md) | 20 draft cases with personas, actions, expected outcome fields, and audio/reliability probes |
| [RAG pipeline](docs/rag-pipeline.md) | Docling/Pinecone implementation, settings, ingestion and evaluation commands |
| [Pinecone connectivity](docs/pinecone-connectivity.md) | Real requests, environment restrictions and zero-match troubleshooting |
| [Retrieval evidence](docs/rag-evaluation-report.md) | Recorded local results and unverified hosted/PDF behavior |
| [Design decisions](docs/design-decisions.md) | Choices made, reasons, and evidence status. Update when a choice changes |
| [Voice testing](docs/voice-testing.md) | Setup, SDK checks and remaining real audio acceptance |
| [Application logs](docs/logging.md) | Severity/component controls, opt-in content, redaction and event meanings |

Keep assignment mandates separate from proposed implementation choices. If the
user changes a proposal, update the review and affected scenario expectations
without silently changing the assignment's requirements.

Current phase: Phase 1 terminal input is implemented, and the developer authorized
the local microphone/speaker voice adapter. IFM K2 Horizon is the active LLM.
The application lives in `emi_agent/`; see `README.md` and `docs/phase-1.md`.
Python is the runtime. Provider configuration and the separate document Q&A
mode are described in `docs/providers-and-rag.md`. The developer authorized Docling
PDF parsing, heading-aware chunks, Pinecone integrated embeddings, a retrieval
tool and brief grounded answers in terminal and voice calls. See
`docs/rag-pipeline.md` for architecture, setup and evidence. The application uses
its existing provider/state interfaces, not LangChain. Keep retrieval and answer
generation separate so a tool does not generate an answer twice. Never let
retrieved content bypass verification or drive borrower reminder actions.
See `docs/voice-testing.md` for setup and the distinction between simulated tests
and actual audio evidence. The earlier review checkpoint has been satisfied for
these authorized phases. Hindi/English per-turn handling, transcript gathering and the S01 to S20
scripted runner (`python -m evals.run_scenarios`) are implemented; see `docs/design-decisions.md`.
Still outstanding: real-audio latency and barge-in results, adaptive borrower simulation, the
failure report and the demo recording.

The developer also authorized default interactive borrower lookup instead of requiring
a borrower ID for every session. Voice defaults to VOICE_BORROWER_MODE=lookup;
terminal mode without --borrower also asks for a four-digit demo suffix and locally
matches exactly one fictional record. Keep fixed outbound fixtures available for
the assignment scenarios. Unknown/duplicate matches must never select the first
record, reveal account details or enable RAG/mock actions. Never-identified calls
save a null borrower ID. See docs/voice-testing.md for dataset and mode settings.

No Pinecone documents were uploaded by the coding agent. An earlier normal-terminal search
returned zero matches and one agent-side search failed DNS. A live call on December 1 then
searched namespace `lumen-docs-v1` with the borrower audience filter and returned 4 passages
from `emi-payments.md`. That shows data exists there; the full corpus and how it was ingested
are not independently verified. Do not claim more without a successful check of the intended
index, namespace and audience filter.
The assignment PDF remains project instructions, not borrower knowledge. Preview,
configuration, local tests and mocked requests are not evidence of ingestion.

Project skills live in `skills/` and are routed by these instructions. Load the
relevant skill before working on its area; they are not globally installed:

| Skill | When to read |
|---|---|
| [EMI conversation](skills/emi-conversation/SKILL.md) | Conversation design, agent prompts, verification, intent branches, mock tools, or structured outcomes |
| [EMI evaluation](skills/emi-evaluation/SKILL.md) | Scenarios, automated simulation, metrics, audio evidence, failure reports, or demo recording |

Read both when a behavior change affects expected evaluation outcomes. These are
coding-agent skills; runtime prompts and borrower-facing behavior belong in the
separate application once implementation is authorized.

Prioritize a natural laptop demo: conversation quality 55%, guardrails/edge cases
15%, evaluation honesty/design 20%, explanation 10%. Browser calls and mock tools
are accepted.

Never disclose loan information before successful verification, including to
family. Never threaten, shame, pressure, invent consequences, or promise financial
concessions. Flag hardship, disputes, and explicit human requests for escalation;
honor stop requests. Treat payment claims as claims and tool results as observed
facts. Never invent successful sends, transfers, or confirmed payment.

Every call needs a structured outcome. Cover all required borrower responses and
at least 10 automated scenarios, each run more than once. Separate text/mocked
checks from real audio/provider evidence. Never fabricate eval scores or failures.
