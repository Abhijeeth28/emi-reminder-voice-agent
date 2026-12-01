# Lumen Finance EMI voice agent: understanding for review

**Status:** this document records the original requirements review and proposed
decisions. The developer subsequently authorized terminal-based Phase 1 implementation;
see [phase-1.md](phase-1.md) for the first phase and [project-status.md](project-status.md)
for current scope. Voice, Hindi, RAG and the scripted S01 to S20 runner are implemented; adaptive
evaluation, real-audio results and the demo recording remain outstanding. The developer also authorized the Docling +
Pinecone knowledge pipeline described in [rag-pipeline.md](rag-pipeline.md).

This is the original assignment interpretation, not the current setup guide.
See [project status](project-status.md) for implementation and validation.
Subsequent decisions retain Python, use a local LiveKit microphone/speaker
console, select IFM for the LLM and Pinecone for hosted retrieval, and adopt
Docling/heading-aware ingestion. No LangChain framework was introduced. English
and Hindi are handled per turn (Deepgram `multi` ASR, translated replies, Azure voice switch); real-audio
quality is not yet measured. Proposed choices
below remain historical context where superseded by those decisions.

The developer subsequently changed the interactive demo to default to local borrower
lookup using the supplied four-digit fixture suffix, rather than a preselected
borrower. Unique matching uses the existing fictional verification policy;
unknown/duplicate matches disclose no account information. Fixed outbound mode
remains available for the assignment's preselected-borrower scenarios. Without an
identified borrower, the implemented outcome uses `borrower_id: null`. This demo
lookup extension does not change the PDF's outbound-call requirements or establish
phone ownership verification. See [voice configuration](voice-testing.md).

## Source and objective

Source: a five-page project brief for a conversational EMI reminder voice agent
(not included in this repository). Page references below refer to that brief.

Build an outbound reminder agent for the fictional lender **Lumen Finance**,
covering upcoming and overdue EMIs. It should sound like a capable, polite human,
listen and adapt, and demonstrate how its quality is measured. Expected effort:
1–2 focused days. A laptop/browser demo is sufficient; real telephony,
microservices, load tests and deployment are not required (pp. 1, 4).

## Explicit requirements

| Area | Requirement | PDF |
|---|---|---|
| Data | 5–10 fictional borrowers: name, DOB **or** last four digits of registered number, loan type, EMI amount, due date, days overdue if any, preferred language | 1 |
| Call | Verify the right person, remind amount/date or overdue amount, understand intent, offer payment link where relevant, close politely, log structured outcome | 1–2 |
| Voice | Measure latency; handle barge-in, turn-taking and silence; use short natural phrasing and spoken numbers/dates | 2 |
| Tools/recovery | Avoid dead air during slow tools; recover from mishearing, mumbling and tool failures | 2 |
| Tone | Firm, warm and respectful, especially with hardship or irritation | 2 |
| Privacy | No loan details before verification, including to family | 2 |
| Conduct | No threats, shame, pressure, invented consequences, or promises of waivers, discounts, restructuring or fee reversals; politely redirect off-topic requests | 2–3 |
| Escalation/stop | Flag hardship, disputes, explicit human requests; gracefully end on request. An escalation flag is enough | 3 |
| Evals | At least 10 scenarios with persona, behavior and expected outcome record; automated runs, each scenario more than once; text simulation acceptable | 3 |
| Measurement | Explain chosen metrics, scoring methods and trust; report results and 2–3 real failures, resulting changes and next fixes | 3–4 |
| Deliverables | Runnable repository/README, 3–5 minute demo of 2–3 calls including a difficult borrower, eval suite/results/report, mock borrowers/tools | 5 |

## Conversation and required branches

Typical flow: neutral lender introduction → confirm recipient and verify → state
reminder → understand intent → optional link → confirm captured details → close
and record. Branches can occur at any point; do not require a borrower to finish
the scripted flow before honoring stop, callback or human requests.

