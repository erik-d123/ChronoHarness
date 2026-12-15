"""Score the crossed release and callback assignments on independently selected rosters."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from embodied.analyze_callbacks import counts, endpoint_quality, points, read_rows, verify_endpoint, window_counts
from embodied.timing_design import HEAD_START_S, crossover_plan, pause_start_s


def analyze(records, plan):
    groups = defaultdict(list)
    matchups = defaultdict(dict)
    install_issues = []
    windows = {"live": Counter(), "wait": Counter()}
    timings = []
    codes = set()
    reasons = defaultdict(Counter)
    gate_starts = []
    for row in records:
        harness, red, blue, rep, early, live = plan[row["replay_index"]]
        if (row["replay_assignment"] != [harness, red[0], blue[0], rep, early]
                or row["continuously_live"] != live or row["replay_mode"] != "crossover"
                or row["first_pause_s"] != pause_start_s(1, head_start=True) or sum(v["issued"] for v in row["usage"].values())
                or row["telemetry_errors"] or row["window_errors"]):
            raise ValueError("Assignment, recording or frozen-code invocation mismatch")
        verify_endpoint(row)
        teams = {**red[1], **blue[1]}
        for bid, code in teams.items():
            digest = hashlib.sha256(code.encode()).hexdigest()
            codes.add(digest)
            inst = row["installs"].get(bid)
            if inst and inst["sha256"] != digest:
                raise ValueError("Replayed program differs from archive")
            if not inst or not inst["ok"]:
                install_issues.append([row["replay_index"], bid, inst and inst.get("error")])
            if inst:
                expected_s = 0 if bid.startswith(early + "_") else HEAD_START_S
                timings.append(abs(inst["requested_s"] - expected_s))
        dispatch = window_counts(row, live)
        for arm, totals in dispatch.items():
            windows[arm].update(totals)
        for seq in row["inference_windows"].values():
            for w in seq:
                onset = (w["start_ms"] - row["clock_origin_ms"]) / 1000
                gate_starts.append(abs(onset - pause_start_s(w["turn"], head_start=True)))
        label = "early_also_live" if early == live else "late_team_live"
        groups[label].append(points(row["winner"], early))
        reasons[label][row["endpoint"]["reason"]] += 1
        matchups[f"{red[0]} vs {blue[0]}"][f"{early}_early_{live}_live"] = row["winner"]
    if any(len(v) != 4 for v in matchups.values()):
        raise ValueError("Missing crossover assignment")
    paired = Counter()
    for cells in matchups.values():
        for early, opponent in (("red", "blue"), ("blue", "red")):
            both = points(cells[f"{early}_early_{early}_live"], early)
            split = points(cells[f"{early}_early_{opponent}_live"], early)
            paired["better_aligned" if both > split else "better_opposed" if split > both else "same"] += 1
    return {
        "paired_early_side": dict(paired), "matches": len(records), "unique_programs": len(codes), "matchups": dict(matchups),
        "head_start_team": {k: {**counts(v), "mean_points": mean(v)} for k, v in groups.items()},
        "ending_reasons": {k: dict(v) for k, v in reasons.items()}, "install_issues": install_issues,
        "exposure": {k: dict(v) for k, v in windows.items()},
        "max_release_error_s": max(timings, default=None), "max_gate_start_error_s": max(gate_starts, default=None),
        "endpoint_quality": endpoint_quality(records),
        "early_points_difference_aligned_minus_opposed": mean(groups["early_also_live"]) - mean(groups["late_team_live"]),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=Path("results/exp7_callback_study.jsonl"))
    p.add_argument("--data", type=Path, default=Path("results/exp13_timing_crossover.jsonl"))
    p.add_argument("--summary", type=Path, required=True)
    args = p.parse_args()
    plan = crossover_plan(args.source)
    result = analyze(read_rows(args.data, "replay_index", len(plan)), plan)
    args.summary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
