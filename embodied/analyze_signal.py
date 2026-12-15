"""Score signal relay from physical switches and group indistinguishable public inputs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from matplotlib import pyplot as plt

from embodied.signal_design import COLORS, CONDITIONS, MODELS, RULES, cases

# Analytic accuracy under the balanced generator. Unknown colors or the first of two
# unknown pulses are equiprobable after conditioning on the remaining observation.
CEILINGS = {
    "sticky": (1, 1, 1, 1),
    "flash": (1, 0.5, 1, 1),
    "pair": (1, 0.5, 0.5, 1),
}


def load(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]


def audit(row, code_sha):
    cues = row["cues"]
    rule, cond = row["rule"], row["condition"]
    if rule not in RULES or cond not in CONDITIONS or any(c not in COLORS for c in cues):
        raise ValueError("Unknown stimulus or runtime condition")
    if len(cues) != (2 if rule == "pair" else 1):
        raise ValueError("Incorrect number of cues for rule")
    # Recomputed here on purpose so the audit does not share code with the live scorer
    left = cues[0] == cues[1] if rule == "pair" else cues[0] == "RED"
    answer = "LEFT" if left else "RIGHT"
    if row["expected"] != answer or row["code_sha256"] != code_sha:
        raise ValueError("Incorrect stimulus target or program hash")
    choice = int(row["lever_left_powered"]) + 2 * int(row["lever_right_powered"])
    action = {0: None, 1: "LEFT", 2: "RIGHT", 3: None}[choice]
    ok = action == answer
    if (row["scoreboard_choice"], row["scoreboard_correct"], row["action"], row["correct"]) != (
        choice,
        int(ok),
        action,
        ok,
    ):
        raise ValueError("Stored correctness does not match Minecraft scoreboard")
    changes = cues if rule == "sticky" else [v for c in cues for v in (c, "GRAY")]
    depth = {"live": 0, "latest": 0, "buffer2": 2, "buffer4": 4}[cond]
    go = {"rule": rule, "phase": "GO", "signal": changes[-1], "history": changes[-depth:] if depth else []}
    expected_inputs = (
        [{"rule": rule, "phase": "WAIT", "signal": c, "history": []} for c in changes] if cond == "live" else []
    ) + [go]
    if (
        not row["valid"]
        or not row["lever_reset_before_wait"]
        or row["received_changes"] != changes
        or row["go_obs"] != go
        or row["policy_inputs"] != expected_inputs
        or row["wait_calls"] != len(expected_inputs) - 1
        or not row["go_delivered"]
        or choice == 3
        or action != row["requested_action"]
    ):
        raise ValueError(f"Unverified physical delivery or public input in {row['trial_id']}, {cond}")
    return answer, ok


def analyze(rows, policies, blocks=2):
    programs = {p["policy_id"]: p for p in policies}
    if len(programs) != 6 or len(policies) != 6 or Counter(p["model"] for p in policies) != {m: 3 for m in MODELS}:
        raise ValueError("Expected three archived first-draw programs per model")
    if len({p["prompt_sha256"] for p in policies}) != 1:
        raise ValueError("Programs must share the same authoring prompt")
    for p in programs.values():
        if hashlib.sha256(p["code"].encode()).hexdigest() != p["code_sha256"]:
            raise ValueError("Program source does not match its digest")
    assigned = {
        (pid, b, r, c, arm)
        for pid in programs
        for b in range(blocks)
        for r, c in cases()
        for arm in CONDITIONS
    }
    seen = set()
    outcomes = defaultdict(Counter)
    classes = defaultdict(Counter)
    per_policy = defaultdict(Counter)
    trials = defaultdict(list)
    for r in rows:
        pid, rule, cond = r["policy_id"], r["rule"], r["condition"]
        key = (pid, r["block"], rule, tuple(r["cues"]), cond)
        if key in seen or key not in assigned:
            raise ValueError(f"Unexpected or duplicate cell {key}")
        seen.add(key)
        answer, ok = audit(r, programs[pid]["code_sha256"])
        info = outcomes[rule, cond]
        info["attempts"] += 1
        info["correct"] += int(ok)
        info["abstained"] += int(r["abstained"])
        info["policy_error_rows"] += int(bool(r["policy_errors"]))
        info["wrong_switch"] += int(r["action"] is not None and not ok)
        public = json.dumps(r["policy_inputs"], sort_keys=True)
        classes[pid, r["block"], rule, cond, public][answer] += 1
        per_policy[pid]["correct"] += int(ok)
        per_policy[pid]["attempts"] += 1
        trials[r["trial_id"]].append(r)
    if seen != assigned:
        raise ValueError(f"Expected {len(assigned)} lane decisions, got {len(seen)}")
    for group in trials.values():
        if (
            len(group) != 4
            or {r["lane"] for r in group} != set(range(4))
            or {r["condition"] for r in group} != set(CONDITIONS)
        ):
            raise ValueError("Missing matched condition or physical lane")
        if len({(r["policy_id"], r["block"], r["rule"], tuple(r["cues"])) for r in group}) != 1:
            raise ValueError("Different stimuli in a matched trial")
    for (_, _, rule, cond, _), labels in classes.items():
        outcomes[rule, cond]["best_identical_input_correct"] += max(labels.values())
    matrix = {rule: {cond: dict(outcomes[rule, cond]) for cond in CONDITIONS} for rule in RULES}
    if len({json.dumps(r["runtime"], sort_keys=True) for r in rows}) != 1:
        raise ValueError("Mixed source or server revisions in physical run")
    for rule, conditions in matrix.items():
        for cond, value in conditions.items():
            expected = int(CEILINGS[rule][CONDITIONS.index(cond)] * value["attempts"])
            if expected != value["best_identical_input_correct"]:
                raise ValueError("Delivered observable transcripts disagree with the design's analytic ceiling")
            value["analytic_ceiling_correct"] = expected
            value["below_ceiling"] = expected - value["correct"]
    return {
        "lane_decisions": len(rows),
        "trial_groups": len(trials),
        "blocks_per_program": blocks,
        "programs": len(policies),
        "distinct_program_hashes": len({p["code_sha256"] for p in policies}),
        "invalid_rows": sum(not r["valid"] for r in rows),
        "policy_error_rows": sum(bool(r["policy_errors"]) for r in rows),
        "max_go_timing_error_ms": round(max(abs(r["go_elapsed_s"] - r["wait_s"]) for r in rows) * 1000, 2),
        "max_decision_ms": round(max(r["decision_ms"] for r in rows), 2),
        "max_confirmation_after_go_ms": round(
            max(r["confirmed_elapsed_s"] - r["go_elapsed_s"] for r in rows) * 1000, 2
        ),
        "generation_estimated_usd": sum(p["estimated_usd"] for p in policies),
        "correct": sum(r["correct"] for r in rows),
        "public_input_ceiling_correct": sum(max(x.values()) for x in classes.values()),
        "per_policy": dict(per_policy),
        "rules": matrix,
    }


def draw(result, output):
    fig, ax = plt.subplots(figsize=(9.5, 3.3))
    ax.set(xlim=(-1.5, 4.03), ylim=(-0.15, 3.65))
    ax.axis("off")
    for j, label in enumerate(("Live events", "Latest state", "Last 2 changes", "Last 4 changes")):
        ax.text(j + 0.46, 3.38, label, ha="center", va="center", weight="bold", fontsize=11, color="#163b35")
    for i, rule in enumerate(RULES):
        y = 2.85 - i
        ax.text(
            -0.10,
            y - 0.26,
            {"sticky": "Color stays", "flash": "Color disappears", "pair": "Compare two flashes"}[rule],
            ha="right",
            va="center",
            fontsize=11,
        )
        for j, cond in enumerate(CONDITIONS):
            cell = result["rules"][rule][cond]
            v, n = cell["correct"], cell["attempts"]
            color = plt.get_cmap("BuGn")(0.15 + 0.67 * v / n)
            ax.add_patch(plt.Rectangle((j + 0.02, y - 0.65), 0.88, 0.77, facecolor=color))
            ax.text(
                j + 0.46,
                y - 0.24,
                f"{v} / {n}",
                ha="center",
                va="center",
                color="white" if v / n > 0.85 else "#0b312b",
                fontsize=14,
                weight="bold",
            )
    fig.tight_layout(pad=0.2)
    fig.savefig(output, dpi=185, bbox_inches="tight", pad_inches=0.09)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--policies", type=Path, default=Path("results/exp11_signal_policies.jsonl"))
    p.add_argument("--trials", type=Path, default=Path("results/exp11_signal_relay.jsonl"))
    p.add_argument("--summary", type=Path)
    p.add_argument("--figure", type=Path)
    a = p.parse_args()
    result = analyze(load(a.trials), load(a.policies))
    text = json.dumps(result, indent=2) + "\n"
    if a.summary:
        a.summary.write_text(text)
    else:
        print(text, end="")
    if a.figure:
        draw(result, a.figure)


if __name__ == "__main__":
    main()
