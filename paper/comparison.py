"""Verify and typeset the six-model sweep from the text-free four-task export."""

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

PAPER = Path(__file__).resolve().parent
MODELS = {
    "Opus": ("Claude Opus 5.5", "anthropic/claude-opus-5.5"),
    "Sonnet": ("Claude Sonnet 5.5", "anthropic/claude-sonnet-5.5"),
    "Sol": ("GPT-6.1 Sol", "openai/gpt-6.1-sol"),
    "Terra": ("GPT-5.6 Terra", "openai/gpt-5.6-terra"),
    "Neon": ("Gemini 4 Neon", "google/gemini-4-neon"),
    "DeepSeek": ("DeepSeek V4.1 Flash", "deepseek/deepseek-v4.1-flash-1017"),
}
PVP = ("mini_bedwars", "tnt_cannon_duel")
PAIRED = ("harvest_market", "prism_relay")
HARNESSES = ("Bare", "Skills", "Continuous")
RS = r" \\"


def macro(label, value):
    return "\\newcommand{\\" + label + "}{" + str(value) + "}"


def matchups():
    for m in MODELS:
        for task in PVP:
            for j, h in enumerate(HARNESSES):
                yield m, task, frozenset((h, HARNESSES[(j + 1) % 3]))


def teams():
    for m in MODELS:
        for t in PAIRED:
            if m == "DeepSeek" and t == "harvest_market":
                continue
            for h in HARNESSES:
                yield m, t, h


def checked(directory, partial):
    audit = json.loads((directory / "coverage_audit.json").read_text())
    if audit["study"] != "main" or audit["scheduled"] != 102:
        raise ValueError("Use the four-task --main export.")
    with (directory / "coverage.csv").open() as f:
        rows = list(csv.DictReader(f))
    duels, pairs = {}, {}
    expected = set(matchups())
    planned = {(*team, a) for team in teams() for a in (1, 2)}
    assert len(expected) == 36 and len(planned) == 66
    for r in rows:
        m, t, h, a = r["model"], r["task"], r["harness"], int(r["attempt"])
        assert MODELS[m][1] == r["model_id"] and int(r["request_cap"]) == 5
        assert int(r["prior"]) == a - 1 and int(r["recipients"]) == 3 * (a - 1)
        if t in PVP:
            other = r["blue_harness"]
            key = (m, t, frozenset((h, other)))
            assert a == 1 and key in expected and key not in duels
            assert r["winner"] in ("red", "blue", "draw")
            duels[key] = r
        else:
            key = (m, t, h, a)
            assert key in planned and key not in pairs
            if t == "prism_relay":
                assert 0 <= int(r["value"]) <= 30
            pairs[key] = r
    assert all((*key[:3], 1) in pairs for key in pairs)
    assert len(rows) == audit["retained"] == len(duels) + len(pairs)
    assert audit["notes_checked"] == 3 * sum(k[-1] == 2 for k in pairs)
    if not partial and (set(duels) != expected or set(pairs) != planned):
        raise ValueError(f"Only {len(rows)} / 102 matches present")
    if len(duels) == 36:
        for m in MODELS:
            for t in PVP:
                assigned = [r for r in duels.values() if (r["model"], r["task"]) == (m, t)]
                assert set(r["harness"] for r in assigned) == set(r["blue_harness"] for r in assigned) == set(HARNESSES)
    # Numerically verify the two concrete timelines discussed in the report.
    if not partial:
        with gzip.open(directory / "coverage.jsonl.gz", "rt") as f:
            data = {(r["model"], r["task"], r["harness"], r["attempt"]): r for r in map(json.loads, f)}
        prism = data["Terra", "prism_relay", "Bare", 2]
        details = prism["diagnostics"]
        final = details["turns"]["bot_2"][-1]
        assert final["turn"] == 5 and final["t"] < details["rows"][3]["revealed_s"]
        assert prism["value"] == 24 and data["Terra", "prism_relay", "Bare", 1]["value"] == 30
        sonnet = data["Sonnet", "prism_relay", "Bare", 2]
        assert data["Sonnet", "prism_relay", "Bare", 1]["value"] == 30
        assert sonnet["diagnostics"]["by_color"] == {"cyan": 4, "yellow": 0, "magenta": 0}
        market = data["Sol", "harvest_market", "Continuous", 1]
        runs = market["diagnostics"]["turns"].values()
        assert market["value"] == 270 and all(run[-1]["ok"] for run in runs)
        assert max(run[-1]["t"] for run in runs) == 53.7
        assert market["diagnostics"]["sales_complete"]
        assert (
            sum(item["coins"] for item in market["diagnostics"]["sales"] if item["t"] >= 60 and item["team"] == "red")
            == 135
        )
    return audit, rows, duels, pairs


