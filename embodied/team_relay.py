"""Play matched split-information missions on an isolated vanilla Minecraft server."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from embodied.signal_design import lever_side
from embodied.signal_relay import Controller, lever_choice, minecraft, place_levers, source_hashes
from embodied.team_relay_design import ORACLE, SEED, design, transfer_design

X = (0, 8, 24, 32, 40, 48, 56)
NAMES = ("RelayWest", "RelayEast", *(f"RelayOp{i}" for i in range(5)))
BRIDGE = Path(__file__).with_name("team_relay_bridge.mjs")


def wait_ready(ctl, predicate):
    deadline = time.monotonic() + 10
    while True:
        state = ctl.call("ready")
        if len(state) == 7 and all(b["online"] for b in state) and predicate(state):
            return state
        if time.monotonic() > deadline:
            raise RuntimeError(f"Mineflayer setup verification timed out: {state}")
        time.sleep(0.025)


def build_world(rcon):
    rcon.batch(["gamerule doMobSpawning false", "gamerule doDaylightCycle false", "forceload add -3 -4 60 5",
                "fill -2 127 -4 58 133 4 air", "fill -2 128 -2 58 128 3 smooth_stone",
                "setworldspawn 24 129 0", "scoreboard objectives add tr_choice dummy"])
    for x in X[:2]:
        rcon.cmd(f"setblock {x} 130 2 gray_concrete")
    for x in X[2:]:
        place_levers(rcon, x)


def prepare(rcon, ctl):
    build_world(rcon)
    ctl.call("connect")
    for name, x in zip(NAMES, X, strict=True):
        rcon.cmd(f"tp {name} {x+0.5} 129 0.5 0 0")
    wait_ready(ctl, lambda b: all(abs(v["x"] - x - 0.5) < .1 and abs(v["y"] - 129) < .1
                                  for v, x in zip(b, X, strict=True)))


def play(rcon, ctl, p, scene):
    rcon.cmd("fill 23 129 1 57 129 1 lever[face=floor,facing=north,powered=false] replace minecraft:lever")
    wait_ready(ctl, lambda b: all(v["levers"] == [False, False] for v in b[2:]))
    ctl.call("arm", code=p["code"], channels=scene["channels"])
    if "initial" in scene:
        first = scene["initial"]
    else:
        first = list(scene["final"])
        change = ("WEST", "EAST").index(scene["change"])
        first[change] = "RED" if first[change] == "BLUE" else "BLUE"
    for epoch, pair in enumerate((first, scene["final"])):
        for x, color in zip(X, pair):
            rcon.cmd(f"setblock {x} 130 2 {color.lower()}_concrete")
        wait_ready(ctl, lambda b: [x["color"] for x in b[:2]] == pair)
        if ctl.call("capture", epoch=epoch) != pair:
            raise RuntimeError("Scout's actual block observation did not match the fixture")
    order = [1, 2, 3, 0] if scene["backfill"] else [0, 1, 2, 3]
    record = ctl.call("operate", order=order, handoff=scene["handoff"])
    time.sleep(0.18)
    target = "LEFT" if scene["final"][0] == scene["final"][1] else "RIGHT"
    for d, x, name in zip(record["operators"], X[2:], NAMES[2:], strict=True):
        reading = lever_choice(rcon, name, x, "tr_choice")
        actual = lever_side(reading)
        d.update(physical_code=reading, actual=actual, correct=actual == target)
    return {**scene, "initial": first, "target": target, "order": order, "team": p["team"], "source_sha256": p["code_sha256"], **record}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--programs", type=Path)
    grp.add_argument("--oracle", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--transfer-programs", type=Path, help="Add six broader-brief teams and play the independent-color follow-up")
    parser.add_argument("--seed", default=SEED, type=int)
    parser.add_argument("--java", default="java")
    parser.add_argument("--mc-port", type=int, default=26165)
    parser.add_argument("--rcon-port", type=int, default=26175)
    parser.add_argument("--server-jar", type=Path)
    args = parser.parse_args()
    if not args.server_jar or args.out.exists():
        parser.error("Supply an isolated server jar and a new output path")
    if args.oracle:
        teams = [{"team": "mechanics-oracle", "code": ORACLE, "code_sha256": hashlib.sha256(ORACLE.encode()).hexdigest()}]
    else:
        teams = [json.loads(s) for s in args.programs.read_text().splitlines()]
        if len(teams) != 6 or len({p["team"] for p in teams}) != 6:
            raise ValueError("Expected all six unique team records")
    if args.transfer_programs:
        if args.oracle:
            parser.error("Transfer requires both sets of frozen programs")
        fresh = [json.loads(s) for s in args.transfer_programs.read_text().splitlines()]
        if len(fresh) != 6 or len({p["team"] for p in teams+fresh}) != 12:
            raise ValueError("Expected six fresh teams covering both models and all repeats")
        teams = [p for pair in zip(teams, fresh, strict=True) for p in pair]
    for p in teams:
        if hashlib.sha256(p["code"].encode()).hexdigest() != p["code_sha256"]:
            raise ValueError("Team source hash differs from saved code")
    files = ("signal_relay.py", "package-lock.json", "team_relay_design.py", "signal_design.py",
             "team_relay_actor.mjs", "controller_runtime.mjs")
    hashes = source_hashes([Path(__file__), BRIDGE, *map(BRIDGE.with_name, files), args.server_jar])
    with minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java) as rcon:
        ctl = Controller(BRIDGE, args.mc_port)
        try:
            prepare(rcon, ctl)
            with args.out.open("x") as f:
                for p in teams:
                    for s in (transfer_design if args.transfer_programs else design)(args.seed):
                        r = play(rcon, ctl, p, s)
                        f.write(json.dumps({**r, "runtime_sha256": hashes, "seed": args.seed}, separators=(",", ":")) + "\n")
                        f.flush()
                    print("Completed", p["team"], flush=True)
        finally:
            ctl.close()


if __name__ == "__main__":
    main()
