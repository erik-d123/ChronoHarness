"""Check Freight Switch against an isolated server with real Mineflayer movement."""

import argparse
import json
import time
from pathlib import Path

from chronoharness.mc import ArenaManager
from embodied.bridge import BotServerClient
from embodied.freight_switch import FreightSwitch
from embodied.signal_relay import minecraft

# No orders are hard-coded. The courier follows the current live diamond.
DISPATCH = """
const bays = [-18,-6,6,18];
const read = y => bays.map(x => bot.blockAt(new Vec3(x,y,4))?.name);
const now = read(3), next = read(1);
const x = bays[now.indexOf('diamond_block')];
if (x == null || [...now,...next].some(v => !v)) throw Error('unreadable order');
const target = x - Math.sign(x);
await bot.pathfinder.goto(new goals.GoalNear(target,0,0,1));
const lever = bot.blockAt(new Vec3(x,0,2));
if (String(lever.getProperties().powered) !== 'false') throw Error('not reset');
await bot.activateBlock(lever);
await sleep(150);
return {x, now, next, powered: bot.blockAt(new Vec3(x,0,2)).getProperties().powered};
"""


def control(jar, java):
    with minecraft(25950, 25951, jar, java, grass_world=True) as rcon:
        rcon.setup_world_rules()
        task = FreightSwitch()
        arena = ArenaManager(rcon)
        task.setup_world(rcon, arena)
        roster, _ = task.build_roster(["Courier"])
        bridge = BotServerClient(port=3491)
        try:
            bridge.start()
            bridge.req("/spawn", {"port": 25950, "bots": [{"id": "bot_1", "username": "Courier", "team": "team1"}]})
            time.sleep(0.6)
            task.setup_teams_and_gear(rcon, roster)
            time.sleep(1)
            # Run the idle referee quickly with simulated times, using the real blocks.
            idle = {}
            for t in task.samples:
                task.on_poll(rcon, arena, t, {}, roster, idle)
            assert task.final_outcome(task.time_limit_s, roster, idle).score == 0
            task.prepare(rcon, 0)
            # Simulate remote activation and extra switches. Neither should earn anything.
            rcon.cmd("setblock -18 0 2 minecraft:lever[face=floor,powered=true]")
            assert task.read(rcon, arena, "Courier", 0) == dict(active=[-18], nearby=False, credits=0)
            rcon.cmd("tp Courier -17.5 0 0.5")
            assert task.read(rcon, arena, "Courier", 0)["credits"] == 5
            rcon.cmd("setblock 6 0 2 minecraft:lever[face=floor,powered=true]")
            assert task.read(rcon, arena, "Courier", 0)["credits"] == 0
            rcon.cmd("setblock -18 0 2 minecraft:air")
            try:
                task.read(rcon, arena, "Courier", 0)
            except RuntimeError as exc:
                assert "Missing freight lever" in str(exc)
            else:
                raise AssertionError("Missing lever accepted")
            task.setup_world(rcon, arena)
            task.setup_teams_and_gear(rcon, roster)
            time.sleep(1)
            assert task.read(rcon, arena, "Courier", 0)["active"] == []
            print("Idle, proximity, double booking, missing lever and reset checks passed", flush=True)

            # Real-time departures. Each movement is an independent raw turn.
            state = {}
            start, tick = time.monotonic(), rcon.gametime()
            for i, t in enumerate(task.samples):
                time.sleep(0.16)
                result = bridge.req("/exec_js/bot_1", {"code": DISPATCH, "mode": "raw", "timeout_ms": 9500})
                print(i + 1, round(time.monotonic() - start, 2), result, flush=True)
                assert result["ok"] and result["result"]["powered"]
                assert result["result"]["x"] == task.orders[i][0]
                time.sleep(max(0, start + t - time.monotonic()))
                task.on_poll(rcon, arena, time.monotonic() - start, {}, roster, state)
                assert state["checks"][-1]["credits"] == 5
            time.sleep(max(0, start + task.time_limit_s - time.monotonic()))
            out = task.final_outcome(task.time_limit_s, roster, state)
            tps = (rcon.gametime() - tick) / (time.monotonic() - start)
            assert out.passed and out.score == 1 and out.metrics["credits"] == 50
            return dict(task=task.task_id, tps=round(tps, 2), **out.metrics)
        finally:
            bridge.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", default="java")
    parser.add_argument("--jar", type=Path, default=Path("mc_data/minecraft_server.1.21.4.jar"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    proof = json.dumps(control(args.jar, args.java), indent=2)
    print(proof)
    if args.out:
        args.out.write_text(proof + "\n")
