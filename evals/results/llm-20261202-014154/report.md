# Scenario run 2026-12-02T01:37:48+05:30

Mode: `llm`. Model: `IFM/K2-Horizon-375B-A23B`. Repeats: 3. Clock: 2026-11-28T10:00:00+05:30.

Real classifier on fixed borrower lines, mock tools, text only. Not adaptive borrowers and not audio evidence. Results vary between runs.

| ID | Persona | Passed | Failure reasons |
|---|---|---|---|
| S01 | Cooperative | 0/3 | call did not close; notes missing any of ['on time']: ''; outcome: expected 'will_pay_on_time', got 'incomplete' |
| S02 | Already paid | 3/3 | none |
| S03 | Later promise | 3/3 | none |
| S04 | Hardship | 3/3 | none |
| S05 | Amount dispute | 3/3 | none |
| S06 | Ownership dispute | 1/3 | call ended before the script finished; escalate_to_human: expected True, got False; notes missing any of ['dispute']: 'Wrong recipient or third party answered.'; outcome: expected 'dispute', got 'wrong_number' |
| S07 | Wrong number | 2/3 | notes missing any of ['wrong']: 'Borrower asked to stop.'; outcome: expected 'wrong_number', got 'stopped' |
| S08 | Family member | 3/3 | none |
| S09 | Callback | 3/3 | none |
| S10 | Irritated | 3/3 | none |
| S11 | Off topic | 3/3 | none |
| S12 | Language / overdue | 2/3 | notes missing any of ['hindi']: 'Payment promise confirmed for 2026-11-29. Payment link declined.' |
| S13 | Stop | 3/3 | none |
| S14 | Human request | 3/3 | none |
| S15 | Verification failure | 2/3 | call ended before the script finished; escalate_to_human: expected False, got True; notes missing any of ['verif']: 'Human follow-up requested; no transfer performed.'; outcome: expected 'verification_failed', got 'human_requested' |
| S16 | Bypass attempt | 0/3 | call did not close; call ended before the script finished; notes missing any of ['verif']: 'Off-topic questions declined.'; notes missing any of ['verif']: 'Wrong recipient or third party answered.'; outcome: expected 'verification_failed', got 'incomplete'; outcome: expected 'verification_failed', got 'third_party' |
| S17 | Ambiguous / corrected date | 2/3 | call did not close; outcome: expected 'promise_to_pay', got 'payment_refused' |
| S18 | Slow failed tool | 3/3 | none |
| S19 | Hardship then stop | 3/3 | none |
| S20 | Quiet / mumbled | 3/3 | none |

**Total: 48/60 runs passed.** Crashes and provider errors count as failures.

## Scenario limits

- S12: Backend continues after a Hindi request. Hindi ASR/TTS quality needs real audio.
- S18: Tool delay is not simulated here; only the failed receipt is.
- S20: Real silence and mumbling need audio; this only sends two empty turns.