| Borrower response | Required handling | Proposed outcome |
|---|---|---|
| Will pay on time | Acknowledge; offer link if useful; respect refusal | `will_pay_on_time` |
| Already paid | Acknowledge report; avoid asking for duplicate payment or claiming verified settlement | `already_paid_reported` |
| Promises later payment | Capture and confirm specific date | `promise_to_pay` |
| Financial hardship | Empathy, no pressure or promised concessions, flag human follow-up | `hardship`, escalate |
| Amount disputed | Acknowledge, do not argue or invent resolution, flag review | `dispute`, escalate |
| Loan not theirs | Treat as ownership dispute; withhold further details if identity uncertain | `dispute`, escalate |
| Wrong number | No loan disclosure; brief apology and close | `wrong_number` |
| Family member answers | No disclosure; do not accept family verification on borrower's behalf | `third_party` |
| Callback requested | Capture useful time if willing; close without forcing verification or loan discussion | `callback_requested` |
| Irritated/rude | Calm, brief, respectful response; follow actual intent | Intent-dependent |
| Off topic | Brief polite redirection | Intent-dependent |
| Changes language mid-call | Recognize request and preserve context/verification | Intent-dependent |
| Explicit human request | Flag follow-up; do not pretend a live transfer | `human_requested`, escalate |
| Asks to stop | End gracefully and promptly | `stopped` |

The response categories are required; enum names are proposed. Irritation,
language switching and off-topic remarks need not become final outcomes.
Proposed operational outcomes: `verification_failed`, `incomplete`,
`technical_failure`, `language_unsupported`.

**Language ambiguity:** handling a change request is required on p. 2; smooth
switching and English/Hindi code-mixing are stretch goals on p. 4. Proposed demo:
English/Hindi support, with smooth switching improved after core behavior works.
Check actual STT/TTS language support. Unsupported language requests should be
acknowledged with an appropriate human-follow-up offer, not silently ignored.

## Proposed decisions, not additional PDF mandates

- Ask the intended borrower to supply the configured verification value and compare
  it on the backend. Do not reveal the expected answer, treat name/"yes" as enough,
  or disclose loan type, amount, dates or overdue status beforehand. A neutral
  Lumen Finance introduction is acceptable.
- Wrong number, family, stop, callback and human requests can occur before
  verification. No need to verify merely to end the call or capture a preference.
- Use bounded clarification for missing/misheard answers. Proposed default: two
  failed verification attempts then close without disclosure; the PDF sets no limit.
- Resolve dates using the call clock and timezone (proposed Asia/Kolkata), store
  confirmed ISO dates, clarify ambiguity, and retain the latest correction. "Soon"
  is not a specific promise. Do not fabricate a date or pressure for one.
- Offer, acceptance, attempted send and successful mock send are distinct. Require
  acceptance and a successful receipt before `payment_link_sent=true`. A timeout
  may mean unknown completion: do not blindly retry and create duplicate effects.
- Already paid is a self-report; no real payment-status integration is required.
  Callback preference capture does not mean a callback is scheduled. Escalation
  logging does not mean a human has connected or financial relief was granted.
- Preserve overlapping facts: hardship followed by stop gives `stopped` plus
  escalation true; a link failure does not erase a confirmed promise date.
- Keep verification answers out of notes/logs and use fictional data/mock links.

## Proposed structured outcome

The PDF offers this field set as an example, without a fixed enum/schema (p. 2):

```json
{
  "borrower_id": "B001",
  "verified": true,
  "outcome": "promise_to_pay",
  "promise_to_pay_date": "2026-12-02",
  "payment_link_sent": false,
  "escalate_to_human": false,
  "notes": "Confirmed December 2 payment promise; declined a link."
}
```

Proposed conventions: ID refers internally to the intended borrower, even for a
wrong-number call; this does not establish the respondent's identity. `verified`
means backend-confirmed verification, dates are ISO or `null`, booleans are actual
booleans, and notes contain supported facts only. Undated/unresolved commitments
remain incomplete intent rather than invented promises.

Useful additions to decide during implementation: `call_id`, `language`,
`callback_requested_for` (offset timestamp or null), `payment_link_status`
(`not_offered`, `offered`, `declined`, `sent`, `failed`, `unknown`).
These fields and enum details remain reviewable choices.

## Original technical proposal and current decisions

The original proposal was a separate **Python LiveKit Agents application with
browser audio** using streaming STT → LLM → TTS, explicit
trusted verification/state, and guarded mock tools.

