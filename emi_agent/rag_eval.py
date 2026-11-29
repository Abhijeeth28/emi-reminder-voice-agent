"""Repeatable retrieval benchmark; live mode reads Pinecone, never ingests."""

import argparse
import json
import math
import statistics
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .config import ConfigError, LLMSettings
from .errors import ProviderError
from .llm import LLMClient
from .provider import load_env
from .observability import configure_logging
from .rag import DocumentQA, RagSettings, create_store, read_documents, search_lumen_knowledge


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def evaluate(store, cases, repeats=3, top_k=4, qa=None):
    runs = []
    for repeat in range(repeats):
        for case in cases:
            started = time.perf_counter()
            row = {"id": case['id'], "repeat": repeat + 1, "supported": case['source'] is not None}
            try:
                if qa:
                    result = qa.answer(case['question'], brief=True)
                    sources = result['sources']
                    row['abstained'] = not sources
                    row['answer'] = result['answer']
                    row['retrieval_seconds'] = result['timings']['retrieval_seconds']
                else:
                    result = search_lumen_knowledge(store, case['question'], top_k)
                    sources = [c.location('S%d' % (i+1)) for i, c in enumerate(result['chunks'])]
                    row['retrieval_seconds'] = result['retrieval_seconds']
                row['sources'] = sources
                ranks = [i + 1 for i, s in enumerate(sources) if s['source'] == case['source'] and
                         (not case.get('heading') or case['heading'] in s.get('headings', []))]
                row['hit'] = bool(ranks) if row['supported'] else None
                row['reciprocal_rank'] = 1 / ranks[0] if ranks else 0
                row['status'] = 'ok'
            except (ProviderError, ConfigError, ValueError, OSError):
                row.update(status='error', hit=False if row['supported'] else None, reciprocal_rank=0)
            row['total_seconds'] = time.perf_counter() - started
            runs.append(row)
    supported = [r for r in runs if r['supported']]
    unsupported = [r for r in runs if not r['supported']]
    timings = [r['retrieval_seconds'] for r in runs if 'retrieval_seconds' in r]
    summary = {"runs": len(runs), "errors": sum(r['status'] == 'error' for r in runs),
               "recall_at_k": sum(bool(r['hit']) for r in supported) / len(supported) if supported else None,
               "mrr_at_k": sum(r['reciprocal_rank'] for r in supported) / len(supported) if supported else None,
               "retrieval_median_seconds": statistics.median(timings) if timings else None,
               "retrieval_p90_seconds": percentile(timings, .9),
               "total_median_seconds": statistics.median(r['total_seconds'] for r in runs) if runs else None,
               "total_p90_seconds": percentile([r['total_seconds'] for r in runs], .9),
               "unsupported_abstention_rate": (sum(r.get('abstained', False) for r in unsupported) / len(unsupported)
                                                if qa and unsupported else None)}
    return {"summary": summary, "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true', help='Build isolated local lexical index; no API calls')
    parser.add_argument('--answers', action='store_true', help='Also make paid LLM calls to assess abstention; review grounding manually')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--cases', type=Path, default=Path('evals/rag-questions.json'))
    parser.add_argument('--output', type=Path, default=Path('runs/rag-eval.json'))
    args = parser.parse_args()
    if not 2 <= args.repeats <= 10:
        parser.error('--repeats must be between 2 and 10')
    if args.offline and args.answers:
        parser.error('--offline cannot make LLM answer calls')
    try:
        load_env()
        configure_logging()
        settings = RagSettings.from_env()
        if args.offline:
            settings = replace(settings, backend='local', index_path=Path('.rag/eval-index.json'))
        store = create_store(settings)
        if args.offline:
            store.ingest(read_documents(settings.documents, settings, allow_pdf=False))
        qa = DocumentQA(store, LLMClient(LLMSettings.from_env()), settings.top_k) if args.answers else None
        cases = json.loads(args.cases.read_text())
        report = evaluate(store, cases, args.repeats, settings.top_k, qa)
        report.update(timestamp=datetime.now(timezone.utc).isoformat(), backend=settings.backend,
                      namespace=settings.namespace, top_k=settings.top_k, min_score=settings.min_score,
                      answer_model=LLMSettings.from_env().model if args.answers else None,
                      evidence='local lexical retrieval only' if args.offline else 'live retrieval; text only',
                      limitations='Source/heading recall is not answer correctness. Unsupported retrieval results are not scored as hallucinations. No audio latency measured.')
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report['summary'], indent=2))
        print('Saved:', args.output)
        return 1 if report['summary']['errors'] else 0
    except (ConfigError, ProviderError, ValueError, OSError):
        print('Evaluation could not start; check configuration, corpus and connectivity. No uploads performed.')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
