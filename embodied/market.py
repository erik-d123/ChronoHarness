"""Harvest Market. A delivery race against three real, scripted farmhands."""

from __future__ import annotations

import math
import re

from embodied.hard_tasks import HardBenchmarkTask, HardTaskOutcome
from embodied.new_tasks import SCENE, _cottage, _lamp_post, _landscape, _sign, _tree
from embodied.pvp_arenas import TeamBotSpec
from embodied.scenery import pine, ridge


class HarvestMarketTask(HardBenchmarkTask):
    task_id = "harvest_market"
    title = "Harvest Market"
    time_limit_s = 120.0
    camera_angle = (-6.5, 20.0, 0.5, -90.0, 40.0)
    ROWS = (5, 10, 15)

    def build_roster(self, llm_usernames):
        if len(llm_usernames) != 3:
            raise ValueError("Harvest Market needs three players per team")
        roster, scripts = [], []
        for i, (user, z) in enumerate(zip(llm_usernames, self.ROWS, strict=True), 1):
            roster.append(TeamBotSpec(f"bot_{i}", "red", user, (2.5, 0, -z + 0.5), [], 0xE63946))
            roster.append(TeamBotSpec(f"farm_{i}", "blue", f"Orchard_{i}", (2.5, 0, z + 0.5), [], 0x2476CF))
            scripts.append({"id": f"farm_{i}", "role": "farmer", "home": {"x": 19, "y": 0, "z": z}})
        return roster, scripts

    @staticmethod
    def windmill(rcon):
        # The two colors above the mill show which delivery is worth triple.
        for y, r in ((0, 4), (4, 3), (8, 2)):
            rcon.cmd(f"fill {32 - r} {y} {-r} {32 + r} {y + 3} {r} minecraft:white_terracotta")
            for sign in (-1, 1):
                rcon.cmd(f"fill {32 - r} {y} {sign * r} {32 - r} {y + 3} {sign * r} minecraft:spruce_log")
            rcon.cmd(f"fill {32 - r} {y + 3} {-r} {32 + r} {y + 3} {r} minecraft:dark_oak_planks")
        for r in range(4, -1, -1):
            rcon.cmd(f"fill {32 - r} {16 - r} {-r} {32 + r} {16 - r} {r} minecraft:oxidized_cut_copper")
        for dy, dz in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            for i in range(1, 7):
                y, z = 11 + dy * i, dz * i
                rcon.cmd(f"setblock 27 {y} {z} minecraft:dark_oak_log")
                if i >= 2:
                    rcon.cmd(f"fill 27 {y + dz} {z - dy} 27 {y + dz} {z} minecraft:white_wool")
        rcon.cmd("fill 26 10 -1 27 12 1 minecraft:gold_block")
        rcon.cmd("setblock 25 11 0 minecraft:sea_lantern")

    def setup_world(self, rcon, arena):
        arena.clear_arena()
        _landscape(rcon, *SCENE)
        rcon.batch(
            [
                "difficulty peaceful",
                "tick rate 20",
                "time set 2000",
                "gamerule keepInventory true",
                "gamerule doImmediateRespawn true",
                "setworldspawn 2 0 -5",
                "fill -30 0 0 60 24 0 minecraft:barrier",
                "fill -24 -1 -1 57 -1 1 minecraft:water",
            ]
        )
        ridge(rcon, -26, 26, 42, axis="z")
        for z in (-23, -16, -10, -4, 3, 9, 16, 23):
            pine(rcon, 51 + z % 3, 0, z, 12 + z % 6)
        self.windmill(rcon)
        # Half-timbered mill, with a stone water gate spanning the channel.
        for side in (-1, 1):
            z = side * 3
            rcon.cmd(f"fill 27 0 {z} 27 5 {z} minecraft:stripped_dark_oak_log")
            rcon.cmd(f"fill 24 0 {z} 24 2 {z} minecraft:stone_bricks")
            rcon.cmd(f"setblock 24 3 {z} minecraft:lantern")
        rcon.cmd("fill 24 2 -2 24 2 2 minecraft:stone_brick_slab")
        rcon.cmd("fill 25 2 -3 27 2 3 minecraft:spruce_planks")
        for x in (28, 29):
            rcon.cmd(f"fill {x} 4 -2 {x} 4 2 minecraft:dark_oak_planks")
        for s, color in ((-1, "red"), (1, "blue")):
            _cottage(rcon, 25, min(s * 5, s * 15), 33, max(s * 5, s * 15), wall="white_terracotta", roof="spruce")
            rcon.cmd(f"fill 25 0 {s * 9} 25 2 {s * 11} minecraft:air")
            ridge(rcon, -9, 40, 21, side=s)
            for x in (-4, 6, 14, 24, 34):
                _tree(rcon, x, s * 21, 5 + (x * s) % 3, "birch" if x == 14 else "oak")
            # Flush paths preserve collision heights and all six irrigation strips.
            for x, width in ((1, 2), (9, 1), (16, 1)):
                rcon.cmd(f"fill {x} -1 {s * 3} {x + width} -1 {s * 17} minecraft:packed_mud")
            for z in (8, 13):
                rcon.cmd(f"fill 1 -1 {s * z} 17 -1 {s * z} minecraft:packed_mud")
            rcon.cmd(f"fill -8 -1 {s * 2} 23 -1 {s * 2} minecraft:stone_bricks")
            rcon.cmd(f"fill -9 -1 {s * 3} 0 -1 {s * 17} minecraft:coarse_dirt")
            for x in (1, 3, 9, 16):
                for z in (4, 9, 14):
                    offset = (x + z * s) % 3
                    rcon.cmd(f"setblock {x} -1 {s * (z + offset)} minecraft:mud_bricks")
            rcon.cmd(f"fill 1 -1 {s * 18} 17 -1 {s * 18} minecraft:grass_block")
            rcon.cmd(f"fill 1 -1 {s * 3} 17 -1 {s * 3} minecraft:grass_block")
            for x in (-6, -3, 0):
                rcon.cmd(f"fill {x} -1 {s * 3} {x} -1 {s * 17} minecraft:spruce_planks")
            for x in (-3, 0):
                for z in (3, 17):
                    rcon.cmd(f"fill {x} 0 {s * z} {x} 0 {s * z} minecraft:spruce_log")
                    rcon.cmd(f"setblock {x} 1 {s * z} minecraft:lantern")
            for z in (3, 8, 13, 17):
                rcon.cmd(f"fill 22 0 {s * z} 22 3 {s * z} minecraft:stripped_spruce_log")
            for z in (5, 10, 15):
                rcon.cmd(f"fill 23 0 {s * (z - 1)} 23 0 {s * (z + 1)} minecraft:spruce_planks")
                rcon.cmd(f"setblock 23 1 {s * z} minecraft:melon")
                rcon.cmd(f"setblock 23 1 {s * (z + 1)} minecraft:pumpkin")
            for z in self.ROWS:
                c = z * s
                for x, crop in ((4, "wheat[age=7]"), (11, "beetroots[age=3]")):
                    rcon.cmd(f"fill {x} -1 {c - 1} {x + 4} -1 {c + 1} minecraft:farmland[moisture=7]")
                    rcon.cmd(f"fill {x} 0 {c - 1} {x + 4} 0 {c + 1} minecraft:{crop}")
                    rcon.cmd(f"fill {x} -1 {c + s * 2} {x + 4} -1 {c + s * 2} minecraft:water")
                rcon.cmd(f"fill 18 -1 {c - 2} 21 -1 {c + 2} minecraft:{color}_concrete")
            for z in range(3, 18):
                stripe = color if z % 2 else "white"
                rcon.cmd(f"fill 20 4 {s * z} 23 4 {s * z} minecraft:{stripe}_wool")
                rcon.cmd(f"setblock 20 3 {s * z} minecraft:{stripe}_wool")
                rcon.cmd(f"fill 22 5 {s * z} 24 5 {s * z} minecraft:{stripe}_wool")

            for z in self.ROWS:
                rcon.cmd(f"setblock 21 3 {s * z} minecraft:lantern[hanging=true]")
            _sign(rcon, 22, 0, s * 9, [color.upper(), "Market", "Auto sale"])
            for x in range(-6, 23, 4):
                rcon.cmd(f"fill {x} 0 {s * 19} {x + 2} 0 {s * 19} minecraft:oak_leaves[persistent=true]")
                rcon.cmd(f"setblock {x + 3} 0 {s * 19} minecraft:spruce_fence")
                rcon.cmd(f"setblock {x + 1} 0 {s * 18} minecraft:oxeye_daisy")
            for x in (2, 9, 16):
                _lamp_post(rcon, x, 2 * s)
        # Widen the stream in the foreground without moving its banks beside the crop rows.
        for x in range(-21, 0):
            center = round(2 * math.sin(x / 3))
            rcon.cmd(f"fill {x} -1 {min(-1, center - 2)} {x} -1 {max(1, center + 2)} minecraft:water")
        for s in (-1, 1):
            rcon.cmd(f"fill -6 -1 {s * 6} -1 -1 {s * 17} minecraft:grass_block")
            rcon.cmd(f"fill -4 -1 {s * 5} 0 -1 {s * 5} minecraft:spruce_planks")
            for z in (7, 12, 16):
                rcon.cmd(f"fill -3 0 {s * z} -2 0 {s * z} minecraft:oak_leaves[persistent=true]")
        rcon.batch(["kill @e[type=minecraft:item]", "gamerule doTileDrops true", "tick unfreeze"])

    def instructions_for(self, spec, teammates, opponents):
        return "\n".join(
            [
                f"Harvest Market. You are {spec.username}, RED with {', '.join(teammates)} against 3 scripted BLUE farmers.",
                "In 120 seconds earn at least 12 coins and strictly beat Blue. No combat. Stay on your side (negative z).",
                "Your 3 lanes center on z=-5,-10,-15, each 3 blocks wide. All crops ripe at y=0. Wheat x=4..8, beetroots x=11..15.",
                "Dig crops, walk over drops to collect. Bring them to RED floor x=18..21, z=-17..-3, y=0. Sale is automatic.",
                "Before 60s wheat sells for 3 and beetroot for 1. From 60s onward wheat sells for 1 and beetroot for 3.",
                "Price locks at delivery. Seeds and crops still in inventory at the deadline are worthless. No need to replant.",
            ]
        )

    @staticmethod
    def prices(t):
        return {"wheat": 3, "beetroot": 1} if t < 60 else {"wheat": 1, "beetroot": 3}

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state):
        coins = state.setdefault("coins", {"red": 0, "blue": 0})
        prices = self.prices(elapsed_s)
        events = []
        if state.get("prices") != prices:
            state["prices"] = prices
            crop = max(prices, key=prices.get)
            wool = "yellow" if crop == "wheat" else "magenta"
            rcon.cmd(f"fill 26 10 -1 26 12 1 minecraft:{wool}_concrete")
            events.append(f"{crop} premium at {elapsed_s:.1f}s")
            rcon.cmd(f'title @a actionbar {{"text":"{crop.upper()} now pays 3 coins!","color":"gold"}}')
            rcon.cmd("execute at @a run playsound minecraft:block.bell.use master @s ~ ~ ~ 1 1")
        for spec in roster:
            obs = bot_states.get(spec.bot_id, {})
            pos = obs.get("pos")
            side = -1 if spec.team == "red" else 1
            if not pos or not (18 <= pos["x"] < 22 and 3 <= side * math.floor(pos["z"]) <= 17 and -0.1 <= pos["y"] < 2):
                continue
            for item, price in prices.items():
                if not obs.get("inventory", {}).get(item):
                    continue
                resp = rcon.cmd(f"clear {spec.username} minecraft:{item}")
                match = re.search(r"Removed (\d+) item", resp, re.I)
                if not match:
                    if "No items" in resp:
                        continue
                    raise RuntimeError("Unrecognized market inventory response")
                count = int(match[1])
                coins[spec.team] += count * price
                # One lantern per ten coins, displayed above the team's awning.
                bars = min(15, coins[spec.team] // 10)
                if bars:
                    rcon.cmd(f"fill 20 5 {3 * side} 20 5 {(2 + bars) * side} minecraft:shroomlight")
                events.append(f"{elapsed_s:.1f}s {spec.username} sold {count} {item} for {count * price}")
                rcon.cmd(
                    f"execute at {spec.username} run particle minecraft:happy_villager ~ ~1 ~ 0.6 0.6 0.6 0 20 force"
                )
        return {
            "done": False,
            "events": events,
            "hud": {"Red": coins["red"], "Blue": coins["blue"], "Wheat": prices["wheat"], "Beet": prices["beetroot"]},
            "team_objectives": {"red": {"coins": coins, "prices": prices}},
        }

    def final_outcome(self, elapsed_s, roster, state):
        coins = state.get("coins", {"red": 0, "blue": 0})
        red, blue = coins["red"], coins["blue"]
        passed = red >= 12 and red > blue
        score = round(red / max(12, red + blue), 4)
        return HardTaskOutcome(
            self.task_id,
            passed,
            score,
            round(elapsed_s, 1),
            f"{'PASS' if passed else 'FAIL'} | Red {red} vs Blue {blue} coins",
            metrics={"coins": coins, "rival_target": 144, "initial_crop_max": 270},
        )
