# EMI Reminder Voice Agent

A Python voice agent that makes a polite, guarded EMI (loan instalment) reminder call
to a fictional borrower. It runs as a terminal chat or as a local microphone and
speaker call. It uses fictional data and mock tools only.

The LLM reads the borrower's words and returns an intent. The backend controls
identity checks, reminders, date confirmation, mock payment links and a structured
outcome saved for every call.

## What is implemented

| Area | Status |
|---|---|
| Terminal calls | Done. Offline rule mode and live LLM mode. |
| Local voice calls | Built on the LiveKit Agents SDK: speech to text, backend turn, text to speech, interruption handling. Tested in 10 developer-run live voice calls (2026-11-28 and 29) and in simulated sessions. |
| Identity check | Done. Borrower says four digits. Backend matches exactly one fictional record. |
| Borrower branches | Done. Will pay, promise date, already paid, hardship, dispute, wrong person, callback, stop, human request, other language. |
| Safety rules | Done. No account details before verification. No threats, no invented fees, no promised concessions. Hardship, disputes and human requests flag for escalation. |
| Mock tools | Done. Payment link send with success, failure and unknown results. Nothing is really sent. |
| Structured outcome | Done. One JSON file per call in `runs/`. Raw speech and answers are not saved. |
| Knowledge answers | Done in code. PDF parsing (Docling), heading-aware chunks, Pinecone search, short cited answers after verification. |
| LLM providers | IFM K2 Horizon (default), Groq, xAI Grok, OpenAI. |
| Speech providers | Deepgram Nova-3 (speech to text), Azure (text to speech). |
| Logging | Done. JSON logs with redaction. Content logs are opt-in. |
| Tests | Done. Offline unit tests for 14 branch scenarios, 3 runs each, plus provider and retrieval tests. |

## Live call evidence

10 live voice calls ran with real speech providers and the mock tools. 3 have full
event logs. Outcomes include promise to pay, human requested, stopped, verification
failed and technical failure. Details are in [call metrics](docs/call-metrics-report.md)
and [call findings](docs/call-findings.md).

- Backend turn time in those 10 calls: median 1.19 s, p90 11.36 s. Speech recognition and playback time are not included.
- 3 of 21 LLM requests in those calls failed after 23 to 25 s. The fallback LLM was added after that and has fired in later live calls (for example call `d073c89b`, December 1).
- Found in live calls and fixed with unit tests: off-topic questions, filler words ("mhmm") cutting off replies, slow replies, "repeat" answered as off-topic, a RAG citation failure, and mixed Hindi and English split into several turns. See [design decisions](docs/design-decisions.md). The latest fixes have not been re-run on a full live call.

## What is not done

- No end-to-end audio latency and barge-in measurement.
- Pinecone: a live call on December 1 searched namespace `lumen-docs-v1` with the borrower audience filter and got 4 passages, but the coding agent did not upload the corpus and the full index contents are not verified.
- Not yet run live after the latest fixes: dispute, and Hindi turns with the 0.7 s gather window.
- No adaptive simulated borrowers and no tone scoring. The S01 to S20 runner uses fixed borrower lines (see Validation).
- Hindi is implemented per turn, but Hindi recognition and voice quality are checked only in a few live calls, not measured.
- No live call transfer, real SMS or real payment.
- Callbacks are recorded as preferences. They are not scheduled.

Test results in the docs separate mocked checks from real provider checks.

## Run

The project standardizes on **Python 3.11** for terminal, voice, PDF parsing and tests (`.python-version`).
Create the environment once, then activate it. Commands below use `python` from that environment.
Run all commands from the repository root.

```sh
bash scripts/setup-voice.sh --install-python   # creates .venv-voice with Python 3.11
source .venv-voice/bin/activate
python --version                               # must print Python 3.11.x
```

```sh
test -e .env || cp .env.example .env
# Edit .env: set LLM_PROVIDER, LLM_MODEL and the matching API key.
python -m emi_agent
```

Live mode makes paid requests to the selected LLM. Keep `.env` private. Set
`RAG_CALL_ENABLED=false` for reminder-only runs. Terminal mode needs no speech or
LiveKit credentials.

Try a local demo with **no credentials or network**:

```sh
python -m emi_agent --offline --now 2026-11-28T10:00:00+05:30
```

