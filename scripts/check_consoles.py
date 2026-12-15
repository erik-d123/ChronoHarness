"""Verify both physical arenas on multiple independent servers without model calls."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from chronoharness.mc import ArenaManager
from embodied.bridge import BotServerClient
from embodied.console_tasks import CipherLock, SignalSprint
from embodied.signal_relay import minecraft


def control(lane, jar, java):
    port = 25700 + lane
    with minecraft(port, port + 30, jar, java, grass_world=True) as rcon:
        rcon.setup_world_rules()
        arena = ArenaManager(rcon)
        task = SignalSprint() if lane % 2 == 0 else CipherLock()
        task.setup_world(rcon, arena)
        roster, _ = task.build_roster(["Control"])
        bridge = BotServerClient(port=3300 + lane)
        try:
            bridge.start()
            bridge.req("/spawn", {"port": port, "bots": [{"id": "bot_1", "username": "Control", "team": "team1"}]})
            task.setup_teams_and_gear(rcon, roster)
            time.sleep(1)
            assert task.read(arena) == "00000"
            t0, t1 = time.monotonic(), rcon.gametime()
            state = {}
            score = None
            bits = ""
            for i, t in enumerate(task.samples):
                time.sleep(max(0, t0 + t - 3 - time.monotonic()))
                # Use only the count and our previous probes to infer the code.
                setting = "00000"
                if i in range(1, 5):
                    setting = "0" * (i - 1) + "1" + "0" * (5 - i)
                elif i >= 5:
                    setting = bits
                code = """
                for (let j=0;j<5;j++){
                  const lever=bot.blockAt(new Vec3(2,0,j-2));
                  const display=bot.blockAt(new Vec3(5,2,j-2));
                  const desired=TARGET;
                  if (String(lever.getProperties().powered)!==String(desired)){
                    await bot.activateBlock(lever);
                    await sleep(150);
                  }
                }
                """.replace("TARGET", 'display.name==="sea_lantern"' if lane % 2 == 0 else f'"{setting}"[j]==="1"')
                result = bridge.req("/exec_js/bot_1", {"code": code, "mode": "raw", "timeout_ms": 5000})
                assert result.get("ok"), result.get("error")
                time.sleep(max(0, t0 + t - time.monotonic()))
                task.on_poll(rcon, arena, time.monotonic() - t0, {}, roster, state)
                if lane % 2:
                    count = sum(arena.block_matches(5, 2, z, "minecraft:sea_lantern") for z in task.lanes)
                    assert count == state["checks"][-1]["matched"]
                    if not i:
                        score = count
                    elif i < 5:
                        bits += str(int(count > score))
                        if i == 4:
                            bits += str(5 - score - bits.count("1"))
            out = task.final_outcome(67, roster, state)
            tps = (rcon.gametime() - t1) / (time.monotonic() - t0)
            print(lane, task.task_id, out.summary, round(tps, 2), state, flush=True)
            assert (
                out.metrics["exact"] == (5 if lane % 2 else 10)
                and out.passed is True
                and out.duration_s == 67
                and out.score == out.metrics["exact"] / 10
            )
            rcon.cmd("setblock 2 0 0 minecraft:air")
            try:
                task.read(arena)
            except RuntimeError:
                pass
            else:
                raise AssertionError("Missing lever accepted")
            task.setup_world(rcon, arena)
            assert task.read(arena) == "00000"
            return dict(lane=lane, task=task.task_id, tps=round(tps, 2), checks=state["checks"])
        finally:
            bridge.stop()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--java", default="java")
    p.add_argument("--jar", type=Path, default=Path("mc_data/minecraft_server.1.21.4.jar"))
    p.add_argument("--lanes", type=int, default=2)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    with ThreadPoolExecutor(max_workers=args.lanes) as pool:
        jobs = [pool.submit(control, i, args.jar, args.java) for i in range(args.lanes)]
        values = [job.result() for job in jobs]
    if args.out:
        args.out.write_text(json.dumps(values, indent=2) + "\n")
