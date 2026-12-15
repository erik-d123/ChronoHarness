"""Build a portable, scrub-able replay of authored plans and six-player BedWars positions."""

import argparse
import json
from pathlib import Path
from embodied.html_template import embed, script_json
from embodied.open_plan_analysis import summarize


def compact(row):
    origin = row["clock_origin_ms"]
    events = []
    for team, history in row["plan_traces"].items():
        versions = {e["id"]: e for e in history if e["kind"] == "write"}
        seen = set()
        for event in history:
            if not origin <= event["ms"] <= row["endpoint_ms"]:
                continue
            actor, kind = event["actor"], event["kind"]
            if kind == "read":
                peer = tuple(v for v in event["versions"] if versions[v]["actor"] != actor)
                if not peer or (actor, peer) in seen:
                    continue
                seen.add((actor, peer))
                message = "read " + ", ".join(versions[v]["key"] + " from " + versions[v]["actor"] for v in peer)
            elif kind == "write":
                message = event["key"] + " ← " + json.dumps(event["value"], ensure_ascii=False)
            else:
                message = event["text"]
            events.append([round((event["ms"] - origin) / 1000, 3), team, actor, kind, message])
    events.extend([x["elapsed_s"], "", "", "arena", x["event"]] for x in row["event_timeline"])
    events.sort(key=lambda e: e[0])
    return {"game": row["study_index"] + 1, "side": row.get("guided_side", row.get("plan_side")),
            "guided": "guided_side" in row, "duration": row["duration_s"],
            "winner": row["winner"], "positions": row["positions"], "events": events}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("results/exp16_open_plan.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--add-onboarding", type=Path, help="Include the four onboarding games after the six optional games")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.source.read_text().splitlines()]
    summarize(rows)
    if args.add_onboarding:
        guided = [json.loads(line) for line in args.add_onboarding.read_text().splitlines()]
        summarize(guided, "onboarding")
        rows.extend(guided)
    template = Path(__file__).with_suffix(".html").read_text()
    args.out.write_text(embed(template, "/*ARCHIVE*/[]", script_json([compact(row) for row in rows])))


if __name__ == "__main__":
    main()
