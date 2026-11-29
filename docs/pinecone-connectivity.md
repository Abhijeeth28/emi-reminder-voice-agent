# Pinecone ingestion and connectivity

Recorded November 28, 2026. See [project status](project-status.md) and
[pipeline setup](rag-pipeline.md) for implementation and evidence boundaries.

## Real observations

The developer's normal Mac terminal resolved `api.pinecone.io` and successfully ran
`PineconeStore.search("Are payment links real?", 1)`, returning **0 matches**.
That established working search at that time. This preceded the audience-filter
extension, so it is not a test of every current query option.

The agent's latest **real read-only** Documents API search targeted the configured
index, namespace `lumen-docs-v1`, audience=borrower and top_k=3. The question was
"What does EMI mean, and are payment links real?". It used no mocks or uploads.
It failed in approximately 0.007 seconds:

```text
DNS: FAILED — [Errno 8] nodename nor servname provided, or not known
URLError: [Errno 8] nodename nor servname provided, or not known
```

The request did not reach Pinecone. Key validity, schema, current record count
and relevance were not verified. Other external hosts also failed DNS in the
agent environment. The developer's successful normal-terminal lookup does not remove
this session restriction; there is no evidence the Mac needs DNS changes.

**No documents were uploaded by the coding agent.** Remote changes made independently
are unknown; the failed request does not prove an empty database.

## Ingest selected files

Run from the project root in the normal terminal. Keep the existing `.env` and
check RAG_BACKEND=pinecone, host, PINECONE_NAMESPACE and RAG_DOCUMENTS_DIR. The
recorded namespace was `lumen-docs-v1`; `lumen-docs-v2` in the pipeline guide is a
suggestion for replacing a corpus, not a namespace created by the agent.

`knowledge/` currently contains two fictional Markdown files. PDFs require the
optional parser. Keep assignment/project instructions in a separate corpus;
borrower calls require approved content tagged RAG_AUDIENCE=borrower.

```sh
# Only needed when the selected corpus includes PDFs.
.venv-voice/bin/python -m pip install -r requirements-rag.txt

# Prints source metadata; does not write to Pinecone.
.venv-voice/bin/python -m emi_agent --rag-preview

# Uploads chunks; incurs Pinecone embedding/write usage.
.venv-voice/bin/python -m emi_agent --rag-ingest
```

The ingestion command attempts insertion; preview/configuration commands do not.
Allow for search readiness after a successful upload. Inspect the **same index
and namespace** in the Pinecone console as in `.env`.

## Read-only retrieval smoke test

This loads configured keys without printing them and makes a real search request:

```sh
python3 - <<'PY'
import json
from emi_agent.provider import load_env
from emi_agent.rag import PineconeStore, RagSettings

load_env()
settings = RagSettings.from_env()
print("Namespace:", settings.namespace, "Audience:", settings.audience)
try:
    matches = PineconeStore(settings).search("What does EMI mean?", 3)
    print("Matches:", len(matches))
    for chunk in matches:
        print(json.dumps({"source": chunk.source, "pages": chunk.pages,
                          "headings": chunk.headings, "score": chunk.score,
                          "excerpt": chunk.text[:300]}, ensure_ascii=False))
except Exception as error:
    print(type(error).__name__ + ": " + str(error))
PY
```

| Result | Next check |
|---|---|
| DNS/connection failure | Execution environment, network, DNS, VPN/proxy/firewall; this precedes key validation |
| HTTP 401/403 | Correct project's key, permissions and index access |
| HTTP 400/404 | Exact host, Documents API compatibility, stored integrated-embedding chunk_text field and namespace |
| Success, zero matches | Correct namespace, completed ingestion, readiness, audience tagging and configured score cutoff |
| Matches | Inspect actual text/source/page relevance; connectivity alone is not answer quality |

The adapter filters using RAG_AUDIENCE (default borrower). Older untagged records
will not match; re-ingest the approved corpus with current metadata. RAG_MIN_SCORE
can also remove results. For an **operator-only** investigation, an unfiltered
query can use `dataclasses.replace(settings, audience="", min_score=None)`.
Do not remove the borrower filter as a substitute for correcting corpus tags.

After ingestion, run
`python3 -m emi_agent.rag_eval --repeats 3 --output runs/rag-pinecone.json`.
This benchmark never ingests. Its expected sources refer to the bundled EMI
corpus; update cases for different PDFs. Add --answers for paid answer/abstention
runs and manually review factual support.
