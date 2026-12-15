"""Check Prism Relay with three physical Mineflayer clients, no model calls."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from chronoharness.mc import ArenaManager
from embodied.bridge import BotServerClient
from embodied.prism_relay import PrismRelay
from embodied.signal_relay import minecraft

# Read the live concrete reference. Hand off each column by observing whether
# the block below has appeared. Never place tiles with server commands.
SCRIPT = """
const wool = bot.inventory.items().find(i => i.name.endsWith('_wool'))
if (!wool) throw Error('No wool')
await bot.equip(wool, 'hand')
const wanted = wool.name.replace('_wool', '_concrete')
const tiles = []
for(let y=1; y<=5; y++) for(let x=0; x<6; x++){
    if(bot.blockAt(new Vec3(x-8,y,0))?.name === wanted) tiles.push([x,y])
}
for(let step=0; step<75; step++){
    let left = 0
    for(const [x,y] of tiles) {
        const cell = bot.blockAt(new Vec3(x,y,0))
        if(cell?.name === wool.name) continue
        if(cell?.name !== 'air') throw Error('Wrong tile at '+x+','+y)
        left++
        const base = bot.blockAt(new Vec3(x,y-1,0))
        if(base && base.name !== 'air') {
            PLACE
        }
    }
    if(!left) return
    await sleep(80)
}
throw Error('Missing support')
"""


def check(jar, java):
    port = 25940
    with minecraft(port, 25941, jar, java, grass_world=True) as rcon:
        rcon.setup_world_rules()
        arena = ArenaManager(rcon)
        task = PrismRelay()
        task.setup_world(rcon, arena)
        roster, _ = task.build_roster(["Cyan", "Yellow", "Magenta"])
        bridge = BotServerClient(port=3490)
        try:
            bridge.start()
            bots = [{"id": s.bot_id, "username": s.username, "team": s.team} for s in roster]
            bridge.req("/spawn", {"port": port, "bots": bots})
            time.sleep(0.6)
            task.setup_teams_and_gear(rcon, roster)
            time.sleep(1)
            start, tick = time.monotonic(), rcon.gametime()
            state = {}
            progress = []

            def wait_until(t):
                time.sleep(max(0, start + t - time.monotonic()))

            def scan(n, done=False):
                elapsed = time.monotonic() - start
                state["force_scan"] = True
                result = task.on_poll(rcon, arena, elapsed, {}, roster, state)
                out = task.final_outcome(elapsed, roster, state)
                print(out.summary, out.metrics["by_color"], f"{elapsed:.2f}s", flush=True)
                assert out.metrics["exact"] == n and out.score == n / 30
                assert out.passed == (n == 30) and result["done"] == done
                progress.append({"t": round(elapsed, 3), "exact": n})
                return out.metrics

            def place(spec, mode):
                statement = (
                    "await bot.placeBlock(base, new Vec3(0,1,0))"
                    if mode == "raw"
                    else "const reply = await skills.placeBlock(x,y,0,wool.name); if(!reply.ok) throw Error(reply.error)"
                )
                code = SCRIPT.replace("PLACE", statement)
                reply = bridge.req(f"/exec_js/{spec.bot_id}", {"code": code, "mode": mode, "timeout_ms": 12000})
                if not reply.get("ok"):
                    raise RuntimeError(f"{spec.bot_id}: {reply.get('error')}")

            idle = scan(0)
            with ThreadPoolExecutor(max_workers=3) as pool:
                for i, reveal in enumerate(task.reveal_times):
                    wait_until(reveal)
                    task.on_poll(rcon, arena, time.monotonic() - start, {}, roster, state)
                    time.sleep(0.35)
                    mode = "skills" if i % 2 else "raw"
                    jobs = [pool.submit(place, s, mode) for s in roster]
                    for job in jobs:
                        job.result()
                    wait_until(state["rows"][-1]["revealed_s"] + task.sample_delay + 0.01)
                    metrics = scan(6 * (i + 1), done=i == 4)
            assert metrics["on_time"] == 30
            elapsed = time.monotonic() - start
            tps = (rcon.gametime() - tick) / elapsed
            assert elapsed < task.time_limit_s
            # A wrong color must lose its point despite the wall remaining full.
            rcon.cmd("setblock 0 1 0 minecraft:magenta_wool")
            scan(29)
            bridge.req("/disconnect", {})
            task.setup_world(rcon, arena)
            state = {}
            start = time.monotonic()
            assert scan(0) == idle
            return {
                "task": task.task_id,
                "controller": "Scripted Mineflayer team, alternating raw and skill placements",
                "tps": round(tps, 2),
                "seconds": round(elapsed, 2),
                "progress": progress[:-1],
                "reset_exact": progress[-1]["exact"],
                **metrics,
            }
        finally:
            bridge.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", default="java")
    parser.add_argument("--jar", type=Path, default=Path("mc_data/minecraft_server.1.21.4.jar"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    summary = check(args.jar, args.java)
    print(json.dumps(summary))
    if args.out:
        args.out.write_text(json.dumps(summary, indent=2) + "\n")