def replacements(directory, duels, partial):
    """Identify affected assignments without relying on their discarded outcomes."""
    with gzip.open(directory / "coverage_excluded.jsonl.gz", "rt") as file:
        excluded = list(map(json.loads, file))
    retries = Counter()
    for r in excluded:
        assert r["task"] == "mini_bedwars" and r["referee_losses"] > 0
        key = (r["model"], r["task"], frozenset((r["harness"], r["blue_harness"])))
        retries[key] += 1
        if key in duels:
            assert duels[key]["harness"] == r["harness"]
    if not partial:
        assert retries == {k: int(r["starts"]) - 1 for k, r in duels.items() if int(r["starts"]) > 1}
        changed = {(r["model"], r["harness"]) for k, r in duels.items() if r["fair_calls"] == "True"}
        assert changed == {("Terra", "Bare"), ("Terra", "Continuous"), ("Opus", "Bare")}
        assert all(k in retries for k, r in duels.items() if r["fair_calls"] == "True")
    return retries


def record(duels, task, harness, omit=()):
    rows = [r for k, r in duels.items() if k not in omit and k[1] == task and harness in k[2]]
    wins = sum(r["winner"] == ("red" if r["harness"] == harness else "blue") for r in rows)
    return wins, len(rows)


def activity(directory):
    """Count inference windows with a recorded action packet, not mere callback eligibility."""
    counts = defaultdict(Counter)
    with gzip.open(directory / "coverage.jsonl.gz", "rt") as file:
        for r in map(json.loads, file):
            if r["task"] not in PVP or "Continuous" not in (r["harness"], r["blue_harness"]):
                continue
            side = "red" if r["harness"] == "Continuous" else "blue"
            counts[r["task"]].update(r["diagnostics"]["by_team"][side])
    for task, label in zip(PVP, ("bed", "duel"), strict=True):
        yield macro(label + "active", counts[task]["inference_active_windows"])
        yield macro(label + "windows", counts[task]["inference_windows"])


def panels(duels, pairs):
    for task, tag, maximum in zip(PVP + PAIRED, ("beds", "cores", "coins", "tiles"), (2, 2, 270, 30)):
        yield r"\newcommand{" + chr(92) + tag + "}{%"
        columns = [[], [], []]
        for model, (label, _) in MODELS.items():
            line = [label]
            for h, column in zip(HARNESSES, columns):
                if task in PVP:
                    games = [r for (m, t, players), r in duels.items() if (m, t) == (model, task) and h in players]
                    if len(games) != 2:
                        line.append("?")
                        continue
                    v = sum(
                        0.5 if r["winner"] == "draw" else int(r["winner"] == ("red" if r["harness"] == h else "blue"))
                        for r in games
                    )
                elif (model, task, h, 1) in pairs:
                    v = int(pairs[model, task, h, 1]["value"])
                else:
                    line.append("---")
                    continue
                column.append(v)
                line.append(rf"\cellcolor{{shade!{round(47 * v / maximum)}}}{v:g}")
            yield " & ".join(line) + RS
        yield (
            r"\midrule Mean & "
            + " & ".join(f"{mean(c):.2f}" if maximum == 2 else f"{mean(c):.1f}" for c in columns)
            + RS
        )
        yield "}"


