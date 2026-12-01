# Application logging

The Python terminal, voice and retrieval-evaluation entrypoints configure
structured JSON logs on **stderr**. Each line includes UTC time, severity, logger
name and an event. No new package is required. Logs are separate from outcome
JSON files. DEBUG also writes complete records to a private rotating JSONL file,
so the live console's microphone display cannot overwrite the saved output.

## Choose the amount of detail

Application logging is controlled independently of LiveKit's `--log-level`.
Keep LiveKit at `warn` to avoid SDK debug output while inspecting the application.
Settings can be placed in `.env`; shell environment variables override it.

| Setting | Default | Behavior |
|---|---|---|
| `AGENT_LOG_LEVEL` | `warning` | Overall application threshold: `debug`, `info`, `warning`/`warn`, `error`, `critical`, `off` |
| `AGENT_LOG_CONSOLE_LEVEL` | No additional threshold | Optional stderr threshold, e.g. `info` while the file keeps DEBUG records |
| `AGENT_LOG_FILE` | At DEBUG, `runs/agent-debug-<pid>.jsonl`; otherwise disabled | Explicit file path; empty disables file logging |
| `AGENT_LOG_MAX_CHARS` | `0` | No clipping; a positive value caps each content string after redaction and adds `[truncated]` |
| `AGENT_LOG_CONTENT` | `false` | Include text only on DEBUG events; INFO and higher remain metadata-only |
| `AGENT_LOG_ASR_INTERIM` | `false` | Include partial ASR events at DEBUG; final ASR segments are observable at INFO |
| `AGENT_LOG_<COMPONENT>_LEVEL` | Inherit overall level | Override one component: `ASR`, `TTS`, `LLM`, `RAG`, `CALL`, `VOICE` |

Component overrides take precedence over the overall threshold. To silence
everything, set the overall level to `off` and remove component overrides.
Configuration is also applied inside the LiveKit job worker. Reconfiguration
replaces the application's handler rather than adding duplicate output.

Ordinary progress, decisions, tools and timings without transcript/prompt text:

```sh
AGENT_LOG_LEVEL=info \
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

Detailed ASR, TTS, LLM and RAG debugging:

```sh
AGENT_LOG_LEVEL=debug AGENT_LOG_CONTENT=true \
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

The console uses a Rich live display that can overwrite long terminal lines.
The earlier logger also capped strings at 12,000 characters. That implicit cap
has been removed. Saved JSONL records preserve complete messages by default;
configured clipping is always marked. `logging.file_configured` reports the file
path. The process ID in the automatic filename separates worker-process files.

For a stable file with shorter console output:

```sh
AGENT_LOG_LEVEL=debug AGENT_LOG_CONTENT=true AGENT_LOG_CONSOLE_LEVEL=info \
AGENT_LOG_FILE=runs/voice-debug.jsonl \
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

Read the file in another terminal, outside the live microphone display:

```sh
tail -f runs/voice-debug.jsonl
# Or pretty-print complete records after the call:
python -m json.tool --json-lines runs/voice-debug.jsonl
```

Files use mode `0600` and rotate at approximately 5 MiB, retaining three backups
(`.1` through `.3`). An individual record is never split or clipped by rotation;
a record can exceed that size. Use the automatic per-process paths for multiple
workers; explicit paths should be distinct per process. Files retain the selected
levels, content opt-in and credential/verification redaction. Startup reports a
configuration error if an explicitly selected file cannot be opened.

Only ASR/TTS text, with other components at INFO:

```sh
AGENT_LOG_LEVEL=info AGENT_LOG_ASR_LEVEL=debug AGENT_LOG_TTS_LEVEL=debug \
AGENT_LOG_CONTENT=true \
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

Add `AGENT_LOG_ASR_INTERIM=true` to inspect partial ASR segments. They can be
frequent and may differ from the completed input delivered to the controller.
`turn.input` records the completed controller input at DEBUG.

The same settings work for terminal calls, `--mode documents`, ingestion and
`python -m emi_agent.rag_eval`. For an offline example:

```sh
AGENT_LOG_LEVEL=debug AGENT_LOG_CONTENT=true \
python -m emi_agent --offline --borrower B001
```

## What is observable

