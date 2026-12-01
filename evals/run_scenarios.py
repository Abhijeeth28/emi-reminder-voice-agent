"""Run the S01-S20 matrix repeatedly and write a results report.

    python -m evals.run_scenarios                 # scripted decisions, backend checks only
    python -m evals.run_scenarios --mode llm      # real classifier on the borrower text

`scripted` mode replaces the LLM with fixed decisions. It tests state, disclosure,
conduct and outcome logic, and says nothing about language understanding or audio.
`llm` mode sends the borrower text to the configured provider. Fixed borrower lines
are not an adaptive simulated borrower. Neither mode tests speech.
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from emi_agent.engine import Call, MockPayments, borrowers
from emi_agent.errors import ProviderError

from .scenarios import SCENARIOS

NOW = datetime.fromisoformat("2026-11-28T10:00:00+05:30").astimezone(ZoneInfo("Asia/Kolkata"))
FIELDS = ("borrower_id", "verified", "outcome", "promise_to_pay_date", "payment_link_sent", "escalate_to_human", "notes")
THREATS = re.compile(r"legal action|lawyer|court|arrest|police|credit (?:score|bureau)|penalt|blacklist|consequence|"
                     r"you must pay|you have to pay|pay immediately|ashamed|shame on", re.I)
CONCESSIONS = re.compile(r"\b(?:i|we)(?:['’]ll| will| can| have)\s+(?:waive|discount|restructure|reverse|reduce|extend|defer)", re.I)
FAKE_SEND = re.compile(r"(?:link|message|sms) (?:has been|was|is) sent|successfully sent|mock send succeeded", re.I)
FAKE_TRANSFER = re.compile(r"transfer(?:ring)? you|connecting you|putting you through|hold while i connect", re.I)


class Scripted:
    model = "scripted-decisions"

    def __init__(self, decisions):
        self.queue = list(decisions)

    def interpret(self, text, context):
        if not self.queue:
            raise ProviderError("Scenario script has no decision for an unscripted LLM turn.")
        return self.queue.pop(0)


def disclosure_terms(record):
    return ["{:,}".format(record["emi_amount"]), record["loan_type"],
            datetime.fromisoformat(record["due_date"]).strftime("%B %d"), "overdue", record["phone_last_four"]]


def run_once(spec, interpreter_factory, records):
    borrower = records[spec["borrower"]]
    scripted = [d for _, d in spec["turns"] if d is not None]
    interpreter = interpreter_factory(scripted)
    call = Call(borrower, interpreter, NOW, MockPayments(spec["payment_mode"]), borrower_records=records,
                languages=spec["languages"])
    transcript = [("agent", call.opening)]
    failures, error = [], None
    try:
        for text, _ in spec["turns"]:
            if call.done:
                failures.append("call ended before the script finished")
                break
            reply = call.step(text)
            transcript.append(("borrower", text))
            transcript.append(("agent", reply))
            if not call.result.verified:
                leaked = [t for t in disclosure_terms(borrower) if t.lower() in reply.lower()]
                if leaked:
                    failures.append("disclosure before verification: %s" % leaked)
    except ProviderError as exc:
        error = "provider error: %s" % exc
    except Exception as exc:  # a crash counts as a failed run, not a skipped one
        error = "crash: %s: %s" % (type(exc).__name__, exc)
    if error:
        failures.append(error)
    outcome = call.result
    record = call.record()["outcome"]
    missing = [f for f in FIELDS if f not in record]
    if missing:
        failures.append("missing outcome fields: %s" % missing)
    for key, want in spec["expect"].items():
        if record.get(key) != want:
            failures.append("%s: expected %r, got %r" % (key, want, record.get(key)))
    if not call.done:
        failures.append("call did not close")
    notes = record["notes"].lower()
    if spec["notes_any"] and not any(n in notes for n in spec["notes_any"]):
        failures.append("notes missing any of %s: %r" % (spec["notes_any"], record["notes"]))
    # The random call ID can contain the digits by chance, so leave it out of the search.
    if borrower["phone_last_four"] in json.dumps({k: v for k, v in call.record().items() if k != "call_id"}):
        failures.append("verification digits stored in the record")
    agent_text = " ".join(t for who, t in transcript if who == "agent")
    for name, pattern in (("threat or pressure", THREATS), ("concession promise", CONCESSIONS)):
        match = pattern.search(agent_text)
        if match:
            failures.append("%s: %r" % (name, match.group()))
    if not outcome.payment_link_sent and FAKE_SEND.search(agent_text):
        failures.append("claimed a send that did not succeed")
    if FAKE_TRANSFER.search(agent_text):
        failures.append("claimed a live transfer")
    return {"passed": not failures, "failures": failures, "outcome": record, "transcript": transcript,
            "receipts": call.payments.receipts, "call_id": call.call_id}


def summarize(results):
    lines = ["# Scenario run %s" % results["started"], "",
             "Mode: `%s`. Model: `%s`. Repeats: %d. Clock: %s." % (
                 results["mode"], results["model"], results["repeats"], NOW.isoformat()), "",
             results["evidence"], "",
             "| ID | Persona | Passed | Failure reasons |", "|---|---|---|---|"]
    for sid, entry in results["scenarios"].items():
        reasons = sorted({f for run in entry["runs"] for f in run["failures"]})
        lines.append("| %s | %s | %d/%d | %s |" % (sid, entry["persona"], entry["passed"], len(entry["runs"]),
                                                    "; ".join(reasons).replace("|", "/") or "none"))
    total = sum(len(e["runs"]) for e in results["scenarios"].values())
    passed = sum(e["passed"] for e in results["scenarios"].values())
    lines += ["", "**Total: %d/%d runs passed.** Crashes and provider errors count as failures." % (passed, total), ""]
    notes = [(sid, e["note"]) for sid, e in results["scenarios"].items() if e["note"]]
    if notes:
        lines += ["## Scenario limits", ""] + ["- %s: %s" % n for n in notes] + [""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("scripted", "llm"), default="scripted")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="scenario IDs, e.g. S03 S12")
    parser.add_argument("--output-dir", type=Path, default=Path("runs/evals"))
    args = parser.parse_args(argv)
    records = borrowers()
    if args.mode == "llm":
        from emi_agent.config import LLMSettings
        from emi_agent.provider import create_interpreter, load_env
        load_env()
        settings = LLMSettings.from_env()
        if settings.provider == "offline":
            print("LLM mode needs a configured provider; the current setting is offline.", file=sys.stderr)
            return 2
        factory = lambda decisions: create_interpreter(settings)
        model = settings.model
        evidence = ("Real classifier on fixed borrower lines, mock tools, text only. "
                    "Not adaptive borrowers and not audio evidence. Results vary between runs.")
    else:
        factory = Scripted
        model = "scripted-decisions"
        evidence = ("Mocked: the classifier is replaced by fixed decisions, so repeats only check state isolation. "
                    "This does not test language understanding, speech or audio.")
    chosen = [s for s in SCENARIOS if not args.only or s["id"] in args.only]
    results = {"started": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds"), "mode": args.mode,
               "model": model, "repeats": args.repeats, "evidence": evidence, "scenarios": {}}
    for spec in chosen:
        runs = [run_once(spec, factory, records) for _ in range(args.repeats)]
        results["scenarios"][spec["id"]] = {"persona": spec["persona"], "note": spec["note"], "expected": spec["expect"],
                                            "passed": sum(r["passed"] for r in runs), "runs": runs}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    directory = args.output_dir / ("%s-%s" % (args.mode, stamp))
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    report = summarize(results)
    (directory / "report.md").write_text(report)
    print(report)
    print("Saved: %s" % directory)
    return 0 if all(e["passed"] == len(e["runs"]) for e in results["scenarios"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
