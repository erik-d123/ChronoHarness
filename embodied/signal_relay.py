"""Matched signal-memory assay using four real Mineflayer clients on Minecraft 1.21.4."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import socket
import subprocess
import tempfile
import time

from chronoharness.mc.rcon_client import MinecraftRcon, RconConfig
from embodied.signal_design import RULES, design, expected_answer, lever_side, sampling_design, schedule

BRIDGE = Path(__file__).with_name("signal_controller.mjs")

# Hand-coded mechanics check. It abstains when no answer is identifiable.
ORACLE = """
function step(obs, state) {
  if (obs.phase === 'WAIT') {
    if (obs.signal !== 'GRAY') (state.colors ??= []).push(obs.signal);
    return null;
  }
  const seen = state.colors ?? obs.history.filter(c => c !== 'GRAY');
  if (obs.rule === 'pair')
    return seen.length === 2 ? (seen[0] === seen[1] ? 'LEFT' : 'RIGHT') : null;
  const color = obs.signal === 'GRAY' ? seen.at(-1) : obs.signal;
  return color === 'RED' ? 'LEFT' : color === 'BLUE' ? 'RIGHT' : null;
}
"""


def score(rcon, holder, objective):
    result = rcon.cmd(f"scoreboard players get {holder} {objective}")
    match = re.search(r" has (-?\d+) ", result)
    if not match:
        raise RuntimeError(f"Missing server score for {holder} {objective}: {result}")
    return int(match[1])


@contextmanager
def minecraft(mc_port, rcon_port, server_jar=None, java="java", *, grass_world=False, save_world_to: Path | None = None):
    host = "127.0.0.1"
    if mc_port == rcon_port:
        raise ValueError("The Minecraft and RCON ports must be distinct")
    server = None
    root = None
    log = None
    rcon = None
    completed = False
    level_name = "world"
    if save_world_to is not None:
        if not server_jar or save_world_to.exists() or not re.fullmatch(r"[A-Za-z0-9 _-]+", save_world_to.name):
            raise ValueError("Map export needs a new named directory and a dedicated server")
        level_name = save_world_to.name
    try:
        password = os.environ.get("MC_RCON_PASSWORD", "chronoharness")
        if server_jar:
            for port in [mc_port, rcon_port]:
                with socket.socket() as s:
                    s.bind((host, port))
            password = secrets.token_urlsafe(24)
            root = tempfile.TemporaryDirectory(prefix="chrono-signal-world-")
            path = Path(root.name)
            (path / "eula.txt").write_text("eula=true\n")
            properties = [
                "server-ip=127.0.0.1", f"server-port={mc_port}",
                "enable-rcon=true", f"rcon.port={rcon_port}", f"rcon.password={password}",
                "online-mode=false", "enforce-secure-profile=false", "spawn-protection=0",
                "gamemode=creative", "difficulty=peaceful", "level-type=minecraft:flat",
                'generator-settings={"layers":[{"block":"minecraft:bedrock","height":1}],"biome":"minecraft:plains"}',
                "generate-structures=false", "view-distance=3", "simulation-distance=3",
                "max-players=8", "pause-when-empty-seconds=0", "allow-flight=true", "max-tick-time=-1",
                "broadcast-rcon-to-ops=false", "sync-chunk-writes=false",
            ]
            if grass_world:
                properties = [line for line in properties if not line.startswith("generator-settings=")]
                properties.extend([
                    "level-seed=5972026",
                    'generator-settings={"layers":[{"block":"minecraft:bedrock","height":1},{"block":"minecraft:stone","height":58},{"block":"minecraft:dirt","height":4},{"block":"minecraft:grass_block","height":1}],"biome":"minecraft:plains"}',
                ])
            (path / "server.properties").write_text("\n".join(properties) + "\n")
            if save_world_to is not None:
                with (path / "server.properties").open("a") as settings:
                    settings.write(f"level-name={level_name}\nlevel-seed=5972026\n")
            log = (path / "server.log").open("w")
            server = subprocess.Popen(
                [java, "-Xms128M", "-Xmx768M", "-XX:ActiveProcessorCount=2",
                 "-jar", str(server_jar.resolve()), "nogui"],
                cwd=path, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, text=True,
                env={"PATH": os.environ["PATH"]},
            )
        cfg = RconConfig(host=host, port=rcon_port, password=password, timeout=4)
        rcon = MinecraftRcon(cfg)
        deadline = time.monotonic() + (300 if server else 5)
        while True:
            try:
                rcon.connect()
                if rcon.cmd("list"):
                    break
            except (OSError, RuntimeError):
                if time.monotonic() >= deadline or (server and server.poll() is not None):
                    details = (Path(root.name) / "server.log").read_text()[-1500:] if root else ""
                    raise RuntimeError(f"Signal server did not start. {details}") from None
                time.sleep(0.4)
        if server:
            rcon.cmd("scoreboard objectives add sr_env dummy")
            rcon.cmd("scoreboard players set #isolated sr_env 1")
        if score(rcon, "#isolated", "sr_env") != 1:
            raise RuntimeError("Expected a dedicated, explicitly marked signal-relay world")
        yield rcon
        completed = True
    finally:
        if rcon:
            rcon.close()
        if server and server.poll() is None:
            try:
                server.stdin.write("stop\n")
                server.stdin.flush()
                server.wait(15)
            except (OSError, subprocess.TimeoutExpired):
                server.kill()
                server.wait()
        if log:
            log.close()
        if root:
            try:
                if completed and save_world_to is not None:
                    if server.returncode:
                        raise RuntimeError("Minecraft did not close cleanly before map export")
                    shutil.copytree(Path(root.name) / level_name, save_world_to,
                                    ignore=shutil.ignore_patterns("session.lock", "level.dat_old"))
            finally:
                root.cleanup()


class Controller:
    def __init__(self, bridge, port):
        self.proc = subprocess.Popen(
            ["node", str(bridge), str(port)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, bufsize=1,
        )

    def call(self, op, **kwargs):
        self.proc.stdin.write(json.dumps({"op": op, **kwargs}) + "\n")
        self.proc.stdin.flush()
        with selectors.DefaultSelector() as sel:
            sel.register(self.proc.stdout, selectors.EVENT_READ)
            if not sel.select(90):
                raise RuntimeError(f"Mineflayer timed out on {op}")
        response = self.proc.stdout.readline()
        if not response:
            raise RuntimeError(f"Mineflayer exited on {op}")
        reply = json.loads(response)
        if not reply["ok"]:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def close(self):
        try:
            if self.proc.poll() is None:
                self.call("quit")
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()
            self.proc.wait()


def place_levers(rcon, x):
    for dx in (-1, 1):
        rcon.cmd(f"setblock {x+dx} 129 1 lever[face=floor,facing=north,powered=false]")


def lever_choice(rcon, name, x, objective):
    """Have the server add up a lane's powered levers: 1 for the left, 2 for the right."""
    rcon.cmd(f"scoreboard players set {name} {objective} 0")
    for code, dx in ((1, -1), (2, 1)):
        rcon.cmd(f"execute if block {x+dx} 129 1 minecraft:lever[powered=true] run scoreboard players add {name} {objective} {code}")
    return score(rcon, name, objective)


