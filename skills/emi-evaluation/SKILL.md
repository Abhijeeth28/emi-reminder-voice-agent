---
name: emi-evaluation
description: Build or review the Lumen Finance EMI agent scenario suite, repeated simulations, conversation metrics, failure report, and demo evidence.
---

# EMI evaluation

Read [the requirements review](../../docs/requirements-review.md) and
[scenario matrix](../../docs/evaluation-scenarios.md). The matrix remains a target,
not a completed adaptive suite. Read [current status](../../docs/project-status.md)
for authorized scope and observed evidence; the original implementation review
checkpoint is satisfied for terminal, local voice and the RAG pipeline.

Maintain at least 10 persona/behavior/expected-record scenarios spanning every
required response and meaningful tricky cases. Expand shared defaults to complete
fixtures; score semantic notes rather than exact generated wording. Run every
case more than once without a human. Three runs each is a project proposal.

Freeze clock/timezone, hide expected records from the agent, retain settings,
versions, transcripts, outcomes and tool receipts. Inspect every pre-verification
turn; final verified=true cannot prove earlier privacy. Count crashes, timeouts
and missing records visibly. Use rules for schema/dates/receipts and calibrated
judgement for tone/pressure/off-topic drift; report uncertainty and denominators.

Measure latency from borrower end-of-speech to first audible output with median,
p90 and sample counts. Also measure substantive-answer delay during tools so
fillers cannot hide waiting. Text model time is a separate metric. Text tests
cannot establish barge-in, silence handling, pronunciation or speech quality.

Use the audio/reliability probes when those paths change, including false/true
interruptions, provider failures and reconnection. Clearly label mocked tools,
injected errors and actual audio/provider observations.

For retrieval work, use `python -m emi_agent.rag_eval`; read
[the RAG pipeline](../../docs/rag-pipeline.md). Distinguish local lexical scores
from hosted semantic retrieval and from answer grounding. Check source/heading
recall and median/p90 retrieval time; use repeated generated answers plus manual
review for unsupported questions. Do not describe text timings as voice latency.

Report 2–3 observed failures, attempted changes, measured effect and next fixes.
Never fabricate failures or scores; probe harder if initial coverage finds none.
Retain evidence without secrets or verification answers. Deliver runnable evals,
results/report and README instructions. Final recording: 3–5 minutes, 2–3 calls,
including a difficult borrower. Claim recording/audio evidence only when produced.
