"""Decompose fast-flash lever accuracy into cue delivery, sampling and choice."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

import matplotlib.pyplot as plt
import numpy as np

from embodied.signal_design import SAMPLING_CONDITIONS, SAMPLING_SEED, WIDTHS_MS, expected_answer, lever_side, sampling_design

# reported with the three polling rates first and block updates last
CONDITIONS = SAMPLING_CONDITIONS[1:] + SAMPLING_CONDITIONS[:1]


def analyze(rows, policies, seed=SAMPLING_SEED):
    design = list(sampling_design(seed))
    hashes = {p["policy_id"]: hashlib.sha256(p["code"].encode()).hexdigest() for p in policies}
    groups = defaultdict(list)
    cells = defaultdict(Counter)
    lanes = defaultdict(Counter)
    programs = defaultdict(lambda: defaultdict(Counter))
    observed_widths = defaultdict(list)
    intervals = defaultdict(list)
    transports = Counter()
    sample_check = Counter()
    short_misses = []
    for r in rows:
        group = (r["policy_id"], r["stimulus_index"])
        groups[group].append(r["lane"])
        trial = design[r["stimulus_index"]]
        arm, width, truth = r["condition"], r["target_width_ms"], r["cues"][0]
        if (trial.conditions[r["lane"]], trial.width_ms, trial.cues, trial.offset_ms, seed) != (
            arm, width, (truth,), r["onset_offset_ms"], r["seed"]
        ) or r["code_sha256"] != hashes[group[0]]:
            raise ValueError("Assignment or policy hash mismatch")
        answer = expected_answer("flash", [truth])
        choice = r["scoreboard_choice"]
        physical = lever_side(choice)
        correct = int(physical == answer)
        if r["expected"] != answer or int(r["correct"]) != correct or r["scoreboard_correct"] != correct:
            raise ValueError("Physical lever ground truth mismatch")
        if (bool(choice & 1), bool(choice & 2)) != (r["lever_left_powered"], r["lever_right_powered"]):
            raise ValueError("Lever flags disagree")
        if not r["lever_reset_before_wait"] or r["scheduled_changes"] != [truth, "GRAY"]:
            raise ValueError("Invalid reset or command schedule")
        events = r["client_transitions_ms"]
        samples = r["client_samples_ms"]
        if [v for _, v in events] != r["received_changes"]:
            raise ValueError("Network event trace disagrees")
        if any(b[0] < a[0] for trace in (events, samples) for a, b in zip(trace, trace[1:])):
            raise ValueError("Client reads out of order")
        exposed = any(value == truth for _, value in events)
        if arm == "live":
            wait_colors = [v for _, v in events]
            if samples:
                raise ValueError("Event arm unexpectedly polled")
        else:
            wait_colors = []
            previous = "GRAY"
            for _, value in samples:
                if value and value != previous:
                    wait_colors.append(value)
                    previous = value
            intervals[arm].extend(b[0] - a[0] for a, b in zip(samples, samples[1:]))
        visible = truth in wait_colors or r["go_obs"]["signal"] == truth
        if [o["signal"] for o in r["policy_inputs"] if o["phase"] == "WAIT"] != wait_colors:
            raise ValueError("Policy observation stream disagrees with client measurements")
        if (r["policy_inputs"][-1] != r["go_obs"] or r["go_obs"]["history"]
                or sum(o["phase"] == "GO" for o in r["policy_inputs"]) != 1):
            raise ValueError("Unexpected GO contract")
        if [v for _, v in events] == [truth, "GRAY"]:
            onset, offset = events[0][0], events[1][0]
            if arm == "live":
                observed_widths[width].append(offset - onset)
            else:
                for t, color in samples:
                    correct_cache = (onset <= t < offset) == (color == truth)
                    sample_check["agreement" if correct_cache else "disagreement"] += 1
                if width == 50 and arm == "poll20" and not visible:
                    before = max((t for t, _ in samples if t < onset), default=None)
                    after = min((t for t, _ in samples if t >= offset), default=None)
                    short_misses.append({"trial_id": r["trial_id"], "lane": r["lane"],
                                         "delivered_width_ms": round(offset - onset, 3),
                                         "bracketing_read_gap_ms": round(after - before, 3)
                                         if after is not None and before is not None else None})
        if not exposed:
            transports[f"missing_{arm}"] += 1
        values = {
            "trials": 1, "client_received_color": int(exposed), "full_trace": int(r["received_changes"] == [truth, "GRAY"]),
            "saw_color": int(visible), "correct": correct, "correct_when_seen": correct * int(visible),
            "correct_when_missed": correct * int(not visible), "go": int(r["go_delivered"]),
            "physical_faults": int(physical != r["requested_action"] or bool(r["dispatch_error"])),
            "policy_errors": int(bool(r["policy_errors"])), "abstained": int(physical is None),
        }
        cells[width, arm].update(values)
        lanes[width, arm][str(r["lane"])] += 1
        programs[group[0]][f"{width}_{arm}"].update(values)
    expected_groups = {(p, i) for p in hashes for i in range(len(design))}
    if groups.keys() != expected_groups or any(sorted(v) != [0, 1, 2, 3] for v in groups.values()):
        raise ValueError("Incomplete physical trial groups")
    return {
        "groups": len(groups), "decisions": len(rows), "programs": len(hashes),
        "cells": {str(w): {a: dict(cells[w, a]) for a in CONDITIONS} for w in WIDTHS_MS},
        "lane_counts_per_cell": {str(w): {a: dict(lanes[w, a]) for a in CONDITIONS} for w in WIDTHS_MS},
        "median_delivered_pulse_ms_event_lane": {str(w): round(median(v), 2) for w, v in observed_widths.items()},
        "median_poll_interval_ms": {a: round(median(v), 2) for a, v in intervals.items()},
        "unreceived_color_by_arm": dict(transports),
        "read_color_vs_client_event_interval": dict(sample_check),
        "short_flashes_missed_at_20_hz": short_misses,
        "per_program": {p: dict(v) for p, v in programs.items()},
    }


def figure(summary, path):
    data = summary["cells"]
    colors = ("#b35a3b", "#298979", "#366182", "#272e34")
    labels = ("5 Hz", "10 Hz", "20 Hz", "Block updates")
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(10, 4), sharey=True, layout="constrained")
    for panel, key, title in ((ax, "saw_color", "Controller received the color"), (bx, "correct", "Pulled the correct lever")):
        for i, arm in enumerate(CONDITIONS):
            y = [100 * data[str(w)][arm][key] / data[str(w)][arm]["trials"] for w in WIDTHS_MS]
            panel.bar(np.arange(3) + (i - 1.5) * .19, y, .17, color=colors[i], label=labels[i], zorder=3)
        panel.set_xticks(np.arange(3), [f"{w} ms" for w in WIDTHS_MS])
        panel.set_xlabel("Target flash width")
        panel.set_title(title, loc="left", fontsize=13, weight="bold")
        panel.spines[["top", "right", "left"]].set_visible(False)
        panel.grid(axis="y", alpha=.2)
        panel.set_ylim(0, 106)
    ax.set_ylabel("% of 96 matched flashes per cell")
    fig.legend(*ax.get_legend_handles_labels(), ncol=4, loc="outside lower center", frameon=False)
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=Path("results/exp12_signal_sampling.jsonl"))
    cli.add_argument("--policies", type=Path, default=Path("results/exp11_signal_policies.jsonl"))
    cli.add_argument("--summary", required=True, type=Path)
    cli.add_argument("--figure", required=True, type=Path)
    args = cli.parse_args()
    def read(p):
        return [json.loads(s) for s in p.read_text().splitlines() if s.strip()]

    summary = analyze(read(args.data), read(args.policies))
    args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    figure(summary, args.figure)


if __name__ == "__main__":
    main()
