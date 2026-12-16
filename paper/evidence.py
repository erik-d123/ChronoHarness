"""Recompute the paper's trace graphic, timing results and the controlled Market comparison."""

import csv
import itertools
import gzip
import json
from pathlib import Path
from statistics import mean

PAPER = Path(__file__).resolve().parent
RESULTS = PAPER.parent / "results"
HARNESSES = ("Bare", "Skills", "Continuous")


def timing(summary):
    for task, label in (("mini_bedwars", "Mini BedWars"), ("tnt_cannon_duel", "Cannon Duel")):
        if task != "mini_bedwars":
            yield r"\addlinespace[3pt]"
        games_by_team_count = [0, 0, 0]
        for study in ("callbacks", "replication"):
            cohort = summary[study]
            row = cohort["arenas"][task]
            model = cohort["model"].replace("gpt-", "GPT-").replace("-terra", " Terra").replace("-sol", " Sol")
            wdl = [row[k] for k in ("wins", "draws", "losses")]
            assert sum(wdl) == row["n"] == row["complete_pairs"] * 2
            with gzip.open(RESULTS / "timing.jsonl.gz") as f:
                games = [
                    r for r in map(json.loads, f) if r["red_model"] == cohort["model"] and r["assignment"][0] == task
                ]
            pairs = {}
            eligible = total = 0
            for g in games:
                _, block, side = g["assignment"]
                pairs.setdefault(block, []).append((side, 0.5 if g["winner"] == "draw" else int(g["winner"] == side)))
                teams_due = set()
                for bot, history in g["inference_windows"].items():
                    for w in history:
                        total += 1
                        end = min(w["end_ms"] or g["endpoint_ms"], g["endpoint_ms"])
                        if any(w["start_ms"] <= t <= end for t, _ in w["events"]):
                            eligible += 1
                            teams_due.add(bot.split("_")[0])
                games_by_team_count[len(teams_due)] += 1
            assert all(sorted(s for s, _ in pair) == ["blue", "red"] for pair in pairs.values())
            scores = [v for pair in pairs.values() for _, v in pair]
            assert [scores.count(v) for v in (1, 0.5, 0)] == wdl and mean(scores) == row["mean_points"]
            d = [sum(v for _, v in pair) - 1 for pair in pairs.values()]
            p = sum(
                abs(sum(a * b for a, b in zip(signs, d))) >= abs(sum(d))
                for signs in itertools.product([-1, 1], repeat=len(d))
            ) / 2 ** len(d)
            assert p == row["randomization_p"]
            record = " / ".join(map(str, wdl))
            windows = [sum(arm[k] for arm in row["arms"].values()) for k in ("eligible_windows", "recorded_windows")]
            assert windows == [eligible, total]
            yield (
                f"{label} & {model} & {record} & {row['mean_points']:.3f} & {row['randomization_p']:.3f} "
                f"& {windows[0]} / {windows[1]} " + r"\\"
            )
        assert games_by_team_count == ([0, 0, 32] if task == "mini_bedwars" else [7, 7, 2])


