# Local microphone and speaker test

The voice adapter is implemented; live microphone/speaker audio has **not** been
validated in the sandbox. The installed voice venv now has Python 3.11 and LiveKit
1.9.0. ASR/TTS construction, Silero loading, session construction and SDK startup
with console audio queues were exercised. Hardware capture/playback was not opened;
provider requests encounter DNS failures in this sandbox. Passing these checks
does not establish audible readiness or valid provider authentication.

Startup failures now identify their stage and exception type, with configured
credentials removed. A generic failure from an older run hides the underlying
cause; rerun the console to obtain the new `Voice failed during ...` diagnostic.
The console deprecation and cold-worker warnings alone are not startup failures.

The reported `Plugins must be registered on the main thread` error was reproduced
and fixed: the entrypoint now preloads selected ASR/TTS plugins before launching
LiveKit workers. Real SDK model/session construction then passed in a worker
thread without opening audio hardware or contacting providers. The regression
suite had 46 passing methods at that checkpoint. After knowledge integration,
61 methods passed on Python 3.9 and 3.11; neither run establishes a completed
audio call. See [current status](project-status.md).

Application logging now covers ASR segments, completed turns, LLM decisions, RAG
retrieval/answers and every TTS submission. Set `AGENT_LOG_LEVEL=debug` and
`AGENT_LOG_CONTENT=true` to inspect text while leaving the console at
`--log-level warn`; verification content stays redacted. See
[logging configuration and event meanings](logging.md). The logging extension
passes 74 test methods, including 13 logging checks, on Python 3.9 and 3.11.

> Test counts below (61, 74, 82, 98, 115) were recorded at earlier checkpoints on Python 3.9 and 3.11.
> The current suite is 175 tests on Python 3.11, and Python 3.9 is no longer supported.

## Setup on your Mac

Use Python 3.11 (the project standard). The setup script detects Homebrew Python
even when its versioned executable is not on PATH. With --install-python it runs
`brew install python@3.11` if no supported interpreter is installed, then creates
the isolated voice environment. Without this flag it prints the recovery command.
Run the following as one chain so later commands stop if setup fails:

```sh
bash scripts/setup-voice.sh --install-python &&
.venv-voice/bin/python -m emi_agent.voice download-files &&
.venv-voice/bin/python -m emi_agent.voice --check --network &&
.venv-voice/bin/python -m emi_agent.voice console --list-devices &&
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

If needed, set VOICE_PYTHON to a full interpreter path, for example
`VOICE_PYTHON=/opt/homebrew/opt/python@3.11/bin/python3.11 bash scripts/setup-voice.sh`.
Check discovery without creating anything with `bash scripts/setup-voice.sh --check-python`.
IFM K2 Horizon is the runtime default as well as the configured local provider.

The download step fetches Silero VAD model assets. Allow microphone access for
your terminal when macOS prompts. Use headphones to reduce acoustic feedback.
You can choose devices explicitly with `--input-device` and `--output-device`
using names/IDs from `--list-devices`. Ctrl-C ends the session. Run from the
workspace root so `.env` is found. Don't overwrite the existing credential file.

`--check` reports runtime, installed distributions and credential **presence**;
`--network` additionally resolves provider DNS names. Neither verifies API-key
validity, model access, microphone permissions or audible playback.

## Configuration

### Fictional borrower dataset and verification

The demo uses [emi_agent/data/borrowers.json](../emi_agent/data/borrowers.json),
not your personal phone number, contacts or Pinecone. The five fictional records
store only a four-digit suffix, not a full registered phone number.

| Borrower ID | Fictional name | Test suffix | Preferred language in fixture |
|---|---|---|---|
| B001 | Ananya Rao | `4821` | English |
| B002 | Kabir Shah | `7364` | Hindi |
| B003 | Meera Iyer | `1957` | English |
| B004 | Rohan Sen | `6209` | English |
| B005 | Farah Khan | `3586` | Hindi |

This is an operator-only demo reference, not information the agent supplies to a
borrower. Spoken conversation supports English and Hindi per turn (see "Hindi and
per-turn language" below); a fixture's preferred language is data only. For B001, say **"four eight two one"** clearly as separate digits.
Do not provide your actual phone number. Grouped numbers such as "forty-eight
twenty-one" are intentionally not guessed into a verification answer.

View operator fixtures without starting speech or making provider requests:

```sh
.venv-voice/bin/python -m emi_agent --list-borrowers
```

The default mode starts with no borrower selected. The neutral greeting asks for
four digits, and a unique exact match selects the fixture using the existing demo
verification policy. Say `4821` for Ananya, `1957` for Meera, or another suffix
above. This is not phone ownership verification. Full numbers and ambiguous
grouped number phrases are not converted into suffix matches.

Unknown input does not select any record and permits one retry before closing.
A duplicate suffix never selects the first match: it closes without account
disclosure and flags human assistance. Stop, silence and human/third-party
branches work even before identification. Knowledge retrieval remains locked
until a unique local match. Outcomes use `borrower_id: null` when no borrower was
identified; verification inputs are omitted from outcomes/log content.

An old `VOICE_BORROWER_ID` entry in `.env` is ignored in default lookup mode, so
the same command can test any of the five borrowers without editing configuration.
The backend does not let the LLM choose or switch borrower identity. One session
continues with the matched borrower; start a new session to test another.

For the optional fixed outbound-call demo, explicitly select both mode and ID:

```sh
VOICE_BORROWER_MODE=fixed VOICE_BORROWER_ID=B003 \
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

