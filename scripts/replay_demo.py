"""Replay any logged ChronoHarness attempt at real-time 20 TPS for Minecraft Spectator recording."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.mc import INPUT_OFF, INPUT_ON, ArenaManager, BlockSpec, MinecraftRcon, RconConfig  # noqa: E402
from chronoharness.tasks import get_task_map  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description="Replay a saved episode attempt at 20 TPS for Spectator demo capture.")
    p.add_argument("--task", required=True, help="Task ID (e.g. cannon_over_wall)")
    p.add_argument("--blocks-json", type=Path, help="Path to a JSON file containing a `blocks` list")
    p.add_argument("--log", type=Path, help="Path to a run_*.jsonl log")
    p.add_argument("--harness", default=None, help="Filter harness name in --log")
    p.add_argument("--attempt", type=int, default=-1, help="1-indexed attempt (default: last attempt)")
    p.add_argument("--countdown", type=int, default=3, help="Seconds before firing (for Spectator camera prep)")
    args = p.parse_args()

    tmap = get_task_map()
    task = tmap[args.task]

    blocks: list[BlockSpec] = []
    if args.blocks_json:
        raw = json.loads(args.blocks_json.read_text())
        items = raw["blocks"] if isinstance(raw, dict) else raw
        blocks = [BlockSpec.from_dict(b) for b in items]
    elif args.log:
        # Find matching episode
        match = None
        for line in args.log.read_text().splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec["task_id"] == args.task and (args.harness is None or rec["harness"] == args.harness):
                match = rec
        if match is None:
            raise SystemExit(f"No matching episode found in {args.log}")
        att = match["attempts"][args.attempt if args.attempt < 0 else args.attempt - 1]
        print(f"Replaying {match['model']} | {match['harness']} | attempt {att['attempt']} | {att.get('summary')}")
        if "blocks" not in att:
            raise SystemExit("Logged attempt has no blocks to replay (its reply did not parse into a build).")
        blocks = [BlockSpec.from_dict(b) for b in att["blocks"]]

    with MinecraftRcon(RconConfig()) as rcon:
        rcon.setup_world_rules()
        rcon.set_tick_rate(20)  # Real-time 20 TPS for smooth video recording!
        arena = ArenaManager(rcon)
        task.setup_environment(rcon, arena)
        if blocks:
            arena.place_blocks(blocks)
        rcon.tick_unfreeze()
        print(f"Arena loaded! Connect Spectator client to localhost:25565. Firing in {args.countdown}s...")
        time.sleep(args.countdown)
        rcon.cmd(INPUT_ON)
        time.sleep(0.5)
        rcon.cmd(INPUT_OFF)
        print("Fired! Watching at 20 TPS for 8s...")
        time.sleep(8.0)


if __name__ == "__main__":
    main()
