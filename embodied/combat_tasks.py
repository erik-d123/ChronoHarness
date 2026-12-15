"""Dynamic adversarial & combat Minecraft arenas: Nightfall Mob Siege & Skeleton Fortress Raid."""

from __future__ import annotations

from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon
from embodied.tasks import EmbodiedMatchResult, EmbodiedTask


class NightfallSiegeTask(EmbodiedTask):
    """
    KradleBench-style Midnight Mob Siege:
    Bots spawn in a fortified stone courtyard at midnight with iron swords, bows, arrows,
    iron armor, food, cobblestone, torches, and TNT + flint_and_steel.
    Three escalating waves of zombies, skeletons, and creepers attack over 90 seconds!
    """

    task_id = "nightfall_siege"
    title = "Nightfall Mob Siege (3 Escalating Waves)"
    time_limit_s = 90.0
    camera_angle = (6.5, 16.0, -14.0, 0.0, 42.0)
    spawn_armor = [("armor.chest", "iron_chestplate"), ("armor.head", "iron_helmet")]

    spawn_coords = [(5.5, 0.5, 0.5), (7.5, 0.5, -1.5), (7.5, 0.5, 2.5), (4.5, 0.5, -2.5)]
    spawn_items = [
        ("iron_sword", 1),
        ("bow", 1),
        ("arrow", 32),
        ("cooked_beef", 16),
        ("cobblestone", 64),
        ("tnt", 6),
        ("flint_and_steel", 1),
        ("torch", 8),
    ]

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty normal")
        rcon.cmd("time set 18000")  # Midnight!
        # Arena perimeter wall (x=-8..22, z=-14..14) so mobs stay in frame and fight
        rcon.cmd("fill -8 0 -14 22 4 -14 minecraft:stone_bricks")
        rcon.cmd("fill -8 0 14 22 4 14 minecraft:stone_bricks")
        rcon.cmd("fill -8 0 -14 -8 4 14 minecraft:stone_bricks")
        rcon.cmd("fill 22 0 -14 22 4 14 minecraft:stone_bricks")
        # Low partial defender bunker at center (x=3..9, z=-3..3) with open gaps
        rcon.cmd("fill 3 0 -3 9 1 -3 minecraft:cobblestone")
        rcon.cmd("fill 3 0 3 9 1 3 minecraft:cobblestone")
        rcon.cmd("setblock 3 2 -3 minecraft:torch")
        rcon.cmd("setblock 9 2 -3 minecraft:torch")
        rcon.cmd("setblock 3 2 3 minecraft:torch")
        rcon.cmd("setblock 9 2 3 minecraft:torch")

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (90s real-time midnight survival)",
            f"You are {username} (team: {team}).",
            "GEAR: iron_sword, bow + 32 arrows, cooked_beef (eat when health < 14!), 64 cobblestone, 6 TNT + flint_and_steel.",
            "THREAT: Three escalating waves of zombies, skeletons, and creepers will spawn around your courtyard (x=3..9, z=-3..3) at t=4s, t=30s, and t=58s!",
            "GOAL: Stay ALIVE until t=90s AND kill as many hostile mobs as possible! You can fight melee/ranged, fortify your bunker/pillar up, set TNT traps, eat food to heal, and coordinate via chat.",
        ])

    MOBS = ("zombie", "skeleton", "creeper")

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        events: list[str] = []
        spawned_total = task_state.get("spawned_total", 0)

        # Wave 1 at t=4s (3 zombies + 1 skeleton)
        if elapsed_s >= 4.0 and not task_state.get("wave1"):
            task_state["wave1"] = True
            for x, z, m in ((16, -5, "zombie"), (16, 0, "zombie"), (16, 5, "zombie"), (-3, 0, "skeleton")):
                rcon.cmd(f"summon minecraft:{m} {x}.5 0.5 {z}.5")
                spawned_total += 1
            events.append("WAVE 1 SPAWNED (3 zombies, 1 skeleton)!")

        # Wave 2 at t=30s (4 zombies + 2 skeletons)
        if elapsed_s >= 30.0 and not task_state.get("wave2"):
            task_state["wave2"] = True
            for x, z, m in ((18, -7, "zombie"), (18, 7, "zombie"), (-4, -6, "zombie"), (-4, 6, "zombie"), (18, 0, "skeleton"), (-4, 0, "skeleton")):
                rcon.cmd(f"summon minecraft:{m} {x}.5 0.5 {z}.5")
                spawned_total += 1
            events.append("WAVE 2 SPAWNED (4 zombies, 2 skeletons)!")

        # Wave 3 at t=58s (4 zombies + 2 skeletons + 1 creeper)
        if elapsed_s >= 58.0 and not task_state.get("wave3"):
            task_state["wave3"] = True
            for x, z, m in ((19, -8, "zombie"), (19, 8, "zombie"), (-5, -8, "zombie"), (-5, 8, "zombie"), (19, -2, "skeleton"), (-5, 2, "skeleton"), (17, 2, "creeper")):
                rcon.cmd(f"summon minecraft:{m} {x}.5 0.5 {z}.5")
                spawned_total += 1
            events.append("WAVE 3 SPAWNED (4 zombies, 2 skeletons, 1 creeper)!")

        task_state["spawned_total"] = spawned_total
        mobs_alive = sum(arena.count_entities(f"@e[type=minecraft:{mob}]") for mob in self.MOBS)
        kills_est = max(0, spawned_total - mobs_alive)
        task_state["kills"] = kills_est

        alive_bots = sum(1 for st in bot_states.values() if st.get("alive", False))
        total_bots = max(1, len(bot_states))
        if alive_bots > 0:
            task_state["last_alive_s"] = elapsed_s

        wave_num = 3 if task_state.get("wave3") else (2 if task_state.get("wave2") else (1 if task_state.get("wave1") else 0))
        return {
            "done": alive_bots == 0 and elapsed_s > 6.0,
            "passed": False,
            "events": events,
            "progress": {
                "wave": wave_num,
                "mobs_alive": mobs_alive,
                "mobs_killed": kills_est,
                "bots_alive": f"{alive_bots}/{total_bots}",
            },
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        rcon.cmd("difficulty peaceful")
        rcon.cmd("time set 6000")
        alive_bots = sum(1 for st in bot_states.values() if st.get("alive", False))
        total_bots = max(1, len(bot_states))
        kills = task_state.get("kills", 0)
        spawned = max(1, task_state.get("spawned_total", 1))
        survived_frac = min(1.0, task_state.get("last_alive_s", elapsed_s) / self.time_limit_s)
        kill_frac = min(1.0, kills / 8.0)
        # Pass if >=1 bot survives the full 90s siege AND team scored >=4 kills!
        passed = alive_bots > 0 and elapsed_s >= self.time_limit_s - 1.0 and kills >= 4
        score = round(0.5 * survived_frac + 0.35 * kill_frac + 0.15 * (alive_bots / total_bots), 3)
        summary = (
            f"PASS! Survived full 90s siege ({alive_bots}/{total_bots} alive, {kills}/{spawned} mobs killed)."
            if passed
            else f"FAIL: survived {task_state.get('last_alive_s', 0):.1f}s/{self.time_limit_s:.0f}s, {alive_bots}/{total_bots} alive, {kills}/{spawned} mobs killed."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=score,
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics={"bots_alive": alive_bots, "total_bots": total_bots, "kills": kills, "spawned": spawned},
        )


class FortressTntRaidTask(EmbodiedTask):
    """
    Hard Hybrid Combat + Ballistics Arena:
    Friendly base (x=0..11) has a stone water-trough TNT cannon bay.
    A 13-block-wide LAVA MOAT (x=13..25) separates the base from the enemy fortress (x=28..33),
    guarded by 2 armored skeleton archers on stone towers!
    Bots CANNOT walk over — they must either fire the TNT cannon over the moat OR bridge under fire and bomb the core!
    """

    task_id = "fortress_tnt_raid"
    title = "Fortress TNT Siege Across Lava Moat"
    time_limit_s = 100.0
    camera_angle = (16.0, 15.0, -19.0, 0.0, 32.0)
    spawn_armor = [("armor.chest", "iron_chestplate"), ("armor.head", "iron_helmet")]

    spawn_coords = [(4.5, 0.5, -2.5), (6.5, 0.5, 2.5), (2.5, 0.5, 2.5)]
    spawn_items = [
        ("tnt", 24),
        ("flint_and_steel", 1),
        ("cobblestone", 64),
        ("iron_sword", 1),
        ("bow", 1),
        ("arrow", 32),
        ("cooked_beef", 12),
    ]

    def __init__(self) -> None:
        self._core_blocks: list[BlockSpec] = []

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty normal")
        rcon.cmd("time set 6000")
        # Wide lava moat across x=13..25, z=-10..10 (forces TNT cannon OR bridging under skeleton fire!)
        rcon.cmd("fill 13 -1 -10 25 -1 10 minecraft:lava")
        # Pre-built water-buffered cannon bay at x=0..8, z=0
        bay = [
            BlockSpec(0, 0, 0, "stone"),
            BlockSpec(1, 0, 0, "water"),
            BlockSpec(8, 0, 0, "stone_slab[type=bottom]"),
        ]
        for x in range(0, 9):
            bay.append(BlockSpec(x, 0, -1, "stone"))
            bay.append(BlockSpec(x, 0, 1, "stone"))
        # Enemy fortress wall at x=31, y=0..7, z=-4..4
        core: list[BlockSpec] = []
        for y in range(0, 8):
            for z in range(-4, 5):
                core.append(BlockSpec(31, y, z, "red_wool"))
        self._core_blocks = core
        arena.place_blocks(bay + core)
        # Side stone towers + 2 armored skeleton archers
        rcon.cmd("fill 30 0 -5 33 5 -5 minecraft:stone_bricks")
        rcon.cmd("fill 30 0 5 33 5 5 minecraft:stone_bricks")
        rcon.cmd('summon minecraft:skeleton 31.5 6.0 -5.5 {ArmorItems:[{},{},{},{id:"minecraft:iron_helmet",count:1}],HandItems:[{id:"minecraft:bow",count:1},{}]}')
        rcon.cmd('summon minecraft:skeleton 31.5 6.0 5.5 {ArmorItems:[{},{},{},{id:"minecraft:iron_helmet",count:1}],HandItems:[{id:"minecraft:bow",count:1},{}]}')

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (100s real-time)",
            f"You are {username} (team: {team}).",
            "GEAR: 24 TNT, flint_and_steel, 64 cobblestone, iron_sword, bow + 32 arrows, cooked_beef.",
            "ARENA: Friendly cannon trough at x=0..8, y=0, z=0 (water source at (1,0,0), slab muzzle at (8,0,0)). "
            "A 13-block LAVA MOAT spans x=13..25! Across the moat stands the enemy red_wool fortress at x=31, y=0..7, z=-4..4, defended by 2 armored skeleton archers on towers at (31,6,-5) and (31,6,5).",
            "GOAL: Destroy >= 8 blocks of the enemy red_wool fortress at x=31 without wiping out your team! "
            "(Hint: load 4 propellant TNT in (3..6,0,0), 1 payload TNT at (8,1,0), light propellants first then payload ~45 ticks later — OR bridge across the moat under fire and plant TNT!)",
        ])

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        _, total, destroyed = arena.count_intact(self._core_blocks)
        hits = len(destroyed)
        alive = sum(1 for st in bot_states.values() if st.get("alive", False))
        passed = hits >= 8 and alive > 0
        task_state["hits"] = hits
        return {
            "done": passed or (alive == 0 and elapsed_s > 6.0),
            "passed": passed,
            "events": [f"FORTRESS BREACHED ({hits}/{total} blocks destroyed)!"] if passed else [],
            "progress": {"fortress_destroyed": hits, "needed": 8, "bots_alive": alive},
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        rcon.cmd("difficulty peaceful")
        poll = self.on_tick_poll(rcon, arena, elapsed_s, bot_states, task_state)
        hits = poll["progress"]["fortress_destroyed"]
        passed = poll["passed"]
        score = round(min(1.0, hits / 8.0), 3)
        summary = (
            f"PASS! Enemy fortress breached ({hits}/{len(self._core_blocks)} core blocks destroyed) in {elapsed_s:.1f}s."
            if passed
            else f"FAIL: fortress_destroyed={hits}/8 (bots_alive={poll['progress']['bots_alive']})."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=score,
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics={"fortress_destroyed": hits, "bots_alive": poll["progress"]["bots_alive"]},
        )


class ScratchCannonSiegeTask(EmbodiedTask):
    """
    Pure Scratch-Built Embodied TNT Cannon Siege:
    NO pre-built trough! Bots spawn on an empty stone platform (x=0..11) separated by an
    uncrossable wide lava moat (x=13..25) from an enemy red_wool fortress at x=30 (y=0..7, z=-4..4).
    They must collaboratively BUILD a water-buffered TNT cannon FROM SCRATCH as real players
    (stone walls, water bucket, slab muzzle, redstone/repeaters OR coordinated flint_and_steel)
    and blast >= 6 blocks of the enemy fortress at x=30!
    """

    task_id = "scratch_cannon_siege"
    title = "Scratch-Built Embodied TNT Cannon Siege"
    time_limit_s = 120.0
    camera_angle = (15.0, 14.0, -18.0, 0.0, 32.0)

    spawn_coords = [(3.5, 0.5, -2.5), (5.5, 0.5, 2.5), (7.5, 0.5, -2.5)]
    spawn_items = [
        ("stone", 64),
        ("stone_slab", 8),
        ("water_bucket", 2),
        ("tnt", 24),
        ("flint_and_steel", 1),
        ("redstone", 32),
        ("repeater", 8),
        ("stone_button", 4),
    ]

    def __init__(self) -> None:
        self._core_blocks: list[BlockSpec] = []

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty peaceful")
        rcon.cmd("time set 6000")
        # Wide lava chasm x=12..26 (blocks bridging — must use TNT cannon! We clear any cobble/stone placed in x=12..26!)
        rcon.cmd("fill 12 -1 -10 26 -1 10 minecraft:lava")
        # Enemy fortress at x=30, y=0..7, z=-4..4
        core: list[BlockSpec] = []
        for y in range(0, 8):
            for z in range(-4, 5):
                core.append(BlockSpec(30, y, z, "red_wool"))
        self._core_blocks = core
        arena.place_blocks(core)

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (120s real-time)",
            f"You are {username} (team: {team}).",
            "GEAR: 64 stone, 8 stone_slab, 2 water_bucket, 24 TNT, flint_and_steel, 32 redstone, 8 repeaters, 4 stone_button.",
            "ARENA: Empty build deck at x=0..10, y=0, z=-6..6 (solid floor at y=-1). An unbridgeable LAVA MOAT spans x=12..26 (blocks placed over the moat melt!). Enemy red_wool fortress stands at x=30, y=0..7, z=-4..4.",
            "GOAL: Collaboratively BUILD a functional water-buffered TNT cannon FROM SCRATCH on x=0..10 and fire TNT across the lava moat to destroy >= 6 blocks of the red_wool fortress at x=30!",
        ])

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        # Enforce no-bridge rule across lava moat x=12..26
        rcon.cmd("fill 12 0 -10 26 4 10 minecraft:air replace minecraft:stone")
        rcon.cmd("fill 12 0 -10 26 4 10 minecraft:air replace minecraft:cobblestone")
        _, total, destroyed = arena.count_intact(self._core_blocks)
        hits = len(destroyed)
        passed = hits >= 6
        task_state["hits"] = hits
        return {
            "done": passed,
            "passed": passed,
            "events": [f"SCRATCH CANNON HIT FORTRESS ({hits}/{total} blocks destroyed)!"] if passed else [],
            "progress": {"fortress_hits": hits, "needed": 6},
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        poll = self.on_tick_poll(rcon, arena, elapsed_s, bot_states, task_state)
        hits = poll["progress"]["fortress_hits"]
        passed = poll["passed"]
        score = round(min(1.0, hits / 6.0), 3)
        summary = (
            f"PASS! Scratch-built TNT cannon breached fortress ({hits}/{len(self._core_blocks)} blocks) in {elapsed_s:.1f}s."
            if passed
            else f"FAIL: fortress_hits={hits}/6 after {elapsed_s:.1f}s."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=score,
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics={"fortress_hits": hits},
        )


def get_combat_tasks() -> dict[str, EmbodiedTask]:
    tasks: list[EmbodiedTask] = [NightfallSiegeTask(), FortressTntRaidTask(), ScratchCannonSiegeTask()]
    return {t.task_id: t for t in tasks}