The INFO event `voice.session_configured` identifies lookup/fixed mode and the
dataset path; its borrower ID is null in lookup mode. `borrower.lookup_matched`
records the selected ID after an exact match. Neither logs verification values. Verification
transcripts remain redacted. Pinecone supplies approved policy passages only;
it does not supply borrower identity or account records.

### Providers and call settings

The local `.env` selects IFM K2 Horizon, Deepgram Nova-3 ASR and Azure TTS in
eastus. All use the existing generic provider interfaces. No OpenAI key is needed
for IFM. Reminder-only calls can run with RAG_CALL_ENABLED=false; verified
knowledge questions require the configured Pinecone service when it is enabled.

```dotenv
LLM_PROVIDER=ifm
LLM_MODEL=IFM/K2-Horizon-375B-A23B
ASR_PROVIDER=deepgram
ASR_MODEL=nova-3
TTS_PROVIDER=azure
TTS_MODEL=
TTS_VOICE=en-US-JennyNeural
AZURE_SPEECH_REGION=eastus
VOICE_BORROWER_MODE=lookup
# Used only with VOICE_BORROWER_MODE=fixed:
VOICE_BORROWER_ID=B001
VOICE_SILENCE_SECONDS=20
VOICE_OUTPUT_DIR=runs
VOICE_PAYMENT_MODE=success
RAG_CALL_ENABLED=true
```

Supply the corresponding keys locally. Existing shell variables override .env.
Payment modes are success, failure, and timeout, all mock-only. Silence seconds
must be between 5 and 120. The call clock uses Asia/Kolkata; fixture overdue days
are recalculated for the actual date.

## Flow and boundaries

Microphone → LiveKit console audio → selected ASR → trusted verification/state
controller + selected LLM → selected TTS → console speaker output.