def pair_rows(pairs):
    for m, (label, _) in MODELS.items():
        line = [label]
        for t in PAIRED:
            for h in HARNESSES:
                if m == "DeepSeek" and t == "harvest_market":
                    line.append(r"\textcolor{muted}{---}")
                    continue
                scores = []
                for a in (1, 2):
                    r = pairs.get((m, t, h, a))
                    if not r:
                        scores.append("?")
                    else:
                        value = str(int(r["value"]))
                        scores.append(r"\textbf{" + value + "}" if r["passed"] == "True" else value)
                line.append(r"\,\textcolor{muted}{$\rightarrow$}\,".join(scores))
        yield " & ".join(line) + RS


def group_means(pairs):
    for task, tag in zip(PAIRED, ("market", "prism"), strict=True):
        complete = [k for k in teams() if k[1] == task and (*k, 2) in pairs]
        yield macro(tag + "count", len(complete))
        for a, suffix in ((1, "first"), (2, "second")):
            rs = [pairs[*k, a] for k in complete]
            yield macro(tag + suffix, f"{mean(int(r['value']) for r in rs):.1f}" if rs else "?")
        yield macro(tag + "improved", sum(int(pairs[*k, 2]["value"]) > int(pairs[*k, 1]["value"]) for k in complete))
    market = [int(r["value"]) for (_, t, h, a), r in pairs.items() if (t, h, a) == ("harvest_market", "Skills", 1)]
    yield macro("marketSkills", f"{mean(market):.1f}" if market else "?")
    complete = [m for m in MODELS if all(pairs.get((m, "prism_relay", h, 1), {}).get("on_time") for h in HARNESSES)]
    yield macro("timedcount", len(complete))
    for h in HARNESSES:
        games = [pairs[m, "prism_relay", h, 1] for m in complete]
        for field in ("on_time", "value"):
            yield macro(field.replace("_", "") + h, f"{mean(int(r[field]) for r in games):.1f}" if games else "?")


def tables(directory, allow_partial=False):
    audit, rows, duels, pairs = checked(directory, allow_partial)
    yield "% Generated by paper/comparison.py using the four-task coverage export."
    retries = replacements(directory, duels, allow_partial)
    bed_wins, bed_games = record(duels, "mini_bedwars", "Continuous")
    first_wins, first_games = record(duels, "mini_bedwars", "Continuous", retries)
    assert record(duels, "tnt_cannon_duel", "Continuous") == (4, 12)
    assert record(duels, "tnt_cannon_duel", "Bare") == (7, 12)
    assert (first_wins, first_games) == (7, 7) and len(retries) == 6
    for tag, n in (
        ("bwWins", bed_wins),
        ("bwGames", bed_games),
        ("excludedattempts", sum(retries.values())),
        ("sweepcount", len(rows)),
        ("missingcount", 102 - len(rows)),
        ("sweeplanes", len(set(r["lane"] for r in rows))),
        ("ratelimits", audit["http_plan"].get("429", 0)),
        ("sweepnotes", audit["notes_checked"]),
        ("botgames", 6 * len(duels) + 3 * len(pairs)),
        ("earlycaps", sum(int(r["caps_10s"]) for r in rows)),
        ("maxgap", f"{max(float(r['poll_gap']) for r in rows):.1f}"),
        ("longnotes", sum(int(r["long_notes"]) for r in rows)),
    ):
        yield macro(tag, n)
    for metric in ("trunc", "deadlines", "js_timeouts", "replies", "api_errors", "missing"):
        yield macro("sweep" + metric.replace("_", ""), f"{sum(int(r[metric]) for r in rows):,}")
    yield from activity(directory)
    yield from group_means(pairs)
    yield from panels(duels, pairs)
    yield r"\newcommand{\pairrows}{%"
    yield from pair_rows(pairs)
    yield "}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=PAPER.parent / "results", type=Path)
    parser.add_argument("--allow-partial", action="store_true")
    args = parser.parse_args()
    code = "\n".join(tables(args.directory, args.allow_partial)) + "\n"
    (PAPER / "comparison.tex").write_text(code)
