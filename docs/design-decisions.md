# Design decisions

Why the agent works the way it does. Each entry says what we chose, why, and how well it
is tested. Assignment mandates are in [requirements-review.md](requirements-review.md). The
entries below are our own choices and can change.

## Conversation and safety

| Decision | Why | Evidence |
|---|---|---|
| The backend owns state, verification and outcomes. The LLM only classifies the borrower's message. | A model must never unlock account details or change the outcome record. | Scripted and unit tests; real audio only through your own calls |
| Verification is an exact four-digit comparison in code. The agent speaks no loan detail before it passes. | Assignment privacy rule, including for family members. | S06 to S08, S15, S16 |
| Core replies are fixed English templates. Only knowledge answers are generated. | Predictable wording, easy to check for threats and false promises. | Regex checks in the eval runner; no tone rubric yet |
| Hardship, disputes and human requests set `escalate_to_human`. No transfer, waiver or concession is promised. | Assignment says a flag is enough. | S04, S05, S14, S19 |
| Payment claims are self-reports. A date needs a spoken confirmation. A link needs consent. | Never invent confirmed payment. | S02, S03, S17 |
| Payment link, callback and transfer are mocks with success, failure and unknown modes. Unknown sends are never retried. | Real SMS and payments are out of scope. | S18 |
| Interactive lookup by last four digits is the default. Fixed outbound fixtures stay for the assignment scenarios. | Natural laptop demo. Unknown or duplicate matches disclose nothing. | Lookup tests |
| Retrieved documents never drive reminder actions. Answers need valid inline citations, with one corrective retry. | A document cannot bypass verification. A missing citation marker made one answer fail in a real call. | RAG tests; Pinecone ingestion not verified |

## Speech, language and turns

| Decision | Why | Evidence |
|---|---|---|
| Deepgram `nova-3` with `language=multi` and 300 ms endpointing. | Hears Hindi and English in one stream. Deepgram suggests 100 ms, but that split one mixed sentence into several finals. | One real call showed the split; the 300 ms fix is not yet re-tested |
| Language is chosen per turn from the ASR label. A Hindi turn gets a Hindi reply and voice. The next turn follows its own language. A spoken request ("Hindi mein baat karo") makes that reply Hindi. | Matches how the borrower actually speaks. | Mocked tests; one real call switched the voice |
| The backend writes every reply in English. A separate LLM call translates only the approved reply. It is rejected, and the English reply is spoken, if a number changes, the text is not Devanagari, or it takes over 8 s. | Hindi cannot change state or facts. | Unit tests |
| Azure TTS pair `en-IN-NeerjaNeural` and `hi-IN-SwaraNeural`. | Similar tone. Deepgram Aura has no Hindi voice. Your Azure account also lists same-voice bilingual options. | Chosen by ear from generated clips |
| Hindi digit words and Devanagari numerals are accepted for verification. Digits split across transcripts are joined. | Deepgram leaves Hindi numbers as words. | Unit tests only |
| Final transcripts are gathered. The turn is handled after 0.7 s of quiet, with an 8 s cap. All fragments go to the LLM once. Transcripts that arrive during processing are dropped. | A real call closed on half a sentence and ignored the rest. | Mocked tests. The first version used 2.0 s and was shortened to 0.7 s to cut delay; the shorter value is not re-tested on mixed speech |
| LiveKit's local `v1-mini` turn detector, 0.5 s minimum and 4.0 s maximum endpointing, preemptive generation off. | Decides from the speech, supports Hindi, adds no package. | Construction checked, not real speech |
| "Repeat" replays the last prompt without calling the LLM. | It was answered as off-topic before. | Unit tests |
| Wait fillers are random, English or Hindi, after 1.5 s. | The same line every time sounded robotic. | Unit tests |

## Reliability

| Decision | Why | Evidence |
|---|---|---|
| Primary LLM is IFM. OpenAI `gpt-4o-mini` takes over after 2.5 s (code default 4 s). | IFM took 4 to 26 s on some turns. | Fallback ran live in several calls |
| A stale turn is never acted on. Provider errors give bounded retries, then a technical-failure outcome. | No false success. | Unit tests |
| Logs are JSON, metadata only by default, with verification digits redacted. | Debug calls without leaking borrower data. | Logging tests |

## Timers and timeouts

Current defaults. Environment settings go in `.env`; `.env.example` lists them. "Fixed" values are in
code. None of these have been measured on real speech; treat them as starting points.

