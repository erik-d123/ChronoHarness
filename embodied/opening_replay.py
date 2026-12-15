"""Replay frozen BedWars teams under staggered starts or periodic callback pauses."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chronoharness.mc import RconConfig
from embodied.arena_harness import harness_flags, install_policy, run_study_match, source_commit
from embodied.bridge import BotServerClient
from embodied.pvp_arenas import MiniBedWarsArena, TeamBotSpec
from embodied.timing_design import (
    HEAD_START_S,
    MODEL,
    PAUSE_S,
    ROOT,
    crossover_plan,
    pause_plan,
    pause_start_s,
    replay_plan,
)

BRIDGE_PORTS = {"opening": 31600, "periodic": 31700, "crossover": 31800}


def periodic_windows(bridge, spec, origin, stop, live_side, head_start):
    """Alternate spans with both teams live and pauses in which only `live_side` keeps dispatching."""
    turn = 1
    while True:
        starts_at = origin + pause_start_s(turn, head_start)
        if stop.wait(max(0.0, starts_at - time.monotonic())):
            return
        path = f"/inference/{spec.bot_id}"
        bridge.req(path, {"phase": "begin", "turn": turn, "pause": spec.team != live_side})
        stop.wait(max(0.0, starts_at + PAUSE_S - time.monotonic()))
        bridge.req(path, {"phase": "end", "turn": turn})
        if stop.is_set():
            return
        turn += 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--game-port", type=int, default=25565)
    parser.add_argument("--rcon-port", type=int, default=25575)
    parser.add_argument("--mode", choices=("opening", "periodic", "crossover"), default="opening")
    parser.add_argument("--source", type=Path, default=ROOT / "results/exp7_callback_study.jsonl",
                        help="Complete Terra callback study for crossover roster selection")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    periodic = args.mode == "periodic"
    crossed = args.mode == "crossover"
    if crossed:
        plan = crossover_plan(args.source)
    else:
        base_plan = pause_plan() if periodic else replay_plan()
        plan = [(*t, t[-1] if periodic else None) for t in base_plan]
    revision = source_commit()
    finished = set()
    if args.out.exists():
        for line in args.out.read_text().splitlines():
            old = json.loads(line)
            idx = old["replay_index"]
            h, r, b, rep, lead, live = plan[idx]
            if (
                idx in finished
                or old["source_commit"] != revision
                or old.get("replay_mode", "opening") != args.mode
                or old["replay_assignment"] != [h, r[0], b[0], rep, lead]
                or (crossed and old.get("continuously_live") != live)
            ):
                raise ValueError("Duplicate or incompatible rows in output")
            finished.add(idx)
    for index, (harness, red, blue, rep, lead, live) in enumerate(plan):
        if index in finished:
            continue
        programs = {**red[1], **blue[1]}
        installs = {}
        window_errors = {}

        def install(bridge: BotServerClient, spec: TeamBotSpec, origin: float, stop: threading.Event) -> None:
            delay = 0 if periodic or lead == "simultaneous" or spec.team == lead else HEAD_START_S
            if stop.wait(max(0.0, origin + delay - time.monotonic())):
                return
            code = programs[spec.bot_id]
            info = {
                "requested_s": round(time.monotonic() - origin, 3),
                "sha256": hashlib.sha256(code.encode()).hexdigest(),
            }
            try:
                result = install_policy(bridge, spec.bot_id, code, harness_flags(harness))
                info.update(ok=result["ok"], error=result.get("error"), has_tick=result.get("has_tick"))
            except Exception as exc:
                info.update(ok=False, error=type(exc).__name__)
            info["returned_s"] = round(time.monotonic() - origin, 3)
            installs[spec.bot_id] = info
            if live is not None:
                try:
                    periodic_windows(bridge, spec, origin, stop, live, head_start=crossed)
                except Exception as exc:
                    window_errors[spec.bot_id] = type(exc).__name__

        print(f"Replay {index + 1}/{len(plan)} {red[0]} vs {blue[0]} • {lead} • repeat {rep}", flush=True)
        row = run_study_match(
            MiniBedWarsArena(),
            MODEL,
            harness,
            harness,
            bridge_port=BRIDGE_PORTS[args.mode] + index,
            rcon_config=RconConfig(port=args.rcon_port),
            replay_controller=install,
            record_replay_windows=live is not None,
            game_port=args.game_port,
        )
        row.update(
            replay_index=index,
            replay_assignment=[harness, red[0], blue[0], rep, lead],
            installs=installs,
            replay_mode=args.mode,
            window_errors=window_errors,
            source_commit=revision,
        )
        if crossed:
            row["continuously_live"] = live
            row["first_pause_s"] = pause_start_s(1, head_start=True)
        # The archives already contain the source and each installation logs its digest.
        row.pop("policy_histories")
        with args.out.open("a") as sink:
            sink.write(json.dumps(row, separators=(",", ":")) + "\n")
        print(row["summary"], flush=True)
        if window_errors or row["telemetry_errors"]:
            raise RuntimeError("Saved match with incomplete timing telemetry")


if __name__ == "__main__":
    main()