def source_hashes(paths):
    hashes = {}
    for path in paths:
        with path.open("rb") as handle:
            hashes[path.name] = hashlib.file_digest(handle, "sha256").hexdigest()
    return hashes


def build_world(rcon):
    rcon.batch([
        "gamerule doMobSpawning false", "gamerule doDaylightCycle false",
        "forceload add -2 -4 28 5", "fill -2 127 -4 26 133 4 air",
        "fill -2 128 -2 26 128 3 smooth_stone", "setworldspawn 12 129 0",
        "scoreboard objectives add sr_choice dummy", "scoreboard objectives add sr_correct dummy",
        "fill 0 130 2 24 130 2 gray_concrete",
    ])
    for i in range(4):
        place_levers(rcon, 8*i)


def prepare(rcon, ctl):
    build_world(rcon)
    ctl.call("connect")
    for i in range(4):
        rcon.cmd(f"tp SignalLane{i} {8*i+0.5} 129 0.5 0 0")
    deadline = time.monotonic() + 45
    while True:
        lanes = ctl.call("ready")
        if len(lanes) == 4 and all(
            lane["online"] and lane["cue"] == "GRAY" and lane["left"] == lane["right"] == "lever"
            and abs(lane["x"] - (8*i+0.5)) < 0.1 and abs(lane["y"] - 129) < 0.1
            for i, lane in enumerate(lanes)
        ):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Four physical signal lanes failed readiness: {lanes}")
        time.sleep(0.1)


