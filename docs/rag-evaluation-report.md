# Initial retrieval evidence

This is a limited RAG baseline, not the assignment's final conversational eval.

## Observed local results

Command: `python -m emi_agent.rag_eval --offline --repeats 3 --output runs/rag-local-baseline.json`.
Corpus: fictional demo Markdown in `knowledge/`, including `emi-payments.md`.
Backend: local lexical BM25; top_k=4. No remote requests or generated answers.

The initial run contained 16 cases repeated three times (48 queries), including
12 supported cases and four unsupported cases per repetition. There were zero
execution errors. Supported source-and-heading recall@4 and MRR@4 were both 1.0.
Retrieval median was approximately 0.121 ms and p90 approximately 0.133 ms on
this machine. Raw runs are in ignored `runs/rag-local-baseline.json`.

These timings measure local in-process retrieval from a tiny corpus. They say
nothing about Pinecone, model response time or audible voice latency. Three
identical deterministic repetitions do not establish robustness. Perfect scores
on these easy supported examples are not production answer-accuracy estimates.

Unsupported-query abstention was **not measured**: retrieval can return nearby
passages even when they cannot answer a question. Use --answers and manually
review generated answers, citations and entailment. No generated-answer or
prompt-injection robustness score is claimed.

## Mocked/contract checks

The regression suite checks structural Docling-output conversion, heading/page
metadata, long-element bounds, source versions/IDs, Pinecone request/filter/score
contracts, citation and answer-length rejection, verification gating, trusted
state preservation, lookup failure and cancellation during a pending voice lookup.
Framework sessions and network responses are mocked; this is not real audio.
(Historical counts: the current suite is 175 tests on Python 3.11; Python 3.9 is no longer supported.)
The knowledge-integration checkpoint passed 61 methods on both Python 3.9
and Python 3.11. The later logging extension brings the suite to 74 methods,
including 13 logging checks; see [current status](project-status.md). These are
code-validation results, not live provider/audio or PDF tests.

## What could not be validated here

Docling was absent from the Python 3.11 voice environment. Installation of
requirements-rag.txt failed with "No matching distribution found" / no available
versions in this restricted environment. Therefore actual Docling PDF conversion,
OCR quality, parsing-model setup and dependency compatibility are not validated.

The developer's earlier normal-terminal search established Pinecone connectivity and
returned zero matches. The agent's latest real read-only search targeted
lumen-docs-v1 with audience=borrower and top_k=3; DNS failed before Pinecone
received it (URLError, errno 8, approximately 0.007 seconds). No matches or
service latency can be inferred from that failure. See
[the connectivity record](pinecone-connectivity.md) for the test and troubleshooting.
No hosted accuracy/latency, PDF upload or generated IFM answer results are claimed.
No new borrower policy PDF was supplied or automatically approved; the assignment
PDF remains project instructions, outside the borrower knowledge directory.

The borrower corpus currently consists of two Markdown files. Local preview
produced eight chunks; neither preview nor the benchmark uploaded anything.
Remote contents remain unknown from the restricted session. See
[current status](project-status.md) for the overall remaining work.

## Next validation

Install requirements-rag.txt from the normal terminal; parse a chosen PDF with
--rag-preview and inspect its headings/pages/content. Ingest into a new versioned
namespace. Run repeated live retrieval and --answers evaluations with expected
sources adjusted to that corpus. Review unsupported questions, mistaken citations,
waiver requests and hostile document instructions. Then test actual voice
interruptions, background noise, provider failure/reconnection and audible latency.
Record real failures and fixes as they are observed; none are invented here.
