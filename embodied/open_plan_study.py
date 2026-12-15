"""Run a prespecified raw Mineflayer team-plan cohort: six optional-notebook games or four guided ones."""

import argparse
import json
from pathlib import Path

from chronoharness.mc import RconConfig
from embodied.arena_harness import run_study_match, source_commit
from embodied.open_plan_design import CALLS_PER_BOT, COHORTS, MODEL
from embodied.pvp_arenas import get_showcase_arenas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", choices=COHORTS, default="optional")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--game-port", type=int, default=25565)
    parser.add_argument("--rcon-port", type=int, default=25575)
    parser.add_argument("--bridge-port", type=int, default=32641)
    args = parser.parse_args()
    sides = COHORTS[args.cohort]["sides"]
    (primary, primary_arm), (_, other_arm) = COHORTS[args.cohort]["arms"].items()
    side_key = primary + "_side"
    revision = source_commit()
    rows = [json.loads(s) for s in args.out.read_text().splitlines()] if args.out.exists() else []
    if len(rows) > len(sides) or any(
        r["study_index"] != i or r["source_commit"] != revision or r[side_key] != sides[i]
        for i, r in enumerate(rows)
    ):
        raise ValueError("Existing file does not match scheduled source and assignments")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(len(rows), len(sides)):
        arms = {s: primary_arm if s == sides[i] else other_arm for s in ("red", "blue")}
        print(f"Game {i + 1}/{len(sides)}. {primary_arm} on {sides[i]}.", flush=True)
        match = run_study_match(
            get_showcase_arenas()["mini_bedwars"], MODEL, arms["red"], arms["blue"],
            bridge_port=args.bridge_port, rcon_config=RconConfig(port=args.rcon_port),
            max_calls_per_bot=CALLS_PER_BOT, game_port=args.game_port,
        )
        match[side_key] = sides[i]
        match.update(study_index=i, source_commit=revision, max_calls_per_bot=CALLS_PER_BOT)
        with args.out.open("a") as f:
            f.write(json.dumps(match, separators=(",", ":")) + "\n")
        print(match["summary"], flush=True)
        if match["telemetry_errors"] or any(u["returned"] == 0 for u in match["usage"].values()):
            raise RuntimeError("Provider or telemetry failure; the assigned record is retained")


if __name__ == "__main__":
    main()
