"""Pair real scout trials with identical saved JSON and opposite physical targets."""

import argparse
from collections import defaultdict
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from embodied.html_template import embed, script_json  # noqa: E402
from embodied.team_relay_design import VARIABLE  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def observation(trial, channel):
    return next(op for op in trial["operators"] if op["channel"] == channel)


def build_pairs(records):
    pairs = defaultdict(list)
    for trial in records:
        if trial["team"].endswith(VARIABLE):
            key = (trial["team"], tuple(trial["initial"]), trial["final"][1])
            pairs[key].append(trial)
    if len(pairs) != 48:
        raise ValueError("Expected eight independent-color scene pairs per team")
    examples = []
    for (team, initial, east), twins in sorted(pairs.items()):
        ordered = sorted(twins, key=lambda r: r["final"][0] != "RED")
        if len(ordered) != 2 or {r["target"] for r in ordered} != {"LEFT", "RIGHT"}:
            raise ValueError("Twin scenes must have opposite targets")
        saved = [json.dumps(observation(r, "json_plan")["go"], ensure_ascii=False) for r in ordered]
        if saved[0] != saved[1]:
            raise ValueError("Saved JSON inputs differ, including key order")
        worlds = []
        for r in ordered:
            choices = {}
            for channel in ("json_plan", "chat_history", "map_clock", "live_chat", "isolated"):
                op = observation(r, channel)
                if op["actual"] != op["requested"] or op["dispatch_error"] or op["errors"]:
                    raise ValueError("Operator execution could not be verified")
                choices[channel] = {"input": op["go"], "lever": op["actual"]}
            worlds.append({"scene": r["scene"], "final": r["final"], "target": r["target"], "choices": choices})
        examples.append({"team": team.removesuffix(VARIABLE), "initial": initial, "east": east, "worlds": worlds})
    return examples


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=ROOT / "results/exp14_team_transfer.jsonl")
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    fixtures = build_pairs([json.loads(row) for row in args.source.read_text().splitlines()])
    template = Path(__file__).with_suffix(".html").read_text()
    args.out.write_text(embed(template, "/*FIXTURES*/[]", script_json(fixtures)))
    print(f"Verified {len(fixtures)} pairs of opposite-answer scenes with identical saved JSON inputs.")


if __name__ == "__main__":
    main()