Example typed inputs: `4821`, `I will pay on time`, `no thanks`.
The default greeting asks for four digits and looks up the borrower locally.
Use `1957` for Meera or any other unique suffix from the fictional dataset;
there is no preselected B001. Unknown input allows one retry; duplicate suffixes
leave the account locked and flag human assistance. The existing short-code
policy is for this fictional demo, not proof of phone ownership.
`--borrower B001` retains the optional fixed outbound-call fixture.
For a later promise: `4821`, `2026-12-02`, `yes`, `send the link`.
For hardship: `4821`, `I lost my job`, `no`.
Offline mode recognizes a small English vocabulary and ISO payment dates;
it does not approximate the selected LLM's language understanding. Live mode resolves
natural-language dates using the call clock and requests confirmation.

```sh
python -m emi_agent --list-borrowers
python -m emi_agent --offline --payment-mode timeout
python -m unittest discover -s tests -v
```

`--list-borrowers` is an **operator-only fictional fixture viewer**, including
verification digits for role-playing. The borrower-facing agent never offers the
expected answer. Enter exactly four digits at verification. `/stop` and `/quit`
end the interaction; Ctrl-C or EOF also saves the partial outcome.

Every started conversation saves one JSON record under ignored `runs/`, including
outcome, mock receipts, and text processing timings. Raw borrower messages,
verification answers, and keys are not persisted in outcome files. Optional
[debug logs](docs/logging.md) can show redacted conversation/document content on
stderr and private rotating DEBUG files when explicitly enabled. This prototype does not resume
an earlier conversation. Avoid entering real borrower data.

## Design and scope

- Five fictional borrowers; overdue days are derived from the call clock in
  Asia/Kolkata. Use `--now` with an explicit timezone to reproduce a scenario.
- Verification is an exact backend comparison, never a model decision. Loan
  data stays outside model context; wrong recipients do not receive account details.
- The configured LLM receives the latest redacted message and compact trusted call state via
  its configured API with a structured intent schema.
  Account/verification data is not supplied in the system prompt.
- Core reminder responses use short English templates. Knowledge answers are
  generated from retrieved passages with citation/length checks. Complete
  decisions are validated before state changes; generated answer tokens are not
  incrementally streamed into TTS. Audio playback and incremental text input are
  separate concerns; voice quality and latency still require actual audio tests.
- Hardship/disputes/human requests flag follow-up; no live transfer or concessions.
  Stop requests end promptly. Callback times are confirmed preferences, not bookings.
- Payment claims stay self-reports. Dates require explicit confirmation. Link
  consent follows an offer; mock sends have success, failure, and unknown modes.
  No actual SMS, payment, or lender service is called, and unknown sends are not retried.
- English and Hindi by turn. Deepgram `multi` hears both. A Hindi turn gets a translated reply and
  a Hindi voice; the next turn follows its own language. With `VOICE_HINDI=false` or a non-Azure
  TTS, other language requests record an escalation and close politely.
  Real Hindi audio quality is not yet verified.
- Final transcripts are gathered (0.7 s quiet, 8 s cap; see the timer table in docs/design-decisions.md) before one classification, so a mixed
  sentence is not split into several turns. Late transcripts are dropped.

All design choices, with reasons and evidence status, are in
[docs/design-decisions.md](docs/design-decisions.md).

Code: `config.py` loads settings, `llm.py` calls the selected LLM, `provider.py`
interprets intent, `engine.py` owns trusted state and mock tools, and `__main__.py`
owns terminal input/output. `voice.py` and `voice_controller.py` connect the
same backend to the local LiveKit Agents console.

## Provider selection and document Q&A

See [provider/RAG setup](docs/providers-and-rag.md) for switching examples and
Pinecone requirements. The example defaults are IFM K2 Horizon, Deepgram Nova-3
ASR and Azure TTS. Groq, IFM, xAI Grok and OpenAI are selectable LLM providers.
LLM_PROVIDER/LLM_MODEL select the active LLM. ASR_PROVIDER/ASR_MODEL and
TTS_PROVIDER/TTS_MODEL/TTS_VOICE select independent speech components. Speech
factories return standard LiveKit STT/TTS interfaces. The separate voice console
connects these to microphone/speaker input/output. Speech needs `requirements-voice.txt`, installed by the setup script into the Python 3.11 environment.

Inspect selections without showing keys or making API calls:

```sh
python -m emi_agent --show-config
```

Try local document retrieval using the fictional Markdown in knowledge/:

```sh
RAG_BACKEND=local python -m emi_agent --rag-ingest --offline
RAG_BACKEND=local python -m emi_agent --mode documents --offline
```

