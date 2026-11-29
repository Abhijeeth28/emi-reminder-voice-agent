import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import LLMSettings, SpeechSettings
from .engine import Call, MockPayments, borrowers
from .llm import LLMClient
from .observability import configure_logging
from .provider import ProviderError, create_interpreter, load_env
from .rag import AnswerCache, DocumentQA, RagSettings, call_knowledge, create_store, read_documents


def document_chat(settings, llm, offline):
    service = DocumentQA(create_store(settings), None if offline or llm.provider == "offline" else LLMClient(llm), settings.top_k,
                          AnswerCache(settings.cache_path, settings.cache_ttl) if settings.cache_enabled else None,
                          settings.cache_version)
    print("Document Q&A | %s retrieval | %s | /quit to exit" % (settings.backend, "offline excerpts" if service.client is None else llm.provider))
    try:
        while True:
            question = input("Question: ")
            if question.strip().lower() in ("/quit", "/stop"):
                break
            try:
                result = service.answer(question)
                print("Answer: " + result["answer"])
                for source in result["sources"]:
                    location = "pages " + ','.join(map(str, source['pages'])) if source.get('pages') else "line " + str(source['line'])
                    print("[%s] %s: %s" % (source["id"], source["source"], location))
            except (ValueError, ProviderError, OSError):
                print("Unable to answer. Check the selected index, provider settings and connectivity.")
    except (EOFError, KeyboardInterrupt):
        print("\nDocument Q&A ended.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Lumen Finance fictional EMI terminal demo")
    parser.add_argument("--borrower", help="Optional fixed outbound fixture; omitted means look up by supplied four digits")
    parser.add_argument("--offline", action="store_true", help="Use limited local rules; no API calls")
    parser.add_argument("--mode", choices=("emi", "documents"), default="emi")
    parser.add_argument("--show-config", action="store_true", help="Print provider settings without credentials; no API calls")
    ingest = parser.add_mutually_exclusive_group()
    ingest.add_argument("--rag-ingest", action="store_true", help="Index RAG_DOCUMENTS_DIR; uploads to Pinecone when selected")
    ingest.add_argument("--rag-preview", action="store_true", help="Parse/chunk selected files and show provenance; no uploads or embedding calls")
    parser.add_argument("--list-borrowers", action="store_true", help="List fictional demo fixtures, including test verification digits")
    parser.add_argument("--now", help="Freeze call clock with timezone, e.g. 2026-11-28T10:00:00+05:30")
    parser.add_argument("--payment-mode", choices=("success", "failure", "timeout"), default="success")
    parser.add_argument("--output-dir", type=Path, default=Path("runs"))
    args = parser.parse_args()
    records = borrowers()
    if args.list_borrowers:
        print("Fictional demo operator fixtures (not a borrower-facing screen):")
        for row in records.values():
            print("{borrower_id}: {name}; test verification: {phone_last_four}; {preferred_language}".format(**row))
        return 0
    if args.borrower is not None and args.borrower not in records:
        parser.error("Unknown borrower. Use --list-borrowers.")
    try:
        load_env()
        configure_logging()
        llm = LLMSettings.from_env()
        rag = RagSettings.from_env()
        if args.show_config:
            print(json.dumps({"llm": {"provider": "offline" if args.offline else llm.provider,
                                     "model": "offline-rules" if args.offline or llm.provider == "offline" else llm.model},
                              "asr": SpeechSettings.from_env("ASR").public(),
                              "tts": SpeechSettings.from_env("TTS").public(),
                              "speech_active_in_terminal": False, "rag_backend": rag.backend}, indent=2))
            return 0
        if args.rag_ingest or args.rag_preview:
            if args.offline and rag.backend != "local" and not args.rag_preview:
                raise ValueError("--offline cannot upload to Pinecone. Select RAG_BACKEND=local.")
            chunks = read_documents(rag.documents, rag, allow_pdf=not args.offline)
            if args.rag_preview:
                print(json.dumps({"chunks": len(chunks), "audience": rag.audience,
                                  "sources": [c.location(c.id) for c in chunks]}, indent=2))
                return 0
            count = create_store(rag).ingest(chunks)
            AnswerCache(rag.cache_path).clear()  # cached answers belong to the old corpus
            print("Indexed %s chunks with %s. Pinecone writes may take time to become searchable." % (count, rag.backend))
            return 0
        if args.mode == "documents":
            if args.offline and rag.backend != "local":
                raise ValueError("--offline requires RAG_BACKEND=local; Pinecone needs network access.")
            return document_chat(rag, llm, args.offline)
        now = datetime.fromisoformat(args.now) if args.now else datetime.now(ZoneInfo("Asia/Kolkata"))
        if now.tzinfo is None:
            raise ValueError("--now must include a timezone offset")
        now = now.astimezone(ZoneInfo("Asia/Kolkata"))
        interpreter = create_interpreter(llm, offline=args.offline)
        knowledge = call_knowledge(llm, offline=args.offline)
    except (ValueError, ProviderError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    call = Call(records[args.borrower] if args.borrower is not None else None, interpreter, now,
                MockPayments(args.payment_mode), knowledge=knowledge, borrower_records=records)
    print("Lumen Finance | fictional terminal demo | " + interpreter.model)
    print("Type /stop or /quit to end. English only in Phase 1. No real messages are sent.")
    print("Agent: " + call.opening)
    exit_code = 0
    try:
        while not call.done:
            text = input("You: ")
            if text.strip().lower() == "/quit":
                text = "/stop"
            started = time.perf_counter()
            reply = call.step(text)
            call.events.append({"turn": len(call.events) + 1,
                                "text_processing_seconds": round(time.perf_counter() - started, 4)})
            print("Agent: " + reply)
    except (EOFError, KeyboardInterrupt):
        call.note("Terminal input ended; no further intent inferred.")
        print("\nConversation ended.")
    finally:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            path = args.output_dir / (call.call_id + ".json")
            with path.open("x") as output:
                json.dump(call.record(), output, indent=2)
                output.write("\n")
            print("\nOutcome: " + json.dumps(call.record()["outcome"], indent=2))
            print("Saved: " + str(path))
        except OSError:
            print("Could not save the outcome. Check output-directory permissions.", file=sys.stderr)
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
