"""Verify and summarize the matched callback study and the frozen-opening replays."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
import re
from statistics import mean, median

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from embodied.timing_design import (
    ARCHIVED_CODE_CHARS,
    CALLBACK_CALLS_PER_BOT,
    MODEL,
    callback_schedule,
    pause_plan,
    pause_start_s,
    replay_plan,
)


# Per-million-token prices used to create the archived ledgers.
STUDY_PRICES = {"gpt-6.1-terra": (0.40, 1.60), "gpt-6.2-sol": (1.50, 6.00)}


def read_rows(path: Path, key: str, total: int, allow_partial: bool = False) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    indices = [r[key] for r in rows]
    if not rows or len(indices) != len(set(indices)):
        raise ValueError(f"Empty file or duplicate {key} in {path}")
    expected = set(range(total))
    if not set(indices) <= expected or (not allow_partial and set(indices) != expected):
        raise ValueError(f"Expected {total} scheduled matches in {path}, got {len(indices)}")
    if len({r["source_commit"] for r in rows}) != 1 or len({r["world_seed"] for r in rows}) != 1:
        raise ValueError("Mixed source revisions or Minecraft seeds in a cohort")
    return sorted(rows, key=lambda r: r[key])


def points(winner: str, side: str) -> float:
    if winner not in ("red", "blue", "draw"):
        raise ValueError(f"Unexpected winner {winner}")
    return 0.5 if winner == "draw" else float(side == winner)


def counts(scores: list[float]) -> dict:
    return {"wins": scores.count(1), "draws": scores.count(0.5), "losses": scores.count(0)}


def paired_summary(pairs: dict[int, list[float]]) -> dict:
    full = [mean(v) for v in pairs.values() if len(v) == 2]
    if not full:
        return {"complete_pairs": 0}
    x = np.array(full)
    rng = np.random.default_rng(597)
    boot = rng.choice(x, (20000, len(x)), replace=True).mean(axis=1)
    # The within-block allocation has two orientations under the sharp null.
    observed = abs(float((x - 0.5).sum()))
    exceed = sum(
        abs(float(np.dot(sign, x - 0.5))) >= observed - 1e-12 for sign in itertools.product((-1, 1), repeat=len(x))
    )
    return {
        "complete_pairs": len(x),
        "mean_points": float(x.mean()),
        "pair_bootstrap_95": np.quantile(boot, [0.025, 0.975]).tolist(),
        "randomization_p": exceed / 2 ** len(x),
    }


def verify_endpoint(row: dict) -> None:
    endpoint = row["endpoint"]
    limit = 120 if row["task_id"] == "mini_bedwars" else 130
    if (
        endpoint["reason"] not in ("deadline", "objective")
        or not 0 <= endpoint["poll_start_s"] <= endpoint["last_poll_s"]
    ):
        raise ValueError("Invalid endpoint reason or poll order")
    expected_s = limit if endpoint["reason"] == "deadline" else endpoint["last_poll_s"]
    if (
        abs(expected_s - row["duration_s"]) > 0.051
        or abs((row["endpoint_ms"] - row["clock_origin_ms"]) / 1000 - expected_s) > 0.002
    ):
        raise ValueError("Elapsed time and telemetry cutoff disagree")
    if not 0 <= endpoint["last_poll_s"] <= limit or row["duration_s"] > limit:
        raise ValueError("Endpoint beyond wall-clock limit")
    if endpoint["reason"] == "deadline" and row["duration_s"] != limit:
        raise ValueError("Deadline time mismatch")
    m = row["metrics"]
    if row["task_id"] == "mini_bedwars":

        def key(side, other):
            return (m[side + "_bed_intact"], m[side + "_alive"], m[other + "_deaths"])

        red, blue = key("red", "blue"), key("blue", "red")
        expected_hud = {"RedBed": int(m["red_bed_intact"]), "BlueBed": int(m["blue_bed_intact"]),
                        "RedAlive": m["red_alive"], "BlueAlive": m["blue_alive"]}
        if endpoint["reason"] == "objective":
            red_elim = not m["red_bed_intact"] and m["red_alive"] == 0
            blue_elim = not m["blue_bed_intact"] and m["blue_alive"] == 0
            if not red_elim and not blue_elim:
                raise ValueError("Missing elimination")
            red, blue = int(blue_elim), int(red_elim and not blue_elim)
    else:
        red, blue = m["red_hits"], m["blue_hits"]
        expected_hud = {"RedHits": red, "BlueHits": blue, "WinAt": m["win_threshold"]}
        if endpoint["reason"] == "objective" and max(red, blue) < m["win_threshold"]:
            raise ValueError("Missing breach")
        if red == blue and endpoint["reason"] == "objective":
            red += 1  # The arena gives red precedence for simultaneous equal breaches.
    if endpoint["hud"] != expected_hud:
        raise ValueError("Endpoint HUD disagrees with outcome metrics")
    expected = "red" if red > blue else "blue" if blue > red else "draw"
    if row["winner"] != expected:
        raise ValueError(f"Stored winner {row['winner']} disagrees with snapshot {expected}")


def window_counts(row: dict, live: str) -> dict[str, Counter]:
    totals = {"live": Counter(), "wait": Counter()}
    bots = {f"{side}_{i}" for side in ("red", "blue") for i in range(1, 4)}
    if set(row["inference_windows"]) != bots:
        raise ValueError("Expected window logs for all six bots")
    for bid, windows in row["inference_windows"].items():
        arm = "live" if bid.split("_")[0] == live else "wait"
        count = totals[arm]
        previous = row["clock_origin_ms"] - 1
        for turn, w in enumerate(windows, 1):
            start, end = w["start_ms"], w["end_ms"]
            if (
                w["turn"] != turn
                or start < previous
                or (end is not None and end < start)
                or w["pause"] != (arm == "wait")
            ):
                raise ValueError("Invalid sequence or assignment of timing windows")
            previous = end if end is not None else float("inf")
            end = min(row["endpoint_ms"], end if end is not None else row["endpoint_ms"])
            count["recorded_windows"] += 1
            if end < start:
                continue
            events = Counter(name for t, name in w["events"] if start <= t <= end)
            if (arm == "wait" and events["tick_started"]) or (arm == "live" and events["tick_skipped"]):
                raise ValueError("Callback dispatch violates assignment")
            count.update(events)
            count["windows"] += 1
            count["eligible_windows"] += int(events["tick_started"] + events["tick_skipped"] > 0)
            count["window_bot_ms"] += end - start
    return totals


def endpoint_quality(rows):
    def spread(row):
        ticks = list(row["endpoint"]["bot_world_ticks"].values())
        if len(ticks) != 6 or any(t is None for t in ticks):
            raise ValueError("Missing endpoint game clock")
        return max(ticks) - min(ticks)

    return {
        "max_sample_lag_s": max(r["endpoint"]["sample_lag_s"] for r in rows),
        "max_snapshot_sweep_s": round(
            max(r["endpoint"]["last_poll_s"] - r["endpoint"]["poll_start_s"] for r in rows), 3
        ),
        "max_client_clock_spread_ticks": max(map(spread, rows)),
    }


def callback_metrics(rows: list[dict], model: str = MODEL) -> dict:
    pairs = defaultdict(lambda: defaultdict(list))
    outcomes = defaultdict(list)
    reasons = defaultdict(Counter)
    by_reason = defaultdict(lambda: defaultdict(list))
    openings = defaultdict(list)
    first_team = defaultdict(list)
    first_by_arm = defaultdict(lambda: defaultdict(list))
    teams = defaultdict(Counter)
    program_types = defaultdict(Counter)
    audit = Counter()
    window_gaps = []
    assignment = callback_schedule()
    for row in rows:
        task, pair, live = assignment[row["study_index"]]
        if row["assignment"] != [task, pair, live] or row["task_id"] != task:
            raise ValueError("Study allocation mismatch")
        if (
            row[live + "_harness"] != "TICK_LIVE"
            or row[("red" if live == "blue" else "blue") + "_harness"] != "TICK_WAIT"
            or set(row["prompt_sha256"]) != {"red", "blue"}
            or len(set(row["prompt_sha256"].values())) != 1
            or (row["red_model"], row["blue_model"], row["bots_per_team"], row["max_calls_per_bot"])
            != (model, model, 3, CALLBACK_CALLS_PER_BOT)
            or row["telemetry_errors"]
        ):
            raise ValueError("Treatment or telemetry mismatch")
        verify_endpoint(row)
        score = points(row["winner"], live)
        outcomes[task].append(score)
        pairs[task][pair].append(score)
        reasons[task][row["endpoint"]["reason"]] += 1
        by_reason[task][row["endpoint"]["reason"]].append(score)
        dispatch = window_counts(row, live)
        first = {}
        for bid, logs in row["bot_logs"].items():
            revisions = row["policy_histories"].get(bid, [])
            # Count each bot once per interface. An archived spelling is evidence
            # about the authored program; the bridge measures actual dispatch.
            interfaces = {
                name
                for revision in revisions
                for name in re.findall(r"\bruntime\s*\.\s*(setTick|setTask)\s*\(", revision["code"])
            }
            archive = program_types[task]
            archive["scheduled_bots"] += 1
            archive["bots_with_archive"] += bool(revisions)
            archive["mentions_tick_call"] += "setTick" in interfaces
            archive["mentions_task_call"] += "setTask" in interfaces
            times = [t["elapsed_s"] for t in logs if t["ok"] and t["elapsed_s"] <= row["duration_s"]]
            if times:
                side = bid.split("_")[0]
                first[side] = min(first.get(side, float("inf")), times[0])
                openings[task].append(times[0])
        if len(first) == 2 and first["red"] != first["blue"]:
            first_side = min(first, key=first.get)
            first_team[task].append(points(row["winner"], first_side))
            first_by_arm[task]["live_first" if first_side == live else "wait_first"].append(score)
        for side, ledger in row["usage"].items():
            arm = "live" if side == live else "wait"
            totals = teams[(task, arm)]
            if ledger["issued"] != sum(ledger[k] for k in ("returned", "errors", "unresolved")):
                raise ValueError("Usage ledger does not reconcile")
            input_price, output_price = STUDY_PRICES[model]
            estimated = (ledger["input_tokens"] * input_price + ledger["output_tokens"] * output_price) / 1_000_000
            if abs(ledger["estimated_usd"] - estimated) > 0.00000051:
                raise ValueError("Archived token usage disagrees with its estimated cost")
            known = dispatch[arm]["recorded_windows"]
            if not known <= ledger["issued"] <= 3 * row["max_calls_per_bot"] or any(
                len(w) > row["max_calls_per_bot"]
                for bid, w in row["inference_windows"].items()
                if bid.startswith(side + "_")
            ):
                raise ValueError("Request limit or window ledger is inconsistent")
            # Early archives collected windows near the endpoint and usage after worker joins.
            # A later-starting request may appear only in the second snapshot.
            if ledger["issued"] != known:
                window_gaps.append({"study_index": row["study_index"], "side": side, "arm": arm,
                                     "issued": ledger["issued"], "archived_windows": known})
            totals["issued_without_archived_window"] += ledger["issued"] - known
            totals.update(dispatch[arm])
            for k in ("issued", "returned", "errors", "unresolved", "input_tokens", "output_tokens", "estimated_usd"):
                totals[k] += ledger[k]
        audit["logged_bot_turns"] += sum(map(len, row["bot_logs"].values()))
        for revisions in row["policy_histories"].values():
            for revision in revisions:
                code = revision["code"]
                audit["archived_revisions"] += 1
                audit["at_archive_character_limit"] += int(len(code) == ARCHIVED_CODE_CHARS)
                audit["mentions_scoreboard_or_condition"] += int(
                    re.search(r"scoreboard|sidebar|TICK_(?:WAIT|LIVE)", code, re.IGNORECASE) is not None
                )
    result = {}
    for task, scores in outcomes.items():
        arms = {arm: dict(teams[task, arm]) for arm in ("live", "wait")}
        result[task] = {
            "n": len(scores),
            **counts(scores),
            **paired_summary(pairs[task]),
            "endings": dict(reasons[task]),
            "outcomes_by_ending": {k: counts(v) for k, v in by_reason[task].items()},
            "block_points": {str(k): v for k, v in sorted(pairs[task].items())},
            "first_successful_install_median_s": median(openings[task]) if openings[task] else None,
            "bots_with_successful_install": len(openings[task]),
            "archived_program_interfaces": dict(program_types[task]),
            "earlier_first_team_install": counts(first_team[task]),
            "live_outcomes_by_first_team_install": {k: counts(v) for k, v in first_by_arm[task].items()},
            "endpoint_quality": endpoint_quality([r for r in rows if r["task_id"] == task]),
            "arms": arms,
        }
    return {"model": model, "arenas": result, "audit": dict(audit), "request_window_gaps": window_gaps}


def replay_metrics(rows: list[dict], periodic=False) -> dict:
    plan = pause_plan() if periodic else replay_plan()
    early = []
    ties = Counter()
    detail = defaultdict(lambda: defaultdict(list))
    issues = []
    gaps = []
    points_by_side = defaultdict(list)
    timings = []
    max_timing_error = 0
    activity = {"live": Counter(), "wait": Counter()}
    endings = defaultdict(list)
    for row in rows:
        harness, red, blue, rep, lead = plan[row["replay_index"]]
        if row["replay_assignment"] != [harness, red[0], blue[0], rep, lead]:
            raise ValueError("Replay source or start order mismatch")
        if (
            row.get("replay_mode", "opening") != ("periodic" if periodic else "opening")
            or row.get("window_errors")
            or row["telemetry_errors"]
        ):
            raise ValueError("Replay mode or timing telemetry mismatch")
        if any(u["issued"] for u in row["usage"].values()):
            raise ValueError("Replay issued model requests")
        for bid, code in {**red[1], **blue[1]}.items():
            install = row["installs"].get(bid)
            if install is None or not install["ok"]:
                issues.append([row["replay_index"], bid, install and install.get("error")])
            if install and install["sha256"] != hashlib.sha256(code.encode()).hexdigest():
                raise ValueError("Replayed code does not match archived opening")
            if install:
                timings.append(install["returned_s"] - install["requested_s"])
        verify_endpoint(row)
        matchup = f"{red[0]} vs {blue[0]}"
        detail[matchup][lead].append(row["winner"])
        if periodic:
            dispatch = window_counts(row, lead)
            for arm, totals in dispatch.items():
                activity[arm].update(totals)
            for windows in row["inference_windows"].values():
                for w in windows:
                    nominal = pause_start_s(w["turn"])
                    observed = (w["start_ms"] - row["clock_origin_ms"]) / 1000
                    max_timing_error = max(max_timing_error, abs(observed - nominal))
        if lead == "simultaneous":
            ties[row["winner"]] += 1
        else:
            score = points(row["winner"], lead)
            early.append(score)
            endings[row["endpoint"]["reason"]].append(score)
            points_by_side[lead].append(score)
            starts = {
                side: [v["requested_s"] for k, v in row["installs"].items() if k.startswith(side)]
                for side in ("red", "blue")
            }
            late = "blue" if lead == "red" else "red"
            if starts[late] and starts[lead]:
                gaps.append(mean(starts[late]) - mean(starts[lead]))
    return {
        "n": len(rows),
        ("callbacks_live" if periodic else "staggered"): counts(early),
        "simultaneous": dict(ties),
        ("by_live_side" if periodic else "by_early_side"): {s: counts(v) for s, v in points_by_side.items()},
        "outcomes_by_ending": {k: counts(v) for k, v in endings.items()},
        "endpoint_quality": endpoint_quality(rows),
        "matchups": dict(detail),
        "install_issues": issues,
        "team_dispatch_gap_range_s": [min(gaps), max(gaps)] if gaps else [],
        "longest_install_response_s": round(max(timings), 3) if timings else None,
        **({"window_counts": activity, "max_window_start_error_s": round(max_timing_error, 3)} if periodic else {}),
    }


def outcome_figure(
    callback: dict, replay: dict, periodic: dict | None, out: Path, replication: dict | None = None
) -> None:
    """Each game gets one equal-width mark, regardless of its duration."""
    from matplotlib.patches import Patch

    cal = callback["arenas"]
    series = [
        ("BedWars · Terra", "Callbacks live during requests", cal.get("mini_bedwars", {})),
        ("Cannon duel · Terra", "Callbacks live during requests", cal.get("tnt_cannon_duel", {})),
        ("BedWars", "First programs released 12 s earlier", replay["staggered"]),
    ]
    if replication:
        sol = replication["arenas"]
        series[1:1] = [("BedWars · Sol", "Callbacks live during requests", sol["mini_bedwars"])]
        series[3:3] = [("Cannon duel · Sol", "Callbacks live during requests", sol["tnt_cannon_duel"])]
    if periodic:
        series.append(("BedWars", "Callbacks live during scripted pauses", periodic["callbacks_live"]))
    colors = {"wins": "#00766c", "draws": "#aeb8b4", "losses": "#ac4a31"}
    fig, ax = plt.subplots(figsize=(10.4, 1.23 + 0.72 * len(series)))
    for y, (game, condition, rec) in enumerate(reversed(series)):
        ax.text(-0.45, y + 0.12, game, ha="right", va="center", fontsize=12, weight="bold", color="#172e2a")
        ax.text(-0.45, y - 0.15, condition, ha="right", va="center", fontsize=9, color="#46534e")
        left = 0
        for key, color in colors.items():
            for _ in range(rec.get(key, 0)):
                ax.barh(y, 0.89, height=0.46, left=left, color=color)
                left += 1
        ax.text(
            left + 0.18,
            y,
            f"{rec.get('wins', 0)} / {rec.get('draws', 0)} / {rec.get('losses', 0)}",
            va="center",
            fontsize=11,
        )
    ax.set(xlim=(-8.15, 19.1), ylim=(-0.65, len(series) - 0.25))
    ax.axis("off")
    ax.legend(
        handles=[Patch(facecolor=c, label=k.capitalize()) for k, c in colors.items()],
        loc="upper center",
        ncol=3,
        bbox_to_anchor=(0.63, 1.12),
        frameon=False,
        fontsize=10,
    )
    fig.subplots_adjust(left=0.01, right=0.99, top=0.86, bottom=0.04)
    fig.savefig(out, dpi=185, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)


def fixed_program_figure(replay: dict, periodic: dict, out: Path) -> None:
    from matplotlib.patches import FancyBboxPatch

    fig, ax = plt.subplots(figsize=(10.2, 4.1))
    ax.set(xlim=(-2.45, 5.0), ylim=(-0.65, 4.45))
    ax.axis("off")
    opts = [
        ("Red first", "red"),
        ("Together", "simultaneous"),
        ("Blue first", "blue"),
        ("Red live", "red"),
        ("Blue live", "blue"),
    ]
    for x, (label, _) in enumerate(opts):
        ax.text(x + 0.4, 3.78, label, ha="center", va="center", fontsize=11)
    ax.text(1.40, 4.27, "Opening release", ha="center", weight="bold", fontsize=13)
    ax.text(3.90, 4.27, "Periodic callback pauses", ha="center", weight="bold", fontsize=13)
    ax.plot([-0.03, 2.83], [4.02, 4.02], color="#adc0b9", lw=1)
    ax.plot([2.97, 4.84], [4.02, 4.02], color="#adc0b9", lw=1)
    for y, key in enumerate(sorted(replay["matchups"], reverse=True)):
        red, blue = key.split(" vs ")
        mode = "Policy only" if "exp4_" in red else "Board + policy"
        ax.text(-0.09, y + 0.11, mode, ha="right", va="center", fontsize=12, weight="bold")
        ax.text(
            -0.09,
            y - 0.15,
            f"red row {red.split(':')[1]}, blue row {blue.split(':')[1]}",
            ha="right",
            va="center",
            fontsize=9,
        )
        for x, (_, condition) in enumerate(opts):
            source = replay if x < 3 else periodic
            winners = source["matchups"][key][condition]
            for k, winner in enumerate(sorted(winners, key=("red", "draw", "blue").index)):
                color = {"red": "#a34031", "blue": "#356780", "draw": "#7a847f"}[winner]
                px = x + 0.04 + 0.39 * k
                ax.add_patch(
                    FancyBboxPatch(
                        (px, y - 0.18),
                        0.32,
                        0.36,
                        boxstyle="round,pad=0.028,rounding_size=0.07",
                        facecolor=color,
                        edgecolor="none",
                    )
                )
                ax.text(
                    px + 0.16, y, winner[0].upper(), ha="center", va="center", color="white", weight="bold", fontsize=11
                )
    fig.tight_layout(pad=0.3)
    fig.savefig(out, dpi=185, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--callbacks", type=Path, default=Path("results/exp7_callback_study.jsonl"))
    p.add_argument("--replays", type=Path, default=Path("results/exp8_opening_replay.jsonl"))
    p.add_argument("--summary", type=Path)
    p.add_argument("--figure", type=Path)
    p.add_argument("--matchup-figure", type=Path)
    p.add_argument("--periodic", type=Path)
    p.add_argument("--replication", type=Path, help="Full Sol replication")
    p.add_argument("--allow-partial", action="store_true", help="Accept an explicitly unfinished cohort")
    args = p.parse_args()
    ca = callback_metrics(read_rows(args.callbacks, "study_index", 24, args.allow_partial))
    re = replay_metrics(read_rows(args.replays, "replay_index", 24, args.allow_partial))
    result = {"callbacks": ca, "replays": re}
    if args.replication:
        result["replication"] = callback_metrics(
            read_rows(args.replication, "study_index", 24, args.allow_partial), "gpt-6.2-sol"
        )
    if args.periodic:
        result["periodic"] = replay_metrics(
            read_rows(args.periodic, "replay_index", 16, args.allow_partial), periodic=True
        )
    output = json.dumps(result, indent=2)
    if args.summary:
        args.summary.write_text(output + "\n")
    else:
        print(output)
    if args.figure:
        outcome_figure(ca, re, result.get("periodic"), args.figure, result.get("replication"))
    if args.matchup_figure:
        if "periodic" not in result or args.allow_partial:
            p.error("The matchup figure needs both complete replay studies")
        fixed_program_figure(re, result["periodic"], args.matchup_figure)


if __name__ == "__main__":
    main()