| Timer | Setting | Default | What it does |
|---|---|---|---|
| Deepgram endpointing | `ASR_ENDPOINTING_MS` | 300 ms (only with `ASR_LANGUAGE=multi`) | Pause before Deepgram marks a transcript final. 100 ms split one mixed sentence |
| LiveKit minimum end of turn | `VOICE_MIN_ENDPOINTING_SECONDS` | 0.5 s (range 0.3 to 3) | Least silence before a turn can end |
| LiveKit maximum end of turn | `VOICE_MAX_ENDPOINTING_SECONDS` | 4.0 s (range 1 to 10) | Longest the SDK waits for a turn to finish |
| Turn detector | `VOICE_TURN_DETECTOR` | `model` | `v1-mini` end-of-turn model. `vad` uses the silence timer only |
| Gather quiet window | `VOICE_GATHER_QUIET_SECONDS` | 0.7 s (range 0 to 10) | Quiet time after the last transcript or speech before the joined turn is handled |
| Gather hard cap | `VOICE_GATHER_MAX_SECONDS` | 8.0 s (range 1 to 30) | Longest the gather waits, counted from the first transcript |
| Wait filler | fixed | 1.5 s | Filler line starts if the reply is not ready by then |
| Silence check-in | `VOICE_SILENCE_SECONDS` | 20 s (range 5 to 120) | "Are you still there?" after no speech. Two empty turns end the call |
| LLM request timeout | `LLM_TIMEOUT_SECONDS` | 30 s (your `.env` sets 8) | One LLM request |
| LLM fallback start | `LLM_FALLBACK_AFTER_SECONDS` | 2.5 s in `.env.example` (code default 4) | OpenAI starts if the primary has not answered |
| Hindi translation | fixed | 8 s | After this the English reply is spoken |
| Knowledge answer | fixed | 15 s | After this the agent says it could not check |
| Retrieval request | `RAG_TIMEOUT_SECONDS` | 8 s | One Pinecone search |
| Answer cache | `RAG_CACHE_TTL_SECONDS` | 86400 s | How long a cached answer is reused |
| Goodbye playout | fixed | 30 s | Wait for the closing line to finish before shutdown |

Rules that work with these timers:
- Gathered fragments are joined into one text and classified once.
- A transcript that arrives after processing starts is dropped, not sent to the LLM.
- The SDK's later turns for fragments already joined are skipped.
- Speech after the reply starts is a new turn.
- A caller who keeps talking is cut off at the hard cap.
- Delay before a reply is roughly the gather window plus LLM time. It has not been measured.

## Discussions behind these decisions

What was found or asked, and what we did. Newest last.

1. **Call `d073c89b`: "repeat" answered with "I can't help with that".** The LLM classified it as
   off-topic. We added a local repeat rule that replays the last prompt without calling the LLM.
2. **Same call: `rag.answer_failed`.** Pinecone returned 4 passages and the LLM answered, but it listed
   citations without inline `[S1]` markers, so the check rejected it. We kept the strict check and added
   one corrective retry, since an existing test requires strictness.
3. **Fillers.** "One moment…" was the same every time. We added random lines, never the same one twice in a row.
4. **Eval runner.** We compared the 20-case matrix with what was tested and added the S01 to S20 runner.
   First run found a runner bug (the verification reply may state the loan) and one real gap (Hindi).
5. **Hindi and Deepgram.** Nova-3 supports Hindi with `language=hi` and `multi`. Aura-2 has no Hindi voice, so
   speech output stays on Azure. Numerals stay as words in Hindi, so Hindi digit words are parsed.
6. **Per-turn language.** The request was `multi` ASR, with the voice changing to Hindi for a Hindi turn and
   back after it. We chose a translated reply (backend text stays English) with a number check and an English fallback.
7. **Voices.** The English and Hindi voices sounded too different. We listed your Azure voices, generated clips
   for four options, and chose the matched pair Neerja and Swara.
8. **Mixed speech got stuck (calls `6cbec5f4`, `53de6c0c`).** One sentence arrived as three transcripts,
   each handled as its own turn, and the call closed on a fragment. Causes: 100 ms endpointing, slow IFM, and
   no joining of fragments. We raised Deepgram endpointing, joined split digits, and added the turn detector.
9. **Reference notes on Deepgram and gathering.** Deepgram `is_final` does not end a turn; `speech_final`
   does. A gather buffers finals until the caller is quiet. For LiveKit we used the SDK's built-in
   `v1-mini` detector, not the older `MultilingualModel`, which is deprecated.
10. **Gather rule.** Your rule: when several transcripts come, wait, process them all together, and ignore
    ones that arrive late. We built it (2 s quiet, 8 s cap), then tuned it down to 0.7 s.
11. **Demo.** Plan: three live calls (cooperative promise, difficult borrower with Hindi, guardrail call), the
    S01 to S20 results, and at least one real failure with its fix.

## Evaluation

| Decision | Why | Evidence |
|---|---|---|
| `python -m evals.run_scenarios` runs S01 to S20, three repeats. `scripted` mode replaces the classifier with fixed decisions. `llm` mode sends the borrower lines to the real provider. | Checks state, disclosure, conduct and outcome records repeatably. | 60 of 60 scripted runs pass. `llm` mode (IFM): 48 of 60, analysed in [evaluation-results.md](evaluation-results.md) |
| Crashes and provider errors count as failures. The report states what each mode does not test. | Honest results. | Report header |

## Not done or not verified

- Real audio quality, latency percentiles, barge-in and reconnection probes.
- Hindi recognition accuracy and Azure Hindi voice quality on real calls.
- Pinecone ingestion and live retrieval.
- Adaptive simulated borrowers and an LLM tone judge.
- Calls where a family member speaks after verification end as `third_party`. This follows the
  assignment rule but may feel abrupt.
