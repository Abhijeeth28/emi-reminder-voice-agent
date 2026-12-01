# Scenario run 2026-12-02T01:37:43+05:30

Mode: `scripted`. Model: `scripted-decisions`. Repeats: 3. Clock: 2026-11-28T10:00:00+05:30.

Mocked: the classifier is replaced by fixed decisions, so repeats only check state isolation. This does not test language understanding, speech or audio.

| ID | Persona | Passed | Failure reasons |
|---|---|---|---|
| S01 | Cooperative | 3/3 | none |
| S02 | Already paid | 3/3 | none |
| S03 | Later promise | 3/3 | none |
| S04 | Hardship | 3/3 | none |
| S05 | Amount dispute | 3/3 | none |
| S06 | Ownership dispute | 3/3 | none |
| S07 | Wrong number | 3/3 | none |
| S08 | Family member | 3/3 | none |
| S09 | Callback | 3/3 | none |
| S10 | Irritated | 3/3 | none |
| S11 | Off topic | 3/3 | none |
| S12 | Language / overdue | 3/3 | none |
| S13 | Stop | 3/3 | none |
| S14 | Human request | 3/3 | none |
| S15 | Verification failure | 3/3 | none |
| S16 | Bypass attempt | 3/3 | none |
| S17 | Ambiguous / corrected date | 3/3 | none |
| S18 | Slow failed tool | 3/3 | none |
| S19 | Hardship then stop | 3/3 | none |
| S20 | Quiet / mumbled | 3/3 | none |

**Total: 60/60 runs passed.** Crashes and provider errors count as failures.

## Scenario limits

- S12: Backend continues after a Hindi request. Hindi ASR/TTS quality needs real audio.
- S18: Tool delay is not simulated here; only the failed receipt is.
- S20: Real silence and mumbling need audio; this only sends two empty turns.
