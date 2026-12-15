"""Audit observed server pace and rerun outcomes outside the concurrent-reader windows."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import median

COHORTS = {
    "terra_callbacks": ("results/exp7_callback_study.jsonl", "a"),
    "opening_replay": ("results/exp8_opening_replay.jsonl", "b"),
    "periodic_replay": ("results/exp9_periodic_replay.jsonl", "a"),
    "sol_callbacks": ("results/exp10_sol_callbacks.jsonl", "b"),
    "crossover": ("results/exp13_timing_crossover.jsonl", "c"),
}


def summarize(matches, samples):
    pairs = []
    overlapping = []
    if samples:
        # First read minus 1 s through one sampling interval + 1 s after the final good read.
        lo, hi = samples[0]["unix_ms"] - 1000, samples[-1]["unix_ms"] + 6000
        for i, r in enumerate(matches):
            # Also include setup; time since the preceding endpoint conservatively includes teardown.
            earliest = matches[i - 1]["endpoint_ms"] if i else r["clock_origin_ms"] - 60_000
            if earliest <= hi and r["endpoint_ms"] >= lo:
                overlapping.append(r.get("study_index", r.get("replay_index")))
        for r in matches:
            inside = [s for s in samples if r["clock_origin_ms"] <= s["unix_ms"] <= r["endpoint_ms"]]
            if len(inside) >= 2:
                pairs.append(((inside[-1]["unix_ms"] - inside[0]["unix_ms"]) / 1000,
                              inside[-1]["gametime_ticks"] - inside[0]["gametime_ticks"]))
    else:
        for r in matches:
            clock = r.get("server_clock") or {}
            a, b = clock.get("start"), clock.get("end")
            if a is not None and b is not None:
                pairs.append((b["monotonic_s"] - a["monotonic_s"], b["tick"] - a["tick"]))
    if any(seconds <= 0 or ticks < 0 for seconds, ticks in pairs):
        raise ValueError("Minecraft samples out of clock order")
    seconds = sum(s for s, _ in pairs)
    ticks = sum(t for _, t in pairs)
    covered = [t / s for s, t in pairs]
    return {
        "matches": len(matches),
        "measurement": "external reader within match" if samples else "referee bracketing match",
        "concurrent_reader_overlap_indices": overlapping,
        "matches_with_sample_pairs": len(covered),
        "sampled_game_seconds": round(seconds, 2),
        "total_game_seconds": round(sum((r["endpoint_ms"] - r["clock_origin_ms"]) / 1000 for r in matches), 2),
        "observed_ticks_per_second": round(ticks / seconds, 3) if seconds else None,
        "per_match_tps_range": [round(min(covered), 3), round(max(covered), 3)] if covered else [],
        "per_match_median_tps": round(median(covered), 3) if covered else None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    data = {}
    for name, (path, server) in COHORTS.items():
        rows = [json.loads(s) for s in Path(path).read_text().splitlines()]
        samples = []
        if name in ("terra_callbacks", "opening_replay"):
            with Path(f"results/local_clock_world_{server}.csv").open() as f:
                samples = [{k: int(v) for k, v in item.items()} for item in csv.DictReader(f)]
        stats = summarize(rows, samples)
        excluded = set(stats["concurrent_reader_overlap_indices"])
        if excluded:
            from embodied.analyze_callbacks import callback_metrics, replay_metrics
            clean = [r for r in rows if r.get("study_index", r.get("replay_index")) not in excluded]
            if name == "terra_callbacks":
                stats["sensitivity"] = {task: {k: outcome[k] for k in ("wins", "draws", "losses", "randomization_p")}
                                        for task, outcome in callback_metrics(clean)["arenas"].items()}
            else:
                replay = replay_metrics(clean)
                stats["sensitivity"] = {k: replay[k] for k in ("staggered", "simultaneous")}
        data[name] = stats
    a.out.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