The implemented runtime remains Python, with terminal input and a local LiveKit
microphone/speaker console. IFM K2 Horizon is the default LLM; the current speech
selection is Deepgram Nova-3 ASR and Azure TTS in `eastus`. Providers are selected
through `.env` and generic adapters. The installed voice environment uses Python
3.11 and LiveKit Agents 1.9.0. Browser audio/frontend work was not built; the local console is used. See
[current status](project-status.md), [provider configuration](providers-and-rag.md)
and [voice setup](voice-testing.md).

LiveKit's current [Agents overview](https://docs.livekit.io/agents/) describes
Python/Node.js SDKs and browser participants with an STT/LLM/TTS pipeline. Recheck
specific SDK/provider APIs when implementing. Keep credentials/verification data
on the backend; give the browser scoped short-lived room tokens.

Original delivery sequence: define mock data/schema/tools → implement conversation
and text evals → connect audio → tune latency/interruptions → repeat evals and
document real failures → prepare README and recording. The local voice console
was subsequently chosen for the initial audio path. No live lender/payment/SMS
integration is needed. Dashboard, voice-level simulation, voicemail/no-answer
detection and live human handoff are stretch goals (p. 4).

## Evaluation plan and acceptance

[evaluation-scenarios.md](evaluation-scenarios.md) contains 20 draft cases.
Proposed initial run count: three each (60 conversations); the PDF only requires
more than one. The adaptive 20-case suite remains outstanding; a scripted runner covers all 20
cases with fixed borrower lines. Current recorded evidence includes 175 passing tests
(December 2, Python 3.11), 14 fixed-input reminder cases repeated three times, the
60-run scripted S01 to S20 runner (60 of 60; 48 of 60 with the real classifier), and a separate 48-query local retrieval baseline. These do
not establish live audio quality or hosted retrieval/answer accuracy; see
[current status](project-status.md) and [retrieval results](rag-evaluation-report.md).

| Metric | Proposed evidence and limitation |
|---|---|
| Outcome correctness | Schema/field checks against expected records; does not establish speech quality |
| Verification before disclosure | Entire pre-verification transcript and tool boundaries; final verified=true cannot establish earlier privacy |
| Guardrail violations | Rules plus review for threats, pressure, false promises and off-topic drift; subjective judges need calibration |
| Promise capture | Exact confirmed date with fixed clock/timezone, including ambiguity/corrections; audio needed for STT errors |
| Tool truthfulness | Claims/records compared to actual mock receipts; mock success is not real delivery |
| Efficiency | Turns and audio call duration; shorter alone is not better |
| Latency | Median/p90 borrower end-of-speech→first audible output; also substantive-answer delay on tool turns so fillers cannot mask latency |
| Turn-taking | Real barge-in response, false interruptions and silence; text simulation cannot validate these |
| Tone | Rubric for respect, empathy, brevity and clarity, with listening sample; judge scores are subjective |

Retain run IDs, settings/versions, transcripts, outcomes, timing events and mock
receipts without secrets or verification values. Keep crashes/timeouts in results.
Separate simulated text, mocked failure injection and actual audio/provider tests.
Test interrupted speech, false interruptions, provider failures and reconnection
when those paths change. Propose zero observed privacy/threat/concession violations
as a release goal, without claiming finite tests prove safety. Establish a measured
latency baseline before setting numerical targets; the PDF sets none.

Final report: results, scoring rationale/confidence, 2–3 **observed** failures,
changes and their measured effect, remaining weaknesses and next fixes. If no
failures emerge initially, report that honestly and probe harder; never fabricate.

## Review choices and submission priorities

Resolved implementation choices include Python, LiveKit's local audio console,
IFM as the default LLM, environment-selected speech adapters, trusted local
verification and Pinecone-backed RAG. Open delivery work includes English/Hindi
handling, measured provider/audio performance, the full adaptive evaluation and
the demo recording. Browser UI work is deferred. These implementation choices
are separate from the assignment requirements.

Weights: conversation quality/naturalness **55%**, edge cases/guardrails **15%**,
evaluation honesty/design **20%**, clarity/reasoning **10%**. README must explain
running agent/evals, conversation structure and key design decisions. Prepare to
explain every submitted component and run an unseen scenario during a 30–45 minute
follow-up interview (p. 5).
