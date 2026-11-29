# Current RAG and voice flows

These describe implemented paths, not evidence of hosted ingestion or real audio.
See [project status](project-status.md). LiveKit and the existing provider/state
interfaces provide orchestration; LangChain and Qdrant are not dependencies.

## Interactive borrower lookup

```mermaid
flowchart LR
    A[Neutral greeting: no borrower selected] --> B[Typed or spoken four-digit demo suffix]
    B --> C[Exact local dataset lookup]
    C -->|One match| D[Select borrower and verify under demo policy]
    C -->|No match| E[One retry, then close without account details]
    C -->|Multiple matches| F[Close and flag human assistance]
    D --> G[Trusted reminder flow and verified knowledge access]
```

Voice defaults to lookup mode; terminal calls omit `--borrower` for this flow.
Optional fixed outbound mode preselects a fixture and verifies its suffix.
Numbers do not go to Pinecone and the LLM cannot select borrower identity.
The fictional dataset contains four-digit suffixes only, not full phone numbers.

## Ingestion

```mermaid
flowchart LR
    A[Selected local corpus] --> B{File type}
    B -->|PDF| C[Docling conversion]
    C --> D[Structural chunks and heading breadcrumbs]
    D --> E[Character bounds and overlap]
    B -->|Markdown or text| F[Text chunks and line metadata]
    E --> G[Source, page, version and audience metadata]
    F --> G
    G --> H{Command}
    H -->|rag-preview| I[Print metadata only]
    H -->|rag-ingest and Pinecone| J[Documents API upsert]
    J --> K[Pinecone integrated embedding and storage]
    H -->|rag-ingest and local| L[Local lexical JSON index]
```

## Knowledge during a call

```mermaid
flowchart TD
    A[Typed reply or speech transcript] --> B[Trusted local checks]
    B -->|Verification, stop or silence| C[Backend state and response]
    B -->|Needs interpretation| D[Configured LLM classifies intent]
    D --> E{Knowledge intent, verified, enabled and no priority flags?}
    E -->|No| C
    E -->|Yes| F[search_lumen_knowledge]
    F --> G[Pinecone search with audience filter]
    G --> H[Passages and source metadata]
    H --> I[Configured LLM generates one brief cited answer]
    I --> J[Citation, length and action-claim checks]
    J --> K{Still current after interruption checks?}
    K -->|No| L[Discard stale answer]
    K -->|Yes| M[Remove citation markers for speech]
    M --> N[Terminal output or selected TTS]
    C --> N
    N --> O[Outcome and timing evidence]
```

Hardship, disputes, human requests, callbacks and stop stay in trusted reminder
handling. Knowledge answers preserve call stage, pending dates and consent.
Failures/insufficient evidence produce a fallback. Evidence locations/timings
remain available for inspection; raw retrieval output is not read aloud.

Local voice uses microphone → selected ASR → controller → selected TTS → speaker
through LiveKit console mode, without the Go media server. Standalone
`--mode documents` is operator Q&A and does not require borrower verification;
it shares retrieval/generation components but executes no reminder actions.
