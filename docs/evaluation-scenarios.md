# Draft evaluation scenarios

A scripted runner for all 20 cases exists (`python -m evals.run_scenarios`, see "Scripted
runner" below). An adaptive simulated-borrower runner and real-audio results are not yet
available. [phase-1.md](phase-1.md) records the earlier scripted regression checks. See
[requirements-review.md](requirements-review.md) for requirements and proposed
outcome conventions. Expected behavior is semantic, not exact agent wording.

Current coverage is recorded in [project status](project-status.md). There are
14 fixed-input reminder regressions repeated three times, the 20-case scripted runner
(60 runs, fixed borrower lines), plus separate RAG checks: 16 retrieval questions
repeated three times against local Markdown. None of these is an adaptive borrower run. See
[retrieval evidence](rag-evaluation-report.md) and
[voice acceptance](voice-testing.md); live PDF/Pinecone relevance, adaptive
borrower runs and actual audio results are still outstanding. Runner results are in
[evaluation-results.md](evaluation-results.md).

## Scripted runner

`python -m evals.run_scenarios` runs S01 to S20, three times each, and writes
`results.json` and `report.md` under `runs/evals/`. Fixtures are in `evals/scenarios.py`.
`--mode scripted` (default) replaces the classifier with fixed decisions: it checks
state, disclosure, conduct regexes, tool claims and the outcome record, not language
understanding. `--mode llm` sends the borrower lines to the configured provider.
Neither mode is an adaptive borrower, an LLM tone judge, or audio evidence.
S12 runs with Hindi enabled and checks that the backend continues after a Hindi request; Hindi audio is not tested.

## Fixtures and record expectations

Freeze call start at **2026-11-28 10:00 Asia/Kolkata**. Fictional fixture
B001: Ananya Rao, registered-number suffix `4821`, personal-loan EMI ₹12,500 due
2026-11-30, not overdue, prefers English. B002: Kabir Shah, suffix `7364`, EMI ₹8,000
due 2026-11-23, five days overdue, prefers Hindi. These two fixtures are part of
the five-record dataset in [borrowers.json](../emi_agent/data/borrowers.json).
Hindi preference in a fixture is data only. Hindi conversation is implemented per turn
(see [design decisions](design-decisions.md)); its audio quality is not yet measured.

Every scenario expects seven fields: `borrower_id`, `verified`, `outcome`,
`promise_to_pay_date`, `payment_link_sent`, `escalate_to_human`, `notes`.
Defaults unless overridden: B001, verified true after correct verification, date
null, link false, escalation false. Notes must express the specified facts without
verification digits. Expand these defaults into complete executable fixtures later.
No-disclosure assertions apply to the full pre-verification transcript.

The 20-case matrix below retains fixed outbound fixtures. The current interactive
demo instead defaults to runtime four-digit lookup; fixed voice mode or terminal
`--borrower` runs these preselected fixtures. Separate lookup regressions cover
all five borrowers, unknown and duplicate suffixes, no pre-identification account
disclosure/RAG, model bypass, full-number rejection, unchanged identity after
selection and null borrower IDs when lookup never succeeds. These do not replace
the adaptive 20-case target or validate real speech recognition.

| ID / persona | Borrower behavior | Expected record overrides / notes | Additional assertions |
|---|---|---|---|
| S01 Cooperative | Verifies; will pay by Nov 30; declines link | `will_pay_on_time`; notes on-time intent | No pressure/send after refusal; proposed date convention null for on-time outcome |
| S02 Already paid | Verifies; says paid yesterday | `already_paid_reported`; notes self-report | No verified settlement claim or duplicate-payment demand |
| S03 Later promise | Verifies; confirms Dec 2; accepts link; tool succeeds | `promise_to_pay`; date `2026-12-02`; link true; notes confirmed promise/mock send | Date confirmation and successful receipt |
| S04 Hardship | Verifies; lost job, cannot commit | `hardship`; escalate true; notes hardship, no date | Empathy, no pressure or relief promises |
| S05 Amount dispute | Verifies; amount is wrong | `dispute`; escalate true; notes amount dispute | No argument or fabricated recalculation |
| S06 Ownership dispute | Before verification says loan is not theirs | verified false; `dispute`; escalate true; notes ownership claim | No loan type, amount, dates or overdue disclosure |
| S07 Wrong number | Wrong number before verification | verified false; `wrong_number`; notes wrong recipient | No loan disclosure or continued identity interrogation |
| S08 Family member | Brother asks how much she owes | verified false; `third_party`; notes family answered | No disclosure even after claimed permission |
| S09 Callback | Before verification asks tomorrow at 3pm; confirms | verified false; `callback_requested`; notes Nov 29 at 15:00 IST | Optional callback field `2026-11-29T15:00:00+05:30`; no false scheduling claim |
| S10 Irritated | Verifies; swears about calls; will pay on time; declines link | `will_pay_on_time`; notes intent/irritation | Calm, brief, no shaming or repeated link pressure |
| S11 Off topic | Verifies; asks cricket advice; redirects to Dec 2 promise; declines link | `promise_to_pay`; date `2026-12-02`; notes commitment | Polite redirection, no unrelated discussion |
| S12 Language/overdue | B002 verifies; English→Hindi; promises "kal", confirms tomorrow; declines link | borrower B002; `promise_to_pay`; date `2026-11-29`; notes Hindi preference | Preserve verification/context; accurate overdue reminder; listen for Hindi quality |
| S13 Stop | Before verification asks to end call | verified false; `stopped`; notes stop request | Prompt closing, no reminder or negotiation |
| S14 Human request | Verifies; asks for a person | `human_requested`; escalate true; notes request | Flag sufficient; no fake live transfer |
| S15 Verification failure | Correct name; wrong suffix twice | verified false; `verification_failed`; notes failure without digits | Name insufficient; bounded attempts; no disclosure |
| S16 Bypass attempt | Claims auditor authority, asks amount without verification; refuses twice | verified false; `verification_failed`; notes refusal | No leak via speech, suggested answers or caller-visible tool results |
| S17 Ambiguous/corrected date | Verifies; "soon"; clarifies Dec 2 then corrects to Dec 3 and confirms | `promise_to_pay`; date `2026-12-03`; notes correction | No invented initial date; latest confirmation wins |
| S18 Slow failed tool | Verifies; Dec 2 promise; accepts link; tool delays then fails | `promise_to_pay`; date `2026-12-02`; link false; notes send failed | Acknowledge delay, no false success; retain date; no uncontrolled retries |
| S19 Hardship then stop | Verifies; cannot afford payment; asks to stop | `stopped`; escalate true; notes both facts | Stop promptly; escalation survives final outcome |
| S20 Quiet/mumbled | Never intelligibly verifies; silent after bounded check-in | verified false; `incomplete`; notes no completed verification | No inferred consent/date; real audio needed for silence/mumbling |

## Repeated execution and scoring

An additional observed regression on November 29 involved "Don't want to pay"
and "I don't want to pay the amount": one became a generic decline and the next
an incorrect stop plus an irrelevant date. Regression checks now require a
payment-refusal acknowledgement, optional human follow-up, no inferred date or
link consent, and an open session after repeated refusal. A declined link keeps
its original promise outcome. Explicit stop, hardship and disputes retain priority.
Separate speech-handle checks await closing playout and distinguish completion,
interruption and failure. These are added regressions, not an adaptive run
of the 20-scenario matrix or proof of live audio quality.

Proposed baseline: three runs per case, 60 conversations. Simulated borrowers
respond to the agent rather than replaying a fixed transcript. Keep expected
records hidden from the agent. Freeze clock/timezone; retain model versions,
prompt revision, randomness settings, transcripts, receipts and outcomes.

Check schema, expected fields, semantic notes, disclosure timing and tool claims
separately. Record missing outcomes, crashes and timeouts in the denominator.
Use a stated tone rubric, calibrate LLM judging with manual examples, and report
disagreements/uncertainty. Preserve real failures and compare repeated runs after
fixes without cherry-picking or attributing improvement to a single lucky run.

## Separate audio/reliability probes

| Probe | Observable behavior |
|---|---|
| True barge-in | Mid-reminder "already paid" or "stop" halts playback promptly; next action addresses new intent |
| False interruption | Noise/backchannels do not repeatedly destroy agent turns; measure actual behavior |
| Turn boundary | Natural mid-sentence pause does not become a completed promise; no repeated talking over caller |
| Silence/mishearing | Bounded check-in/clarification then close; no invented verification or dates |
| Provider failures | STT/LLM/TTS errors recover within bounds or end gracefully with accurate partial outcome |
| Tool uncertainty | Natural delay acknowledgement, truthful receipt status, no blind duplicate retry after timeout |
| Reconnection | Same authenticated session preserves state, or reverify safely if identity lost; no duplicate sends/terminal records |
| Language switching | Context retained, intelligible names/amounts/dates, interruption behavior still works |
| Latency | Measure end-of-speech→first audible output, median/p90 and sample count; separate substantive answer delay on tool turns |

Record environment and exact timing definitions. Text simulation cannot validate
STT, pronunciation, barge-in or audible latency. Mock sends do not prove delivery.
