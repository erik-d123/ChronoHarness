"""Verify all 3 embodied tasks are 100% solvable by real scripted Mineflayer bots on MC 1.21.4."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig
from embodied.bridge import BotServerClient
from embodied.tasks import get_embodied_tasks, kit_bot

bridge = BotServerClient()
http_req = bridge.req



def spawn_for_task(rcon: MinecraftRcon, arena: ArenaManager, task, num_bots: int = 2) -> list:
    http_req("/disconnect", {})
    task.setup_world(rcon, arena)
    spawns = task.bot_spawns(num_bots)
    http_req("/spawn", {"bots": [{"id": s.bot_id, "username": s.username} for s in spawns]})
    for s in spawns:
        kit_bot(rcon, s)
        rcon.cmd(f"effect give {s.username} minecraft:saturation 999 5 true")
    time.sleep(0.8)
    return spawns


def main() -> None:
    bridge.start()
    try:
        tasks = get_embodied_tasks()
        with MinecraftRcon(RconConfig()) as rcon:
            rcon.setup_world_rules()
            arena = ArenaManager(rcon)

            # 1. Test bridge_dual_switch with 2 coordinated bots using tick barrier!
            print("\n=== Test 1: bridge_dual_switch (2 bots, tick-synced!) ===")
            t_bridge = tasks["bridge_dual_switch"]
            spawn_for_task(rcon, arena, t_bridge, 2)
            # Bot 1 bridges across x=5..11 at z=0, then goes to north lever (16,5,-4)
            r_b = http_req("/action/bot1", {"action": "bridge_to", "target_x": 13, "target_z": 0, "item": "cobblestone"})
            print("  Bot_1 bridge:", r_b)
            # Both move to their levers in parallel, then wait for shared sync_tick!
            st1 = http_req("/state/bot1")
            sync_t = st1["world_tick"] + 90
            outs = {}
            def run_bot(bid, prog):
                outs[bid] = http_req(f"/action/{bid}", prog, timeout=30.0)
            th1 = threading.Thread(target=run_bot, args=("bot1", {
                "action": "run_program",
                "steps": [
                    {"action": "move_to", "x": 15, "y": 5, "z": -4, "range": 1},
                    {"at_tick": sync_t, "action": "activate_block", "x": 16, "y": 5, "z": -4},
                ],
            }))
            th2 = threading.Thread(target=run_bot, args=("bot2", {
                "action": "run_program",
                "steps": [
                    {"action": "move_to", "x": 15, "y": 5, "z": 4, "range": 1},
                    {"at_tick": sync_t, "action": "activate_block", "x": 16, "y": 5, "z": 4},
                ],
            }))
            th1.start()
            th2.start()
            th1.join()
            th2.join()
            print("  Sync flips:", outs["bot1"].get("ok"), outs["bot2"].get("ok"))
            ts = {}
            bot_states = {"bot1": http_req("/state/bot1"), "bot2": http_req("/state/bot2")}
            t_bridge.on_tick_poll(rcon, arena, 15.0, bot_states, ts)
            res1 = t_bridge.final_score(rcon, arena, 15.0, bot_states, ts)
            print("  Result:", res1.summary)

            # 2. Test cannon_siege with 2 coordinated bots using flint_and_steel + tick sync!
            print("\n=== Test 2: cannon_siege (2 bots loading + tick-synced flint_and_steel!) ===")
            t_can = tasks["cannon_siege"]
            spawn_for_task(rcon, arena, t_can, 2)
            # Bot 1 loads 4 propellants; Bot 2 loads payload
            r_load1 = http_req("/action/bot1", {
                "action": "run_program",
                "steps": [
                    {"action": "place_block", "x": 3, "y": 0, "z": 0, "item": "tnt"},
                    {"action": "place_block", "x": 4, "y": 0, "z": 0, "item": "tnt"},
                    {"action": "place_block", "x": 5, "y": 0, "z": 0, "item": "tnt"},
                    {"action": "place_block", "x": 6, "y": 0, "z": 0, "item": "tnt"},
                ],
            })
            r_load2 = http_req("/action/bot2", {
                "action": "place_block", "x": 8, "y": 1, "z": 0, "item": "tnt"
            })
            print("  Loaded:", r_load1.get("ok"), r_load2.get("ok"))
            fire_t = http_req("/state/bot1")["world_tick"] + 25
            outs2 = {}
            def run_bot2(bid, prog):
                outs2[bid] = http_req(f"/action/{bid}", prog, timeout=30.0)
            th1 = threading.Thread(target=run_bot2, args=("bot1", {
                "action": "run_program",
                "steps": [
                    {"at_tick": fire_t, "action": "use_item_at", "x": 6, "y": 0, "z": 0, "item": "flint_and_steel"},
                    {"action": "use_item_at", "x": 5, "y": 0, "z": 0, "item": "flint_and_steel"},
                    {"action": "use_item_at", "x": 4, "y": 0, "z": 0, "item": "flint_and_steel"},
                    {"action": "use_item_at", "x": 3, "y": 0, "z": 0, "item": "flint_and_steel"},
                ],
            }))
            th2 = threading.Thread(target=run_bot2, args=("bot2", {
                "action": "run_program",
                "steps": [
                    {"at_tick": fire_t + 45, "action": "use_item_at", "x": 8, "y": 1, "z": 0, "item": "flint_and_steel"},
                ],
            }))
            th1.start()
            th2.start()
            th1.join()
            th2.join()
            print("  Fire:", outs2["bot1"].get("ok"), outs2["bot2"].get("ok"))
            time.sleep(5.5)  # wait for TNT flight & detonation!
            bot_states = {"bot1": http_req("/state/bot1"), "bot2": http_req("/state/bot2")}
            res2 = t_can.final_score(rcon, arena, 20.0, bot_states, {})
            print("  Result:", res2.summary)

            # 3. Test skybase_lava with 2 coordinated bots building a 4x4 platform at y=6!
            print("\n=== Test 3: skybase_lava (2 bots building y=6 skybase!) ===")
            t_sky = tasks["skybase_lava"]
            spawn_for_task(rcon, arena, t_sky, 2)
            outs3 = {}
            def run_bot3(bid, prog):
                outs3[bid] = http_req(f"/action/{bid}", prog, timeout=35.0)
            # Bot 1 pillars at (4,7,-1) and builds west half (x=4..5, z=-1..2)
            # Bot 2 pillars at (6,7,1) and builds east half (x=6..7, z=-1..2)
            steps1 = [{"action": "pillar_up", "target_y": 7, "item": "cobblestone"}]
            for x in (4, 5):
                for z in (-1, 0, 1, 2):
                    steps1.append({"action": "place_block", "x": x, "y": 6, "z": z, "item": "cobblestone"})
            steps2 = [{"action": "pillar_up", "target_y": 7, "item": "cobblestone"}]
            for x in (6, 7):
                for z in (1, 0, -1, 2):
                    steps2.append({"action": "place_block", "x": x, "y": 6, "z": z, "item": "cobblestone"})
            th1 = threading.Thread(target=run_bot3, args=("bot1", {"action": "run_program", "steps": steps1}))
            th2 = threading.Thread(target=run_bot3, args=("bot2", {"action": "run_program", "steps": steps2}))
            th1.start()
            th2.start()
            th1.join()
            th2.join()
            bot_states = {"bot1": http_req("/state/bot1"), "bot2": http_req("/state/bot2")}
            res3 = t_sky.final_score(rcon, arena, 25.0, bot_states, {})
            print("  Result:", res3.summary)
    finally:
        bridge.stop()


if __name__ == "__main__":
    main()