Ask `Are payment links real?`. Offline mode returns source excerpts and locations.
Omit --offline from document chat for generated, cited answers from your configured
LLM. Add UTF-8 .md/.txt or PDFs to RAG_DOCUMENTS_DIR and re-ingest. PDF parsing
uses optional Docling dependencies; see [the RAG pipeline](docs/rag-pipeline.md).
Local retrieval uses lexical BM25; Pinecone uses integrated semantic embeddings.
Standalone Q&A is an operator-facing mode. RAG_CALL_ENABLED=true also enables
brief knowledge answers after borrower verification in terminal/voice calls.
The backend retains control of payment actions, escalation and outcome records.

The application uses **no LangChain framework**. Retrieval runs through the
RetrievalStore, LLMClient and trusted state machine. Pinecone remains the selected hosted backend.

```sh
# Install optional PDF parser into the supported voice environment.
.venv-voice/bin/python -m pip install -r requirements-rag.txt
.venv-voice/bin/python -m emi_agent --rag-preview
.venv-voice/bin/python -m emi_agent --rag-ingest

# Repeated local baseline or hosted retrieval evaluation after ingestion.
python -m emi_agent.rag_eval --offline --repeats 3
python -m emi_agent.rag_eval --repeats 3
```

Ingestion uploads only the selected corpus and may incur usage charges. Keep
assignment/project instructions outside the borrower corpus. Preview produces
source/page metadata without Pinecone writes. See [the observed baseline](docs/rag-evaluation-report.md)
for results and the distinction between local, mocked and live evidence.

## Validation and next phases

`python -m evals.run_scenarios` runs the 20-case matrix (S01 to S20), three runs each, and
writes a report to `runs/evals/`. The default `scripted` mode uses fixed classifier decisions
and checks state, disclosure, conduct and outcomes. `--mode llm` uses the configured provider.
Neither mode tests audio. Results from December 2: 60 of 60 scripted runs and 48 of 60 runs with the real
classifier (IFM), with the failures analysed in [evaluation results](docs/evaluation-results.md). See also
[evaluation scenarios](docs/evaluation-scenarios.md).

The unit suite also repeats 14 scripted offline branch scenarios three times each, plus
backend boundary, provider contract, error, date, language, turn-gathering and tool tests. These are
**deterministic regression checks**. They do not measure LLM variability, tone, speech, or audio latency.
See [current status](docs/project-status.md) for evidence and remaining work.

The expanded tests also cover Groq, IFM, xAI and OpenAI routing, four speech factories, provider
registration, local retrieval, citation rejection, and mocked Pinecone contracts.
These checks do not establish live integration or factual grounding.

On 2026-12-02 all 175 tests passed on Python 3.11 (`python -m unittest discover -s tests` in the 3.11 environment).
They use mocks and simulated sessions. They are not hosted Pinecone, PDF or audio validation.
See [current status](docs/project-status.md) for the remaining checks.

## Microphone voice console

The default voice flow starts without a selected borrower and looks up the four
digits you say in [the fictional dataset](emi_agent/data/borrowers.json).
Say **"four eight two one"** for Ananya or **"one nine five seven"** for Meera.
No borrower ID argument is needed. No full phone number is stored or accepted.
`VOICE_BORROWER_MODE=lookup` is the default and ignores an old `VOICE_BORROWER_ID`
setting. Set `VOICE_BORROWER_MODE=fixed` to opt into a preselected outbound fixture.
See
[the operator fixture table](docs/voice-testing.md#fictional-borrower-dataset-and-verification).

IFM is now the active LLM in the local environment. The voice adapter connects
ASR → backend-controlled EMI turns → TTS using LiveKit's local console mode.
No media-server connection is required for this local voice test. Pinecone is
used only for verified knowledge questions when RAG_CALL_ENABLED=true; set it to
false to exercise reminder calls without knowledge retrieval.

```sh
bash scripts/setup-voice.sh --install-python &&
.venv-voice/bin/python -m emi_agent.voice download-files &&
.venv-voice/bin/python -m emi_agent.voice --check --network &&
.venv-voice/bin/python -m emi_agent.voice console --log-level warn
```

See [voice setup and acceptance checks](docs/voice-testing.md). The current
voice venv has Python 3.11 and installed speech packages. Provider DNS and
hardware access remain unavailable in the sandbox, so a live microphone
conversation has not been validated here. The added tests use
simulated sessions and check cancellation, privacy and resource cleanup.

Next: run real provider conversations, add the repeated adaptive borrower simulator
and failure report, and improve phrasing/language support. Measure real audio latency and barge-in
on a working audio environment. Full assignment delivery still needs the audio demo
and evaluation results described in the requirements review.
