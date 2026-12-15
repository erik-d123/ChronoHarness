"""Live 2-bot Mineflayer smoke test against our running vanilla MC 1.21.4 server."""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig
from embodied.bridge import BotServerClient



def main() -> None:
    bridge = BotServerClient()
    http_req = bridge.req
    bridge.start()
    try:
        with MinecraftRcon(RconConfig()) as rcon:
            rcon.setup_world_rules()
            arena = ArenaManager(rcon)
            arena.clear_for_live_play()
            rcon.cmd("setblock 4 0 0 minecraft:lever[face=floor,facing=east,powered=false]")

            print("Spawning Bot_1 and Bot_2 on vanilla MC 1.21.4...")
            res = http_req("/spawn", {"bots": [{"id": "bot1", "username": "Bot_1"}, {"id": "bot2", "username": "Bot_2"}]})
            print("Spawned:", res)

            # Give survival mode + items + teleport into arena
            for name, x, z in (("Bot_1", 0.5, 0.5), ("Bot_2", 2.5, 2.5)):
                rcon.cmd(f"gamemode survival {name}")
                rcon.cmd(f"clear {name}")
                rcon.cmd(f"tp {name} {x} 0.5 {z}")
                rcon.cmd(f"give {name} minecraft:cobblestone 64")
                rcon.cmd(f"effect give {name} minecraft:instant_health 1 10 true")
            time.sleep(0.8)

            st1 = http_req("/state/bot1")
            st2 = http_req("/state/bot2")
            print(f"Bot_1 state: pos={st1['pos']} tick={st1['world_tick']} inv={st1['inventory']}")
            print(f"Bot_2 state: pos={st2['pos']} tick={st2['world_tick']} teammates={st2['teammates']}")

            # Test Bot_1 pillar_up to y=4 and Bot_2 flip lever + chat
            r1 = http_req("/action/bot1", {"action": "pillar_up", "target_y": 4, "item": "cobblestone"})
            r2 = http_req("/action/bot2", {"action": "activate_block", "x": 4, "y": 0, "z": 0})
            r3 = http_req("/action/bot2", {"action": "chat", "message": "Lever flipped!"})
            lever_on = arena.block_matches(4, 0, 0, "minecraft:lever[powered=true]")
            print("Bot_1 pillar_up:", r1)
            print("Bot_2 activate_block:", r2, "| lever_on_server:", lever_on)
            print("Bot_2 chat:", r3)
            assert r1["ok"], f"pillar_up failed: {r1}"
            assert lever_on, "Lever did not flip on server!"
            print("LIVE 2-BOT MINEFLAYER SMOKE TEST PASSED!")
    finally:
        bridge.stop()


if __name__ == "__main__":
    main()
