"""Export bounded, shareable diagnostics. Never copy chat, generated programs, or raw errors."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

from scripts.run_memory import recollect


def extract(row, previous):
    if row.get("attempt", 1) > 1:
        if not previous or previous["cell"][:-1] != row["cell"][:-1] or previous["attempt"] + 1 != row["attempt"]:
            raise ValueError("Broken sequence")
        arm = row["memory_arm"]
        if arm == "lessons":
            memory = row["lessons"]
            if set(memory) != set(row["bot_logs"]) or len(row["lesson_usage"]) != len(row["bot_logs"]):
                raise ValueError("Missing reflection")
        else:
            memory, _ = recollect(previous, arm, None)
        expected = {b: hashlib.sha256(s.encode()).hexdigest() for b, s in memory.items()}
        if expected != row["prior_hash"]:
            raise ValueError("Previous-attempt digest mismatch")
    elif row.get("prior_hash"):
        raise ValueError("Memory leaked into first attempt")

    fields = (
        "task_id",
        "model",
        "harness",
        "effort",
        "max_tokens",
        "attempt",
        "memory_arm",
        "score",
        "passed",
        "metrics",
        "llm_errors",
        "llm_calls",
        "bridge_errors",
        "observation_errors",
        "channel_errors",
        "worker_errors",
        "unfinished_workers",
        "js_ok",
        "js_err",
        "in_tokens",
        "out_tokens",
        "duration_s",
        "cost_usd",
        "total_cost_usd",
        "lesson_usage",
        "telemetry",
    )
    out = {k: row[k] for k in fields if k in row}
    out["cohort"] = "smoke" if "study" not in row else ("pilot" if row["study"]["pilot"] else "memory")
    out["isolated"] = row.get("study", {}).get("isolated", False)
    out["memory_recipients"] = len(row.get("prior_hash", {}))
    out["first_script_s"] = [next((t["t"] for t in turns if "code" in t), None) for turns in row["bot_logs"].values()]
    turns = [turn for history in row["bot_logs"].values() for turn in history]
    out["deadline_errors"] = sum(
        t.get("llm_error", "").startswith("deadline:")
        or ("Timeout" in t.get("llm_error", "") and t["t"] >= row["duration_s"])
        for t in turns
    )
    out["length_errors"] = sum(
        any(x in t.get("llm_error", "") for x in ("reason=length", "reason=max_tokens")) for t in turns
    )
    out["late"] = sum(1 for t in turns if t.get("late_response"))
    out["finish"] = dict(Counter(t.get("finish_reason") or "unknown" for t in turns if "out_tokens" in t))
    digests = [
        json.loads(t["observation"].split("json\n", 1)[1].split("\n```")[0]).get("execution_digest", {})
        for turns in row.get("transcripts", {}).values()
        for t in turns
    ]
    out["reported_background_errors"] = sum(len(d.get("recent_errors", [])) for d in digests) if digests else None
    out["script_timeouts"] = sum("timed out" in str(t.get("error")) for t in turns)
    out["reasoning_tokens_reported"] = sum(t.get("reasoning_tokens") or 0 for t in turns)
    out["median_request_s"] = median([t["latency_s"] for t in turns if "latency_s" in t] or [0])
    out["turns"] = {
        bot: [
            {
                k: t[k]
                for k in (
                    "turn",
                    "t",
                    "requested_at_s",
                    "time_budget_s",
                    "latency_s",
                    "ok",
                    "code_chars",
                    "in_tokens",
                    "out_tokens",
                    "reasoning_tokens",
                    "finish_reason",
                    "late_response",
                    "active_bg",
                )
                if k in t
            }
            for t in history
        ]
        for bot, history in row["bot_logs"].items()
    }
    if row["task_id"] == "harvest_market":
        out["sales"] = [e for e in row["events"] if " sold " in e]
    return out


def audit(paths):
    for path in paths:
        previous = None
        for line in path.read_text().splitlines():
            row = json.loads(line)
            result = extract(row, previous)
            result["source"] = path.stem
            yield result
            previous = row


def summarize(rows):
    for r in rows:
        print(
            f"{r['task_id']:22} {r['harness']:10} {r.get('memory_arm', 'smoke'):10} {r.get('attempt', 1)} "
            f"{r['score']:.3f} {'PASS' if r['passed'] else 'FAIL'} calls={r['llm_calls']} "
            f"deadline={r['deadline_errors']} other_api={r['llm_errors'] - r['deadline_errors']} "
            f"trunc={r['length_errors']} js_timeout={r['script_timeouts']} bridge={r['bridge_errors']}"
        )
    finish = Counter()
    for r in rows:
        finish.update(r["finish"])
    print(f"Returned gameplay responses by finish reason {dict(finish)}")
    for key in ("deadline_errors", "length_errors", "late", "script_timeouts", "reported_background_errors"):
        print(f"{key} {sum(r.get(key) or 0 for r in rows)}")
    for arm in ("transcript", "lessons", "none"):
        block = [r for r in rows if r["cohort"] == "memory" and r["memory_arm"] == arm and r["attempt"] > 1]
        if block:
            print(
                f"Memory {arm} after first attempt, n={len(block)} "
                f"passes={sum(r['passed'] for r in block)} "
                f"game_input={sum(r['in_tokens'] for r in block)} replies={sum(r['llm_calls'] for r in block)} "
                f"USD={sum(r['total_cost_usd'] for r in block):.5f}"
            )
    print(f"{len(rows)} matches, estimated USD {sum(r.get('total_cost_usd', r['cost_usd']) for r in rows):.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", nargs="*", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.raw:
        records = list(audit(args.raw))
        if args.out:
            args.out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
    else:
        records = [json.loads(line) for line in Path("results/pilot_diagnostics.jsonl").read_text().splitlines()]
    summarize(records)
