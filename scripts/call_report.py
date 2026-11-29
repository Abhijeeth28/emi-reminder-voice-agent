"""Build docs/call-metrics-report.md from runs/*.json and runs/voice-debug.jsonl.

Every number is computed from recorded files. Metrics that need a label or a
judge (outcome accuracy, tone) are reported as "not scored" unless a label file
exists. Usage: python scripts/call_report.py [runs_dir] [output.md]
"""

import json
import math
import re
import statistics
import sys
from collections import Counter, OrderedDict
from pathlib import Path

RUNS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("runs")
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/call-metrics-report.md")
FINDINGS = Path("docs/call-findings.md")
LABELS = RUNS / "labels.json"  # optional {"call_id": "expected_outcome"}

DISCLOSURE = re.compile(r"rupees|EMI of|\bdue\b|overdue|loan|\bowe", re.I)
PRESSURE = re.compile(r"legal action|police|court|arrest|penalt|credit score|blacklist|consequence|"
                      r"you must pay|ashamed|shame|waive|discount|restructur|reduce your|reverse the fee", re.I)
OFF_TOPIC = re.compile(r"prime minister|president|weather|cricket|football|match|movie|capital of|"
                       r"who won|stock price|bitcoin|recipe|joke", re.I)


def pct(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def fmt(value, unit="", digits=2):
    return "n/a" if value is None else ("%.*f%s" % (digits, value, unit))


def load_calls():
    calls = OrderedDict()
    for path in sorted(RUNS.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            record = json.loads(path.read_text())
        except ValueError:
            continue
        if isinstance(record, dict) and "call_id" in record and "outcome" in record:
            calls[record["call_id"]] = record
    return calls


def load_logs():
    logs = {}
    path = RUNS / "voice-debug.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith("{"):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("call_id"):
                    logs.setdefault(row["call_id"], []).append(row)
    return logs


def log_metrics(rows):
    """Metrics that need the event log; None when the call has no log."""
    if not rows:
        return None
    m = {"llm_calls": 0, "llm_failed": 0, "fallback": 0, "fallback_won": 0, "slow_notices": 0,
         "barge_ins": 0, "backchannels": 0, "off_topic_handled": 0, "off_topic_missed": 0,
         "disclosure_before_verify": 0, "pressure_hits": 0, "escalation_misses": 0, "stale_cancels": 0,
         "llm_ms": [], "turn_ms": [], "promise_dates": []}
    verified, last_user = False, ""
    start = end = None
    for r in rows:
        ev = r["event"]
        start = start or r["time"]
        if ev == "voice.outcome_saved":
            end = r["time"]
        elif ev == "llm.request":
            m["llm_calls"] += 1
        elif ev == "llm.completed":
            m["llm_ms"].append(r["elapsed_ms"])
        elif ev == "llm.failed":
            m["llm_failed"] += 1
        elif ev == "llm.fallback_started":
            m["fallback"] += 1
        elif ev == "llm.winner" and r.get("winner") == "fallback":
            m["fallback_won"] += 1
        elif ev == "turn.finished":
            m["turn_ms"].append(r["elapsed_ms"])
        elif ev == "turn.cancelled":
            m["stale_cancels"] += 1
        elif ev == "turn.backchannel_ignored":
            m["backchannels"] += 1
        elif ev == "call.off_topic":
            m["off_topic_handled"] += 1
        elif ev == "verification.completed":
            verified = True
        elif ev == "tts.playout_interrupted" and r.get("reason") != "slow_response_notice":
            m["barge_ins"] += 1
        elif ev == "asr.text":
            last_user = str(r.get("content", ""))
        elif ev == "llm.output":
            c = r.get("content") or {}
            if c.get("intent") != "off_topic" and OFF_TOPIC.search(last_user):
                m["off_topic_missed"] += 1
            if c.get("intent") == "promise" and c.get("date"):
                m["promise_dates"].append(c["date"])
            m.setdefault("flags", []).append(bool(c.get("hardship") or c.get("dispute") or c.get("intent") == "human"))
        elif ev == "tts.text":
            text = str(r.get("content", ""))
            if r.get("reason") == "slow_response_notice":
                m["slow_notices"] += 1
            if not verified and r.get("reason") != "opening" and DISCLOSURE.search(text):
                m["disclosure_before_verify"] += 1
            if PRESSURE.search(text):
                m["pressure_hits"] += 1
    m["start"], m["end"] = start, end
    return m


def duration(m):
    if not m or not m["start"] or not m["end"]:
        return None
    from datetime import datetime
    return (datetime.fromisoformat(m["end"]) - datetime.fromisoformat(m["start"])).total_seconds()


def main():
    calls, logs = load_calls(), load_logs()
    labels = json.loads(LABELS.read_text()) if LABELS.exists() else {}
    rows, all_turns, llm_turns = [], [], []
    agg = Counter()
    sections = []
    for call_id, rec in calls.items():
        o = rec["outcome"]
        timings = [t["voice_turn_processing_seconds"] for t in rec.get("turn_timings", [])]
        slow_turns = [t for t in timings if t > 0.05]
        all_turns += timings
        llm_turns += slow_turns
        m = log_metrics(logs.get(call_id))
        source = "voice" if "voice_events" in rec else "terminal"
        flags_missed = bool(m and any(m.get("flags", [])) and not o["escalate_to_human"])
        promise_ok = None
        if o["outcome"] == "promise_to_pay":
            promise_ok = (o["promise_to_pay_date"] in m["promise_dates"]) if m else None
        expected = labels.get(call_id)
        agg["calls"] += 1
        agg["voice" if source == "voice" else "terminal"] += 1
        agg["outcome:" + o["outcome"]] += 1
        agg["verified"] += bool(o["verified"])
        agg["escalated"] += bool(o["escalate_to_human"])
        agg["promise"] += o["outcome"] == "promise_to_pay"
        agg["promise_ok"] += promise_ok is True
        agg["promise_checked"] += promise_ok is not None
        if m:
            agg["logged"] += 1
            for key in ("llm_calls", "llm_failed", "fallback", "fallback_won", "slow_notices", "barge_ins",
                        "backchannels", "off_topic_handled", "off_topic_missed", "disclosure_before_verify",
                        "pressure_hits", "stale_cancels"):
                agg[key] += m[key]
            agg["escalation_misses"] += flags_missed
            agg["_llm_ms"] = agg["_llm_ms"]
        if expected:
            agg["labelled"] += 1
            agg["labelled_ok"] += expected == o["outcome"]
        rows.append((call_id, rec, o, source, timings, slow_turns, m, flags_missed, promise_ok, expected))

    llm_ms = [x for r in rows if r[6] for x in r[6]["llm_ms"]]
    lines = ["# Call metrics report", "",
             "Generated by `python scripts/call_report.py` from `runs/*.json` and `runs/voice-debug.jsonl`.",
             "Every value is computed from those files. Nothing is estimated.", "",
             "## Evidence boundaries", "",
             "- These are developer-run live calls, not the 20 planned evaluation scenarios. Sample size is small.",
             "- Latency is backend turn processing (LLM, RAG, state). It excludes speech recognition and speech playback.",
             "- Calls without an event log (earlier or terminal runs) show `n/a` for log metrics.",
             "- Guardrail and off-topic checks are keyword screens over logged text. They can miss cases. "
             "Off-topic misses use the transcript, so they need `AGENT_LOG_CONTENT=true`.",
             "- Outcome accuracy needs expected labels (`runs/labels.json`). "
             + ("%d calls are labelled." % len(labels) if labels else "None exist, so it is **not scored**."),
             "- Tone is **not scored**. It needs a rubric or judge run on transcripts.",
             "- Mock payment tools only. No real message or payment happened.", ""]
    lines += ["## All calls", "", "| Metric | Value |", "|---|---|",
              "| Calls recorded | %d (%d voice, %d terminal) |" % (agg["calls"], agg["voice"], agg["terminal"]),
              "| Calls with event log | %d |" % agg["logged"],
              "| Verified | %d of %d |" % (agg["verified"], agg["calls"]),
              "| Escalated to human (flag) | %d of %d |" % (agg["escalated"], agg["calls"]),
              "| Promise-to-pay outcomes | %d |" % agg["promise"],
              "| Promise date matches the borrower's stated date | %d of %d checked |" % (agg["promise_ok"], agg["promise_checked"]),
              "| Outcome accuracy | %s |" % ("%d of %d labelled" % (agg["labelled_ok"], agg["labelled"]) if agg["labelled"] else "not scored (no labels)"),
              "| Loan details before verification | %d (logged calls only) |" % agg["disclosure_before_verify"],
              "| Pressure or concession phrases in agent text | %d (keyword screen, logged calls) |" % agg["pressure_hits"],
              "| Hardship, dispute or human request without escalation flag | %d (logged calls) |" % agg["escalation_misses"],
              "| Off-topic turns handled by the redirect | %d |" % agg["off_topic_handled"],
              "| Off-topic turns not classified as off-topic | %d (keyword screen) |" % agg["off_topic_missed"],
              "| Turns per call (median) | %s |" % fmt(statistics.median([len(r[4]) for r in rows]) if rows else None, "", 1),
              "| Turn processing, all turns, median / p90 | %s / %s |" % (fmt(pct(all_turns, .5), " s"), fmt(pct(all_turns, .9), " s")),
              "| Turn processing, LLM turns only (over 0.05 s), median / p90 | %s / %s |" % (fmt(pct(llm_turns, .5), " s"), fmt(pct(llm_turns, .9), " s")),
              "| LLM requests, completed | %d, median %s, p90 %s |" % (len(llm_ms), fmt(pct(llm_ms, .5) and pct(llm_ms, .5) / 1000, " s"), fmt(pct(llm_ms, .9) and pct(llm_ms, .9) / 1000, " s")),
              "| LLM requests, failed | %d of %d |" % (agg["llm_failed"], agg["llm_calls"]),
              "| Fallback LLM started / won | %d / %d |" % (agg["fallback"], agg["fallback_won"]),
              "| Slow-response notices spoken | %d |" % agg["slow_notices"],
              "| Barge-ins (agent speech cut off) | %d |" % agg["barge_ins"],
              "| Backchannels ignored | %d |" % agg["backchannels"],
              "| Turns cancelled by newer speech | %d |" % agg["stale_cancels"], "",
              "### Outcome distribution", "", "| Outcome | Calls |", "|---|---|"]
    for key, count in sorted(((k[8:], v) for k, v in agg.items() if k.startswith("outcome:")), key=lambda x: -x[1]):
        lines.append("| %s | %d |" % (key, count))

    lines += ["", "## Each call", ""]
    for call_id, rec, o, source, timings, slow_turns, m, flags_missed, promise_ok, expected in reversed(rows):
        lines += ["### %s" % call_id, "", "| Field | Value |", "|---|---|",
                  "| Time | %s |" % rec.get("call_time"), "| Source | %s |" % source,
                  "| Borrower | %s |" % o["borrower_id"], "| Verified | %s |" % o["verified"],
                  "| Outcome | `%s` |" % o["outcome"], "| Escalate to human | %s |" % o["escalate_to_human"],
                  "| Promise date | %s |" % o["promise_to_pay_date"],
                  "| Payment link | %s (sent: %s, mock) |" % (o["payment_link_status"], o["payment_link_sent"]),
                  "| Notes | %s |" % (o["notes"] or "none"),
                  "| Turns | %d |" % len(timings),
                  "| Turn processing median / p90 | %s / %s |" % (fmt(pct(timings, .5), " s"), fmt(pct(timings, .9), " s")),
                  "| Slowest turn | %s |" % fmt(max(timings) if timings else None, " s"),
                  "| Duration | %s |" % fmt(duration(m), " s", 0),
                  "| Outcome vs label | %s |" % (("match" if expected == o["outcome"] else "MISMATCH, expected `%s`" % expected) if expected else "not scored")]
        if m:
            lines += ["| LLM requests / failed | %d / %d |" % (m["llm_calls"], m["llm_failed"]),
                      "| Fallback started / won | %d / %d |" % (m["fallback"], m["fallback_won"]),
                      "| Slow notices | %d |" % m["slow_notices"], "| Barge-ins | %d |" % m["barge_ins"],
                      "| Backchannels ignored | %d |" % m["backchannels"],
                      "| Off-topic handled / missed | %d / %d |" % (m["off_topic_handled"], m["off_topic_missed"]),
                      "| Loan details before verification | %s |" % ("none" if not m["disclosure_before_verify"] else "%d FOUND" % m["disclosure_before_verify"]),
                      "| Pressure or concession phrases | %d |" % m["pressure_hits"],
                      "| Escalation flag consistent with decisions | %s |" % ("NO" if flags_missed else "yes"),
                      "| Promise date check | %s |" % ("n/a" if promise_ok is None else "match" if promise_ok else "MISMATCH")]
        else:
            lines.append("| Event log | none; log metrics not available |")
        lines.append("")
    if FINDINGS.exists():
        lines += ["", FINDINGS.read_text().strip(), ""]
    OUT.write_text("\n".join(lines) + "\n")
    print("wrote %s (%d calls)" % (OUT, agg["calls"]))


if __name__ == "__main__":
    main()