| Component | INFO events | Additional DEBUG content with opt-in |
|---|---|---|
| ASR | Final segment received, final flag, language, character count | Transcript; optional partial segments |
| LLM | Provider/model, purpose, request ID, completion duration, parsed intent and flags | Messages supplied to the model and parsed answer JSON |
| RAG | Search/backend, namespace/audience, match count, provider operations, answer/abstention and timings | Query, returned source locations/scores/passages, validated answer/citations |
| Call | Call/turn IDs, verification success/failure, routing, applied decision, stage/outcome, mock-send status | Completed terminal/voice input |
| TTS | Accepted submission, reason and character count | Exact string passed to `session.say` |
| Voice | Configured providers, shutdown cancellation, voice switches, gathered turns, late and already-handled transcripts | Agent state transitions |

Startup metadata also includes `borrower_mode`, `borrower_id` and `borrower_dataset`.
In default lookup mode the startup borrower ID is null; `borrower.lookup_matched`
and `verification.completed` identify the uniquely matched record. Unknown or
duplicate suffixes emit `borrower.lookup_failed` with a reason and no entered
digits. All fixture suffixes remain redacted in lookup mode, even after matching.
The operator fixture viewer and full dataset explanation are in
[voice testing](voice-testing.md#fictional-borrower-dataset-and-verification).

Warnings/errors identify provider failures, HTTP status when available,
fallbacks and failed TTS submissions without dumping provider bodies, headers
or raw exception messages. `call_id` links a call's events; `turn_id` follows its
controller work into background threads and the corresponding reply submission.
Each live LLM request additionally gets `llm_request_id`. ASR callbacks and session
events have call IDs but may occur outside a completed turn.

Typical knowledge-turn events are `asr.transcript` → `turn.started` →
`llm.request` (`borrower_intent`) → `llm.decision` → `call.route` (`rag`) →
`rag.search_started`/`rag.search_completed` → `llm.request` (`document_answer`) →
`rag.answer_completed` → `turn.finished` → `tts.queued`.

These expose the model's inputs, returned decisions/answers and observable
backend actions. Provider-private reasoning traces are never requested for
logging or emitted. A model's proposed decision is distinct from
`call.apply_decision` and the resulting trusted state. `llm.completed` or
`rag.answer_completed` can appear after a turn was cancelled because blocking
HTTP work may finish in its thread; that does not mean the result was applied.
`turn.cancelled` records cancellation, and existing freshness checks prevent
stale answers or mock sends from being committed.

`tts.queued` means `session.say` accepted the string. SDK speech handles then emit
`tts.playout_finished`, `tts.playout_interrupted` or `tts.playout_failed`.
`tts.playout_pending` warns if a handle is still pending after 30 seconds.
These timings include queueing, synthesis and SDK playback; they do not prove
what a person heard. Intentional closing waits for the closing handle with a
30-second limit; timeout is logged separately. Voice state logs likewise do not
measure audible latency. ASR event fields
follow the [LiveKit event contract](https://docs.livekit.io/reference/agents/events/),
also checked against the installed Python SDK.

## Content and privacy

All input content during verification is replaced with
`[unverified content redacted]`, including incorrect verification answers. The
configured verification value is redacted in numeric, separated-digit and spoken
English-digit forms even after verification. Configured credential values and
Bearer tokens are redacted; request headers and raw provider bodies are excluded.
Text is JSON-escaped so embedded newlines cannot forge additional log records.
Content strings are complete unless `AGENT_LOG_MAX_CHARS` is explicitly positive.

Content debugging can still show borrower messages, spoken account details and
retrieved document text. Enable it for deliberate debugging, then return to
`AGENT_LOG_CONTENT=false`. Outcome files continue to omit raw transcripts. The
application does not turn on LiveKit recording or third-party log export.

## Validation

Logging tests exercise severity/component filtering, content opt-in, verification
and credential redaction, concurrent thread context, handler reconfiguration,
LLM response versus private reasoning, RAG success/failure, final/interim ASR
callbacks, TTS queue/playout boundaries and cancelled voice turns. File checks
cover complete 20,000-character payloads, JSON line escaping, permissions,
rotation, explicit clipping, console filtering and reconfiguration. These use local stores,
mocked HTTP and simulated sessions; they do not establish live audio quality.
