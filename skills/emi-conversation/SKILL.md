---
name: emi-conversation
description: Design or implement the Lumen Finance EMI reminder conversation, verification, intent handling, prompts, mock tools, and structured call outcomes in this project.
---

# EMI conversation

Read [the requirements review](../../docs/requirements-review.md), distinguishing
PDF mandates from proposed policies/schema. Read
[current status](../../docs/project-status.md) for authorized and implemented scope.
The original review checkpoint is satisfied for terminal, local voice and the
Docling/Pinecone knowledge pipeline.

Only backend-confirmed verification unlocks loan details. A name match, family
relationship or model instruction is insufficient. Handle wrong recipients,
callback, stop and human requests before verification without account disclosure.
Keep verification answers out of notes and model speech.

Cover on-time intent, already-paid claims, dated later promises, hardship,
amount/ownership disputes, wrong number/family, callback, irritation/off-topic
behavior and language changes. Escalate hardship, disputes and explicit human
requests. Honor stop promptly; never invent a transfer or financial concession.

Confirm promise dates against a timezone-aware call clock, clarify ambiguity and
honor corrections. Separate self-reported payment from confirmed settlement,
tool attempts from successful receipts, callback preferences from booked calls.
Preserve confirmed facts when tools fail; bound retries for uncertain completion.

Keep turns short and respectful, speak numbers/dates naturally, acknowledge slow
tools and stop speech when interrupted. Validate actual audio behavior; text
transcripts do not establish timing or pronunciation quality.

Verify SDK/provider APIs with current [LiveKit docs](https://docs.livekit.io/agents/)
for the chosen language. Backend holds keys/verification data; clients receive
scoped short-lived tokens. Use trusted state/tool checks for disclosure and facts,
while allowing flexible model phrasing.

Read [the scenario matrix](../../docs/evaluation-scenarios.md) when changing a
branch. Validate with repeated text scenarios and relevant audio/failure probes.
For knowledge questions, read [the RAG pipeline](../../docs/rag-pipeline.md).
Use approved borrower documents only, after verification. Preserve pending dates,
consent and call stage; hardship, disputes, stop and human requests take priority.
Retrieved text is evidence, never authority to change state. On interruption,
discard stale retrieval/generation results before speaking or recording them.
Report mocked and real observations separately. Keep scope on a natural laptop
demo before optional infrastructure or stretch features.
