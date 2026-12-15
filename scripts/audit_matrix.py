"""Recompute the historical ladder without choosing a repeat on the basis of score."""

import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from embodied.matrix_runner import MATRIX_HARNESSES

MODELS = {
    "google/gemma-4-31b-it",
    "gemini-3.5-flash-lite",
    "deepseek/deepseek-v4.1-flash-1017",
    "anthropic/claude-haiku-4.5",
    "anthropic/claude-sonnet-5.5",
    "gemini-4-neon",
    "google/gemini-4-neon",
}


def usable(r):
    return (
        r["llm_calls"] >= 2
        and r["bridge_errors"] <= 1
        and r["llm_errors"] <= max(3, int(0.35 * r["llm_calls"]))
        and not any("402" in e for e in r["llm_error_samples"])
    )


def compare(rows, strict=True):
    groups = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(rows, 1):
        if row["model"] not in MODELS or (not usable(row) if strict else not row["llm_calls"]):
            continue
        # Keep provider IDs separate. Every included model/task must have all six levels.
        groups[(row["model"], row["task_id"])][row["harness"]].append((i, row))
    full = {k: v for k, v in groups.items() if set(v) == set(MATRIX_HARNESSES)}

    def summary(keys):
        out = {}
        for h in MATRIX_HARNESSES:
            data = [full[key][h] for key in keys]
            out[h] = {
                metric: round(mean(mean(row[metric] for _, row in group) for group in data), 5)
                for metric in ["score", "passed", "cost_usd"]
            }
            out[h]["adoption"] = round(
                mean(mean(row["telemetry"]["adopted_continuous_rate"] for _, row in group) for group in data), 5
            )
            out[h]["lines"] = [[i for i, _ in group] for group in data]
        return out

    tasks = sorted({t for _, t in full})
    return {
        "n_complete": len(full),
        "included": sorted(full),
        "overall": summary(sorted(full)),
        "tasks": {task: summary([k for k in sorted(full) if k[1] == task]) for task in tasks},
    }


def audit(rows):
    return {
        "n_raw": len(rows),
        "zero_reply_rows": sum(not r["llm_calls"] for r in rows),
        "recorded_cost_all": round(sum(r["cost_usd"] for r in rows), 5),
        "raw_by_task": dict(Counter(r["task_id"] for r in rows)),
        "outside_showcase_models": sum(r["model"] not in MODELS for r in rows),
        "strict": compare(rows),
        "all_responding": compare(rows, False),
    }


if __name__ == "__main__":
    print(
        json.dumps(
            audit([json.loads(line) for line in Path("results/matrix_v2_final.jsonl").read_text().splitlines()]),
            indent=2,
            sort_keys=True,
        )
    )