This uses the SDK's local console mode; it does not connect to the Go media
server or require LiveKit Cloud credentials. The Python CLI is retained for a
self-contained laptop test even though newer SDKs recommend the LiveKit CLI.
See [startup modes](https://docs.livekit.io/agents/server/startup-modes/) and
[agent hooks](https://docs.livekit.io/agents/logic/nodes/).

The agent uses a custom completed-turn hook and suppresses default free-form SDK
generation. The backend alone verifies identity, chooses responses and executes
mock actions. Only an unambiguous sequence of four spoken digits is normalized;
phrases like “forty eight twenty one” require clarification instead of guessed
identity. A four-digit code mixed with family/stop intent is not used to verify.

Silero VAD and the LiveKit turn detector control endpointing and SDK interruption detection.
Final transcripts are gathered into one turn (see "Transcript gathering" below). Transcripts that
arrive while a reply is being prepared are dropped, so an explicit "stop" said in that window is not
acted on until the next turn; this is a known limitation. Session shutdown still cancels pending work,
and a cancelled turn never commits a stale mock send or speaks a stale lookup result.
Blocking LLM requests run in a thread that can finish after cancellation, but
only the event-loop controller mutates call state. The HTTP request itself can
still consume tokens until its timeout. Completed/confirmed actions remain facts
if their spoken acknowledgement is subsequently interrupted.

A neutral wait phrase is queued when turn processing takes over 1.5 seconds,
including knowledge lookup/generation.
After inactivity the agent checks in once and then closes on continued silence;
it does not time out while the user is speaking or a turn is being processed.
False interruption handling and actual sensitivity still need real audio tuning.

Session shutdown saves one outcome JSON, closes components and cancels watchdog
tasks. Error initialization also records a technical failure when a call was
created. Verification answers and raw user transcripts are not in our outcome
files. Keep SDK logging at warning and leave console recording off during normal
tests; the console may display live transcription. The app does not export its
session transcript or enable external observability. Application DEBUG logs can
show redacted transcript/document content on stderr when explicitly enabled;
these are separate from outcome files.

The saved event `user_speech_over_agent_output` is an overlap observation, not a
measured successful barge-in. `voice_turn_processing_seconds` measures controller
processing after a completed transcript, not end-of-speech-to-audible latency.
Real audio latency, STT accuracy and playback remain unmeasured.

With RAG_CALL_ENABLED=true, verified calls can now answer general EMI knowledge
questions through search_lumen_knowledge and the configured answer LLM. The
retrieval tool returns passages; DocumentQA generates one brief answer. Citations
are retained for inspection and stripped from speech. Lookup/generation is awaited
for at most 15 seconds after classification; timed-out/cancelled worker threads
may finish but cannot change state or speak stale results. Pending dates, consent
and call stage remain intact. Personal balances/dates remain backend facts.

Standalone operator Q&A is also available with `--mode documents`. It does not
execute reminder actions. See [RAG setup](rag-pipeline.md) and
[Pinecone connectivity](pinecone-connectivity.md). The current agent session has
not uploaded documents or completed a real hosted knowledge/audio call.

## Manual audio acceptance

1. **Basic call:** for fictional B001, say “four eight two one”; verify that no
   amount/date was spoken before verification, then give a payment intent.
2. **Wrong recipient:** say “wrong number” or identify as a family member; expect
   no loan disclosure and a polite close.
3. **Barge-in:** interrupt the reminder with “already paid”; expect playback to
   stop and the next response to acknowledge a report, not confirmed settlement.
4. **Stop:** interrupt with “please stop”; expect a brief closing and shutdown.
5. **Silence:** do not respond; expect one check-in followed by a polite close.
6. **Tool failure:** use timeout mode; confirm a future date and accept a link;
   expect unknown mock delivery, no retry, and the confirmed promise retained.
7. **Knowledge gating:** ask a policy question before verification; expect no
   knowledge lookup or account disclosure. Verify, ask a supported FAQ, and check
   a brief spoken answer without raw source markers or passages.
8. **Knowledge interruption:** interrupt a pending lookup with stop; expect no
   stale answer, duplicate action or lost confirmed promise.
9. **Knowledge failure:** use an unavailable namespace/provider; expect a bounded
   fallback and preserved state. Unsupported questions should yield an abstention.
10. **False interruption/reconnection:** test noise/backchannels and network loss;
    record actual behavior. New sessions do not resume saved call state.

Record observations and real timings rather than treating these expectations
as passed. No actual audio acceptance checks or recordings were produced here.

## Shutdown troubleshooting (November 29)

The developer's normal-terminal logs establish that Deepgram returned final ASR
segments and IFM completed a request in approximately 1.285 seconds. TTS accepted
the greeting/replies and the SDK entered speaking state. They do not establish
complete audible playback or RAG success: verification remained false and the
call ended with `stopped`. Because verification text was deliberately redacted,
the logs cannot reveal exactly what the first utterance contained or why it
failed normalization.

The shutdown errors had two causes visible in application/installed SDK code:

- The application waited for session close inside its entrypoint, while the SDK
  waits for the entrypoint before closing the primary session during job teardown.
  The entrypoint now returns after startup; registered shutdown callbacks retain
  ownership of resource cleanup. A closed session explicitly requests job shutdown.
- In LiveKit 1.9.0's deprecated Python console, Ctrl+C can bypass the normal audio
  stream closing statements. Its worker also accepts repeated close requests while
  the event loop exits. Active microphone callbacks can then target a closed
  loop, producing `Event loop is closed`, unawaited `AgentServer.aclose` and pending
  task errors. `emi_agent/console_support.py` provides a temporary, version-scoped
  guard: stop audio before teardown, request worker close once and safely handle
  an already stopped loop. The original SDK method is restored when the console
  invocation exits. It edits no installed SDK files and skips other SDK versions.

Cleanup also stops audio for the matching existing console before closing the
session/providers and saves one outcome. INFO logs identify the saved path with
`voice.outcome_saved`. Press Ctrl+C once and allow cleanup to finish, then check
the outcome under `runs/`.

Eight shutdown/lifecycle tests cover repeated requests, stopped-loop races,
method restoration/version scope, audio close ordering and entrypoint lifetime.
The full suite passes 82 methods on Python 3.9 and 3.11. A hardware-free check of
the installed 1.9.0 legacy worker handled ten shutdown requests with one fake
server close and no pending tasks. Actual PortAudio/Ctrl+C behavior on the Mac
still needs a normal-terminal rerun; no successful live rerun is claimed.

The console deprecation warning points to the newer LiveKit CLI, but does not
explain verification failure. The missing LiveKit inference credentials warning
comes from an eagerly constructed SDK default turn detector in this version;
our session explicitly selects local VAD. It is separate from the successful
IFM request and does not mean another LLM key is required. SDK lifecycle behavior
is documented in [LiveKit's job lifecycle guide](https://docs.livekit.io/agents/server/job/).

## Lookup extension validation

The lookup extension passes 98 test methods on Python 3.9 and 3.11, including
16 lookup checks: all five fixtures, spoken digits, unknown/duplicate matches,
no model-selected identity, full-number rejection, no identity switching,
verification/RAG gating, redaction, the default terminal entrypoint and simulated
lookup/fixed voice sessions. These checks do not establish real ASR accuracy.

## Payment refusal, missing replies and overwritten logs

In the reported B002 run, lookup succeeded. IFM first returned `decline` for
"Don't want to pay", which fell through to a generic response. On repetition,
it returned `stop` and an irrelevant current date after approximately 13.56 seconds.
The old backend accepted stop and began shutdown; later input was consequently
ignored as speech scheduling was paused. The log records TTS queue submissions,
but does not prove that the borrower heard them. RAG was not used on those turns.

Explicit refusal now has a separate `refuse_payment` intent. The two reported
phrases and narrow equivalent whole utterances use local handling, bypassing that
LLM delay and false stop. The agent acknowledges refusal and offers human
follow-up. Repeating refusal keeps the call open without payment pressure.
Accepting the follow-up offer flags human assistance; declining it closes politely
with `payment_refused`. Declining a payment link remains a different action and
does not erase an existing confirmed promise. Mixed stop/hardship/dispute requests
retain separate handling. The parser discards dates on non-promise decisions.

TTS now logs SDK handle completion, interruption or failure; a handle still pending
after 30 seconds emits a warning. Intentional closure waits for closing playout
with a 30-second limit before shutting down. Cancellation still propagates and
can interrupt playback. This is SDK playback evidence, not proof of acoustic
output. PortAudio stream closing and optional widget teardown run through
`asyncio.to_thread` to avoid the reported agent-loop blocking warning.

The terminal's Rich live display can overwrite long JSON lines. DEBUG now also
writes `runs/agent-debug-<pid>.jsonl`, or the chosen `AGENT_LOG_FILE`. The previous
implicit 12,000-character cap is removed; `AGENT_LOG_MAX_CHARS=0` keeps content
complete. Set `AGENT_LOG_CONSOLE_LEVEL=info` to keep long DEBUG payloads in the
file only. See [logging commands, rotation and privacy](logging.md).

Available checks pass 115 non-widget methods on Python 3.9 and 3.11. Four widget
HTTP tests are blocked by this sandbox's localhost bind permissions and the full
suite is not reported as passing. Closing order, handle status, refusal branches,
long JSONL records, rotation and redaction are tested with mocks/local files.
Actual microphone/TTS playback after the fix still requires a normal-terminal run.

## Local call widget

Add `--widget` (or `VOICE_WIDGET=true`) to the console command to open a small
window on 127.0.0.1 (port `VOICE_WIDGET_PORT`, default 8765; `VOICE_WIDGET_OPEN=false`
prints the URL without opening it). It shows microphone band levels, an agent
output level history, a state label (Connecting, Listening, You are speaking,
Thinking, Agent speaking, Call ended) and an End call button. End call records a
note and `call_ended_from_widget` event, stops playback and saves the outcome as
normal; an unfinished call keeps outcome `incomplete`.

Levels come from private LiveKit 1.9.0 console fields. If they are absent the
widget still shows state and the agent row stays flat. Unit tests cover state,
token-protected End and host checks. Real audio display is not yet verified on
hardware.

```sh
.venv-voice/bin/python -m emi_agent.voice console --widget --log-level warn
```

## Backchannel filter

A final transcript made only of fillers ("mm", "mhmm", "hmm", "uh huh", "um",
"ah", "oh", up to three words) is ignored: no LLM call, no state change, and a
turn being gathered or processed is unaffected. Logged as `turn.backchannel_ignored`. "Yes", "no",
"okay", "sure" and "right" are real answers and are never filtered. Add phrases
with `VOICE_BACKCHANNEL_WORDS="i see,got it"` (lowercase, whole utterance).
A non-filler transcript is gathered with the rest of the turn (see "Transcript gathering");
it no longer cancels a turn that is already being processed, and a late one is dropped.

Limit: the SDK still stops the agent's speech on voice activity (VAD), so a
spoken "mhmm" can still cut off the reply; the agent then waits for the next
input. LiveKit's `adaptive` backchannel mode needs LiveKit Cloud inference
credentials and word-aligned STT, so it is not enabled here. Tested with unit
tests only, not with real audio.

## Hindi and per-turn language

`ASR_LANGUAGE=multi` makes Deepgram Nova-3 transcribe English and Hindi, with 100 ms
endpointing as Deepgram recommends for code-switching. Each final transcript carries the
detected language. If any final transcript in a turn is Hindi, that turn's reply is
rendered in Hindi and spoken with `TTS_HINDI_VOICE` (default `hi-IN-SwaraNeural`, Azure
only). The next turn follows its own language. A spoken request such as "Hindi mein baat
karo" makes that one reply Hindi.

The backend still writes every reply in English. A separate LLM call translates only that
approved reply. The translation is rejected, and the reply is spoken in English, if a
number changes, the text is not Devanagari, or the call takes over 8 seconds. Hindi digit
words and Devanagari numerals are accepted for the four-digit verification. Set
`VOICE_HINDI=false` to return to English only.

Evidence limit: the code is covered by mocked tests (turn language, fallback, number guard,
voice switch). Deepgram Hindi recognition, Azure Hindi voice quality, the detected-language
label on short or mixed utterances and the spoken digit check are not yet tested with real audio.

### Mixed Hindi/English speech split into several turns

Observed Dec 1: with 100 ms Deepgram endpointing, one sentence became three final
transcripts, each handled as its own turn. The first fragment was classified alone, a later
one was ignored because the call had already closed. Defaults are now `ASR_ENDPOINTING_MS=300`
and `VOICE_MIN_ENDPOINTING_SECONDS=0.5`. Digits split across transcripts ("four eight" then
"two one") are joined before verification. Not yet re-tested with real speech.

End of turn now also uses the LiveKit SDK's local `v1-mini` turn detector, which lists Hindi and
English (no new package; weights ship with `livekit-local-inference`). Endpointing is 0.5 s minimum
and 4.0 s maximum, and preemptive generation is off. Set `VOICE_TURN_DETECTOR=vad` to compare with
the silence timer alone. Only construction was checked, not behavior on real speech.

### Transcript gathering

Final transcripts are collected, not handled one by one. A turn is processed once the caller has
been quiet for `VOICE_GATHER_QUIET_SECONDS` (default 0.7 s) after the last transcript or speech,
or `VOICE_GATHER_MAX_SECONDS` (8.0 s from the first transcript) has passed, whichever is first.
All transcripts are joined into one text for one classification. A transcript that arrives while
the reply is being prepared is dropped and never sent to the LLM (`turn.late_transcript_ignored`).
The SDK's own later turns for already-joined fragments are skipped
(`turn.fragment_already_handled`). Cost: the quiet window is added to every turn. Not yet tested
with real speech.
