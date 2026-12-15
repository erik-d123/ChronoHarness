"""Calibrate the competitive referee against known block edits in a fresh local Minecraft world."""

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

from chronoharness.mc import ArenaManager
from embodied.pvp_arenas import MiniBedWarsArena, TntCannonDuelArena
from embodied.signal_relay import minecraft


def check_beds(rcon, arena):
    game = MiniBedWarsArena()
    game.setup_world(rcon, arena)
    results = []
    for remove, expected in ((None, [True, True]), (game.RED_BED_POS, [False, True]),
                             (game.BLUE_BED_POS, [False, False])):
        if remove:
            x, y, z = remove
            rcon.cmd(f"setblock {x} {y} {z} air")
        got = [game.bed_intact(arena, pos, which) for pos, which in (
            (game.RED_BED_POS, "red_bed"), (game.BLUE_BED_POS, "blue_bed"))]
        if got != expected:
            raise ValueError(f"Incorrect red/blue bed status {got}, expected {expected}")
        results.append({"expected_intact": expected, "observed_intact": got})
    return results


def check_cores(rcon, arena):
    game = TntCannonDuelArena()
    game.setup_world(rcon, arena)
    results = []
    for red_missing, blue_missing, terminal, winner in (
        (0, 0, False, "draw"), (11, 0, False, "blue"), (0, 12, True, "red"),
        (12, 0, True, "blue"), (12, 12, True, "red"), (14, 13, True, "blue"),
    ):
        for x_start, color, missing in ((0, "red", red_missing), (35, "blue", blue_missing)):
            rcon.cmd(f"fill {x_start} 0 -3 {x_start+1} 3 2 {color}_wool")
            locations = list(product(range(x_start, x_start+2), range(4), range(-3, 3)))
            for x, y, z in locations[:missing]:
                rcon.cmd(f"setblock {x} {y} {z} air")
        state = {}
        poll = game.on_poll(rcon, arena, 0.0, {}, [], state)
        outcome = game.final_outcome(0.0, [], state)
        observed = [outcome.metrics["red_hits"], outcome.metrics["blue_hits"]]
        if (observed, poll["done"], outcome.winner) != ([blue_missing, red_missing], terminal, winner):
            raise ValueError("Known core configuration disagrees with referee")
        results.append({"removed_red_blue": [red_missing, blue_missing], "reported_red_blue_hits": observed,
                        "objective_reached": poll["done"], "outcome_if_scored": outcome.winner})
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server-jar", type=Path, required=True)
    p.add_argument("--java", default="java")
    p.add_argument("--mc-port", type=int, default=25965)
    p.add_argument("--rcon-port", type=int, default=25975)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.out.exists():
        p.error("Choose a new output path")
    with minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java) as rcon:
        rcon.setup_world_rules()
        arena = ArenaManager(rcon)
        beds = check_beds(rcon, arena)
        cores = check_cores(rcon, arena)
    with args.server_jar.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    record = {"minecraft": "1.21.4", "server_jar_sha256": sha, "bed_status": beds, "core_scores": cores}
    args.out.write_text(json.dumps(record, indent=2) + "\n")
    print(f"Verified {len(beds)} bed states and {len(cores)} core configurations on the server.")


if __name__ == "__main__":
    main()