def await_time(target):
    time.sleep(max(0.0, target - time.monotonic()))


def run_trial(rcon, ctl, policy, trial, args):
    if trial.width_ms:
        onset_ms = 200 + trial.offset_ms
        changes = [(onset_ms / 1000, trial.cues[0]), ((onset_ms + trial.width_ms) / 1000, "GRAY")]
    else:
        changes = [(t * args.wait_s, color) for t, color in schedule(trial.rule, trial.cues)]
    target = expected_answer(trial.rule, trial.cues)
    # Replace rows on which the only non-air blocks are our floor-mounted levers.
    rcon.cmd("fill 0 130 2 24 130 2 gray_concrete")
    rcon.cmd("fill -1 129 1 25 129 1 lever[face=floor,facing=north,powered=false] replace minecraft:lever")
    ready = ctl.call("ready")
    deadline = time.monotonic() + 3
    def is_reset(lane):
        return (lane["cue"] == "GRAY" and lane["left_powered"] is False and lane["right_powered"] is False)

    while not all(is_reset(lane) for lane in ready) and time.monotonic() < deadline:
        time.sleep(0.05)
        ready = ctl.call("ready")
    if not all(is_reset(lane) for lane in ready):
        raise RuntimeError("Signal or lever failed pre-GO reset")
    ctl.call("arm", rule=trial.rule, conditions=trial.conditions, code=policy["code"], sampling=bool(trial.width_ms))
    start = time.monotonic()
    sent = []
    for onset_s, color in changes:
        await_time(start + onset_s)
        rcon.cmd(f"fill 0 130 2 24 130 2 {color.lower()}_concrete")
        sent.append(round(time.monotonic()-start, 4))
    await_time(start + args.wait_s)
    go_s = time.monotonic() - start
    actions = ctl.call("go")
    time.sleep(0.22)
    trace = [c for _, c in changes]
    rows = []
    for i, (condition, d) in enumerate(zip(trial.conditions, actions, strict=True)):
        name = f"SignalLane{i}"
        choice = lever_choice(rcon, name, 8*i, "sr_choice")
        correct_score = 1 if target == "LEFT" else 2
        rcon.cmd(f"scoreboard players set {name} sr_correct 0")
        rcon.cmd(f"execute if score {name} sr_choice matches {correct_score} run scoreboard players set {name} sr_correct 1")
        success = score(rcon, name, "sr_correct")
        side = lever_side(choice, both=None)
        valid = (d["go_delivered"] and d["signal_at_go"] == trace[-1] and d["received_changes"] == trace
                 and choice != 3 and side == d["requested_action"] and d["dispatch_error"] is None)
        rows.append({
            "policy_id": policy["policy_id"], "code_sha256": hashlib.sha256(policy["code"].encode()).hexdigest(),
            "block": trial.block, "trial_id": f"{policy['policy_id']}:{trial.block}:{trial.index}",
            "stimulus_index": trial.index, "seed": args.seed, "runtime": args.runtime,
            "rule": trial.rule, "condition": condition, "lane": i, "cues": list(trial.cues),
            "expected": target, "action": side, "correct": bool(success), "valid": valid,
            "abstained": d["requested_action"] is None and not d["policy_errors"],
            "scoreboard_choice": choice, "scoreboard_correct": success,
            "lever_left_powered": bool(choice & 1), "lever_right_powered": bool(choice & 2),
            "lever_reset_before_wait": is_reset(ready[i]),
            "confirmed_elapsed_s": round(time.monotonic() - start, 4), "wait_s": args.wait_s,
            "go_elapsed_s": round(go_s, 4), "cue_elapsed_s": sent, "scheduled_changes": trace,
            **({"target_width_ms": trial.width_ms, "onset_offset_ms": trial.offset_ms} if trial.width_ms else {}),
            **d,
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--policies", type=Path)
    inputs.add_argument("--oracle", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sampling", action="store_true", help="Compare event delivery to 5, 10 and 20 Hz flash sampling")
    parser.add_argument("--blocks", type=int, default=1)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--rules", nargs="+", choices=RULES, default=list(RULES))
    parser.add_argument("--wait-s", type=float, default=2.0)
    parser.add_argument("--mc-port", type=int, default=25765)
    parser.add_argument("--rcon-port", type=int, default=25775)
    parser.add_argument("--server-jar", type=Path, help="Start and remove a fresh isolated vanilla Minecraft 1.21.4 world")
    parser.add_argument("--java", default="java", help="Java 21+ executable for --server-jar")
    args = parser.parse_args()
    if args.sampling and (args.blocks != 1 or args.rules != list(RULES)):
        parser.error("Sampling uses one complete fixed flash schedule per program")
    if args.blocks < 1 or args.wait_s < 1 or len(set(args.rules)) != len(args.rules):
        parser.error("Use positive blocks, a wait of at least one second and distinct rules")
    policies = ([{"policy_id": "mechanics-oracle", "code": ORACLE}] if args.oracle else
                [json.loads(line) for line in args.policies.read_text().splitlines() if line.strip()])
    if not policies or any(not isinstance(p.get("code"), str) or not p.get("policy_id") for p in policies):
        parser.error("Expected at least one {policy_id, code} record")
    if len({p["policy_id"] for p in policies}) != len(policies):
        parser.error("policy_id must be unique")
    if args.out.exists():
        parser.error(f"Output already exists: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    sources = [Path(__file__), BRIDGE, *map(BRIDGE.with_name, ("package-lock.json", "signal_design.py", "controller_runtime.mjs"))]
    if args.server_jar:
        sources.append(args.server_jar)
    args.runtime = {
        "minecraft_version": "1.21.4", "clock": "real-time, synthetic wait",
        "callback": "blockUpdate vs 5/10/20 Hz polling" if args.sampling else "Mineflayer blockUpdate",
        "source_sha256": source_hashes(sources),
    }
    with minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java) as rcon:
        ctl = Controller(BRIDGE, args.mc_port)
        try:
            prepare(rcon, ctl)
            with args.out.open("x") as output:
                for p in policies:
                    trials = sampling_design(args.seed) if args.sampling else design(args.seed, args.blocks, args.rules)
                    for t in trials:
                        rows = run_trial(rcon, ctl, p, t, args)
                        for row in rows:
                            output.write(json.dumps(row) + "\n")
                        output.flush()
                        # A transport miss is an outcome in the sampling experiment.
                        if not args.sampling and not all(r["valid"] for r in rows):
                            raise RuntimeError(f"Physical verification failed for {p['policy_id']} trial {rows[0]['trial_id']}; inspect saved rows.")
                    print(f"Completed {p['policy_id']}", flush=True)
        finally:
            ctl.close()


if __name__ == "__main__":
    main()
