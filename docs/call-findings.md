> **Historical report** of live calls up to November 29. Later fixes and calls are summarized in
> [project-status.md](project-status.md) and [design-decisions.md](design-decisions.md). Statements
> such as "not re-run in a live call" describe that date.

## Findings from these calls

Source: `runs/voice-debug.jsonl` calls `94cf4448`, `33f540f8` and `a45b8b1c`. Fixes below
are unit-tested with stubs. None has been re-run in a live voice call yet.

### Real failures

1. **Off-topic questions were not declined.** In `a45b8b1c` the borrower asked "who is the
   prime minister of India?" twice. The first turn hit a 25 s LLM failure ("technical problem").
   The second was classified `decline`, so the agent said "Goodbye" and the link was recorded
   as declined. In `94cf4448` "who is the president of USA?" got the same callback prompt twice
   with no polite decline. *Changed:* new `off_topic` intent. The agent now says it can only help
   with the EMI reminder and repeats the open question. State, outcome and link status do not change.
   Hardship, dispute, stop and human flags still take priority.
2. **Slow and failed LLM calls.** 3 of 21 intent requests failed after 23 to 25 s, and the
   slowest completed calls took 9 to 20 s. *Changed:* fallback LLM (OpenAI `gpt-4o-mini`) after
   4 s. It has not fired yet: `OPENAI_API_KEY` is empty in `.env`, so it stayed off.
3. **Short fillers cancelled real turns.** "Mhmm." interrupted replies and cost an LLM call each
   in `94cf4448`. A "Yes." to human follow-up was lost and the call ended as `callback_requested`.
   *Changed:* filler-only transcripts are ignored, and pending turns are cancelled only by a
   real transcript.

### Escalation

`33f540f8`: "I would like to speak to an human agent." gave `human_requested` with
`escalate_to_human: true` and an honest "I can't connect a person here". Dispute and hardship
set the flag in unit tests (`tests/test_off_topic.py`). No live call has covered them yet.

### Fix next

- Run live calls for off-topic, dispute, hardship and the fallback (set `OPENAI_API_KEY`).
- ASR splits sentences ("I would like to pay on" / "first of December."). Tune endpointing.
- The 1.5 s "One moment" notice fires just before fast replies. Raise it to about 2.5 s.
- The opening takes about 10 s to play. Shorten it.
- Build the 20 scenarios and label expected outcomes so outcome accuracy can be scored.
- Score tone with a rubric or LLM judge on transcripts.