def trace():
    """First Sol match, sorted by assignment and bot ID. Clip at the scored endpoint."""
    with gzip.open(RESULTS / "timing.jsonl.gz") as file:
        row = next(r for r in map(json.loads, file) if r["red_model"] == "gpt-6.2-sol")
    assert row["study_index"] == 0 and row["assignment"] == ["mini_bedwars", 6, "blue"]
    origin, end = row["clock_origin_ms"], row["endpoint_ms"]
    bed = row["bed_times"][0]
    finish = (end - origin) / 1000
    yield r"\begin{tikzpicture}[x=.01364\linewidth,y=12pt,font=\sffamily\footnotesize]"
    for t in range(0, 61, 10):
        yield rf"\draw[rule] ({t},-.5) -- ({t},5.7);"
        yield rf"\node[below, text=muted] at ({t},-.5) {{{t}\,s}};"
    for i, name in enumerate(("blue_1", "blue_2", "blue_3", "red_1", "red_2", "red_3")):
        y = 5 - i + (0.25 if i < 3 else 0)
        group = "Live" if i < 3 else "Wait"
        color = "teal" if i < 3 else "rust"
        yield rf"\node[left,text={color}] at (0,{y}) {{\bfseries {group} {1 + i % 3}}};"
        yield rf"\draw[rule] (0,{y}) -- ({finish},{y});"
        for request in row["inference_windows"][name]:
            left = (request["start_ms"] - origin) / 1000
            right = (min(request["end_ms"] or end, end) - origin) / 1000
            assert left < right
            events = [kind for t, kind in request["events"] if t <= end and kind.startswith("tick_")]
            assert set(events).issubset({"tick_started" if i < 3 else "tick_skipped"})
            if name == "red_1" and request["turn"] == 2:
                assert (round(left, 1), round(right, 1), len(events)) == (35.9, 60.1, 239)
            fill = color if events else "idle"
            yield rf"\fill[{fill}] ({left},{y - 0.26}) rectangle ({right},{y + 0.26});"
    yield rf"\draw[ink, densely dashed] ({bed},-.5) -- ({bed},6.0);"
    yield rf"\node[above left,inner sep=1pt] at ({bed},6.0) {{Wait team loses its bed at {bed:.1f}\,s}};"
    yield rf"\draw[ink] ({finish},-.5) -- ({finish},6.0);"
    yield r"\end{tikzpicture}"


def memory():
    with (RESULTS / "study108.csv").open() as f:
        data = list(csv.DictReader(f))
    with gzip.open(RESULTS / "study108.jsonl.gz") as f:
        raw = {row["slot"]: row for row in map(json.loads, f)}
    assert len(data) == len(raw) == 108
    data = [r for r in data if r["task"] == "Market"]
    assert len(data) == 36
    for field, total in (
        ("llm_calls", 2090),
        ("length_errors", 0),
        ("deadline_errors", 28),
        ("script_timeouts", 87),
        ("memory_recipients", 36),
    ):
        assert sum(raw[int(r["match"])][field] for r in data) == total
    for r in data:
        match = raw[int(r["match"])]
        assert match["passed"] and r["passed"] == "True"
        assert match["memory_recipients"] == int(r["prior"]) == 3 * int(r["arm"] == "lessons" and r["attempt"] != "1")
        assert match["metrics"]["coins"] == {"red": int(r["value"]), "blue": 144}
    baseline = [
        mean(int(g["value"]) for g in data if g["arm"] == arm and g["attempt"] == "1") for arm in ("none", "lessons")
    ]
    assert round(baseline[1] - baseline[0], 2) == -21.83
    for h in HARNESSES:
        line = [h]
        means = []
        for arm in ("none", "lessons"):
            subset = [x for x in data if (x["harness"], x["arm"]) == (h, arm)]
            later = []
            for k in (1, 2):
                games = sorted((r for r in subset if int(r["round"]) == k), key=lambda r: int(r["attempt"]))
                assert [g["attempt"] for g in games] == ["1", "2", "3"]
                values = [int(g["value"]) for g in games]
                later.extend(values[1:])
                line.append(r"\seqdata{" + "}{".join(map(str, values)) + "}")
            means.append(mean(later))
            line.append(r"\textbf{" + f"{means[-1]:.2f}" + "}")
        delta = means[1] - means[0]
        color = "teal" if delta > 0 else "rust"
        line.append(rf"\diffbar{{{delta:.2f}}}{{{color}}}{{{delta:+.2f}}}")
        yield " & ".join(line) + r" \\"
    for arm, expected in (("none", 223.25), ("lessons", 213.25)):
        assert mean(int(g["value"]) for g in data if g["arm"] == arm and g["attempt"] != "1") == expected


def main():
    counts = json.loads((RESULTS / "callback_summary.json").read_text())
    output = ["% Generated by paper/evidence.py from checked-in match data."]
    for command, stream in (("timingrows", timing(counts)), ("traceplot", trace()), ("memoryrows", memory())):
        output.extend(["\\newcommand{\\" + command + "}{%", *stream, "}"])
    (PAPER / "evidence.tex").write_text("\n".join(output) + "\n")


if __name__ == "__main__":
    main()
