"""Side-balanced comparison of managed tick dispatch during model requests."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chronoharness.mc import RconConfig
from embodied.arena_harness import run_study_match, source_commit
from embodied.pvp_arenas import get_showcase_arenas
from embodied.timing_design import CALLBACK_CALLS_PER_BOT, MODEL, callback_schedule


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--game-port", type=int, default=25565)
    parser.add_argument("--rcon-port", type=int, help="Defaults to MC_RCON_PORT or 25575")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stop", type=int, default=24, help="Exclusive schedule index")
    args = parser.parse_args()
    plan = callback_schedule()
    if not 0 <= args.start < args.stop <= len(plan):
        parser.error(f"Expected 0 <= start < stop <= {len(plan)}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    existing = [json.loads(line) for line in args.out.read_text().splitlines()] if args.out.exists() else []
    revision = source_commit()
    completed = set()
    for row in existing:
        index = row["study_index"]
        if (
            index in completed
            or row["red_model"] != args.model
            or row["source_commit"] != revision
            or tuple(row["assignment"]) != plan[index]
        ):
            raise ValueError("Existing output contains duplicate or incompatible trials")
        completed.add(index)
    for index in range(args.start, args.stop):
        if index in completed:
            continue
        task, pair, live_side = plan[index]
        red, blue = ("TICK_LIVE", "TICK_WAIT") if live_side == "red" else ("TICK_WAIT", "TICK_LIVE")
        print(f"Starting {index + 1}/{len(plan)} {task} pair {pair}, callbacks live on {live_side}", flush=True)
        rec = run_study_match(
            get_showcase_arenas()[task],
            args.model,
            red,
            blue,
            bridge_port=31500 + index,
            rcon_config=RconConfig() if args.rcon_port is None else RconConfig(port=args.rcon_port),
            max_calls_per_bot=CALLBACK_CALLS_PER_BOT,
            game_port=args.game_port,
        )
        rec.update(
            study_index=index,
            assignment=plan[index],
            source_commit=revision,
            max_calls_per_bot=CALLBACK_CALLS_PER_BOT,
        )
        with args.out.open("a") as sink:
            sink.write(json.dumps(rec, separators=(",", ":")) + "\n")
        print(rec["summary"], rec["usage"], flush=True)
        if rec["telemetry_errors"] or any(u["returned"] == 0 for u in rec["usage"].values()):
            raise RuntimeError("Instrumentation or provider failure; saved match for inspection")


if __name__ == "__main__":
    main()
