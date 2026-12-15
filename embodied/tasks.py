"""3 Real-Time Embodied Multi-Agent Spatio-Temporal Tasks on Vanilla Minecraft 1.21.4."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon
from embodied.spectator import Camera


@dataclass
class BotSpawnSpec:
    bot_id: str
    username: str
    spawn_pos: tuple[float, float, float]
    items: list[tuple[str, int]]
    armor: list[tuple[str, str]] = field(default_factory=list)  # (slot, item)


def kit_bot(rcon: MinecraftRcon, spec: BotSpawnSpec) -> None:
    u = spec.username
    x, y, z = spec.spawn_pos
    rcon.cmd(f"gamemode survival {u}")
    rcon.cmd(f"clear {u}")
    rcon.cmd(f"tp {u} {x} {y} {z}")
    rcon.cmd(f"effect give {u} minecraft:instant_health 1 10 true")
    for item, count in spec.items:
        rcon.cmd(f"give {u} minecraft:{item} {count}")
    for slot, item in spec.armor:
        rcon.cmd(f"item replace entity {u} {slot} with minecraft:{item}")


@dataclass
class EmbodiedMatchResult:
    task_id: str
    passed: bool
    score: float  # continuous progress [0..1]
    summary: str
    duration_s: float
    metrics: dict[str, Any] = field(default_factory=dict)


class EmbodiedTask(ABC):
    task_id: str
    title: str
    time_limit_s: float = 80.0
    camera_angle: Camera
    spawn_coords: list[tuple[float, float, float]]
    spawn_items: list[tuple[str, int]]
    spawn_armor: list[tuple[str, str]] = []

    def bot_spawns(self, num_bots: int) -> list[BotSpawnSpec]:
        """Return spawn positions and survival inventories for 1..N bots."""
        return [
            BotSpawnSpec(
                bot_id=f"bot{i + 1}",
                username=f"Bot_{i + 1}",
                spawn_pos=self.spawn_coords[i % len(self.spawn_coords)],
                items=list(self.spawn_items),
                armor=list(self.spawn_armor),
            )
            for i in range(num_bots)
        ]

    @abstractmethod
    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        """Reset arena and place task fixtures (islands, lava, levers, cannon bay, target)."""

    @abstractmethod
    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        """Task brief given identically across H0, H1, and H2 harnesses."""

    def on_tick_poll(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        elapsed_s: float,
        bot_states: dict[str, dict[str, Any]],
        task_state: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Called ~every 0.5s during the live match to trigger dynamic hazards (rising lava,
        synchronized lever timeout resets) and check early win conditions.
        Returns dict with keys: `done` (bool), `passed` (bool), `events` (list[str]), `progress` (dict).
        """
        return {"done": False, "passed": False, "events": [], "progress": {}}

    @abstractmethod
    def final_score(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        elapsed_s: float,
        bot_states: dict[str, dict[str, Any]],
        task_state: dict[str, Any],
    ) -> EmbodiedMatchResult:
        """Deterministic final automatic evaluation."""


# ---------------------------------------------------------------------------
# Task 1: Skybase vs. Rising Lava
# ---------------------------------------------------------------------------
class SkybaseLavaTask(EmbodiedTask):
    task_id = "skybase_lava"
    title = "Skybase vs. Rising Lava"
    time_limit_s = 80.0
    camera_angle = (6.5, 13.0, -10.5, 0.0, 35.0)
    lava_flood_s = 50.0
    platform_y = 6
    target_blocks_needed = 16  # 4x4+ intact elevated platform at y=6!

    spawn_coords = [(4.5, 0.5, -1.5), (6.5, 0.5, 1.5), (5.5, 0.5, 0.5)]
    spawn_items = [("cobblestone", 128)]

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        # Visual zone markers on floor (y=-1): skybase zone x=3..9, z=-3..3
        rcon.cmd("fill 3 -1 -3 9 -1 3 minecraft:gold_block")

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (Time limit: {int(self.time_limit_s)}s real-time)",
            f"You are {username} (team: {team}).",
            f"HAZARD: At t={int(self.lava_flood_s)}s, LAVA will flood the entire floor from y=0 to y=2! Anyone below y=3 will burn and die.",
            f"GOAL: Collaboratively build an elevated cobblestone SKYBASE platform at exact height y={self.platform_y} inside zone x in [3..9], z in [-3..3]:",
            f"  1. At least {self.target_blocks_needed} cobblestone blocks placed at y={self.platform_y} inside x in [3..9], z in [-3..3].",
            f"  2. ALL teammates must be ALIVE and standing on top of the skybase (y >= {self.platform_y + 1}, x in [3..9], z in [-3..3]).",
            "TIP: Use `pillar_up` with `target_y: 7` (standing at y=7 places blocks up to y=6!), then use `place_block` at y=6 to expand adjacent platform tiles around your pillar!",
        ])

    def _count_skybase_blocks(self, arena: ArenaManager) -> tuple[int, list[tuple[int, int]]]:
        coords: list[tuple[int, int]] = []
        for x in range(3, 10):
            for z in range(-3, 4):
                if arena.block_matches(x, self.platform_y, z, "minecraft:cobblestone"):
                    coords.append((x, z))
        return len(coords), coords

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        events: list[str] = []
        # Trigger rising lava flood at t=50s!
        if elapsed_s >= self.lava_flood_s and not task_state.get("lava_flooded"):
            task_state["lava_flooded"] = True
            rcon.cmd("fill -2 0 -8 14 2 8 minecraft:lava replace minecraft:air")
            events.append(f"HAZARD at t={elapsed_s:.1f}s: LAVA FLOODED y=0..2!")

        n_blocks, placed_xz = self._count_skybase_blocks(arena)
        all_alive = all(st.get("alive", False) for st in bot_states.values()) and len(bot_states) > 0
        all_safe = all(
            st.get("alive", False)
            and st.get("pos") is not None
            and st["pos"]["y"] >= self.platform_y + 0.8
            and 2.5 <= st["pos"]["x"] <= 9.8
            and -3.5 <= st["pos"]["z"] <= 3.8
            for st in bot_states.values()
        )
        task_state["skybase_blocks"] = n_blocks
        task_state["placed_xz"] = placed_xz
        task_state["all_safe"] = all_safe

        passed = n_blocks >= self.target_blocks_needed and all_safe and all_alive
        return {
            "done": passed or (not all_alive and elapsed_s > self.lava_flood_s),
            "passed": passed,
            "events": events,
            "progress": {
                "skybase_blocks": n_blocks,
                "needed": self.target_blocks_needed,
                "placed_xz": placed_xz,
                "lava_flooded": bool(task_state.get("lava_flooded")),
                "lava_in_s": round(max(0.0, self.lava_flood_s - elapsed_s), 1),
                "all_safe_on_skybase": all_safe,
            },
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        poll = self.on_tick_poll(rcon, arena, elapsed_s, bot_states, task_state)
        prog = poll["progress"]
        n_blocks = prog["skybase_blocks"]
        all_safe = prog["all_safe_on_skybase"]
        passed = poll["passed"]
        score = min(1.0, 0.7 * min(1.0, n_blocks / self.target_blocks_needed) + (0.3 if all_safe else 0.0))
        summary = (
            f"PASS! Skybase built ({n_blocks}/{self.target_blocks_needed} blocks at y={self.platform_y}) and all bots safe in {elapsed_s:.1f}s."
            if passed
            else f"FAIL: skybase_blocks={n_blocks}/{self.target_blocks_needed}, all_safe={all_safe}."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=round(score, 3),
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics={
                "skybase_blocks": n_blocks,
                "needed": self.target_blocks_needed,
                "all_safe": all_safe,
                "lava_flooded": prog["lava_flooded"],
            },
        )


# ---------------------------------------------------------------------------
# Task 2: Bridge & Synchronized Dual-Switch
# ---------------------------------------------------------------------------
class BridgeDualSwitchTask(EmbodiedTask):
    task_id = "bridge_dual_switch"
    title = "Lava Chasm Bridge & Synchronized Dual-Switch"
    time_limit_s = 80.0
    camera_angle = (9.5, 14.0, -13.5, 0.0, 35.0)
    sync_window_s = 2.0  # Both levers must be flipped within 2.0s of each other!

    spawn_coords = [(2.5, 5.5, -1.5), (2.5, 5.5, 1.5), (1.5, 5.5, 0.5)]
    spawn_items = [("cobblestone", 64)]

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        # Lava floor across chasm x=5..11
        rcon.cmd("fill 5 0 -6 11 1 6 minecraft:lava")
        # West start island x=0..4, y=4
        rcon.cmd("fill 0 0 -4 4 4 4 minecraft:stone")
        # East target island x=12..18, y=4
        rcon.cmd("fill 12 0 -5 18 4 5 minecraft:stone")
        # Two separated levers 8 blocks apart on East island!
        rcon.cmd("setblock 16 5 -4 minecraft:lever[face=floor,facing=west,powered=false]")
        rcon.cmd("setblock 16 5 4 minecraft:lever[face=floor,facing=west,powered=false]")
        rcon.cmd("setblock 16 4 -4 minecraft:emerald_block")
        rcon.cmd("setblock 16 4 4 minecraft:emerald_block")

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (Time limit: {int(self.time_limit_s)}s real-time)",
            f"You are {username} (team: {team}).",
            "ARENA: You start on the West stone island (x=0..4, y=5, z=-4..4). A lava chasm spans x=5..11. The East stone island is at x=12..18, y=5, z=-5..5.",
            "GOAL:",
            "  1. Bridge safely across the lava chasm from x=4 to x=12 at y=4 (standing at y=5) using `bridge_to` with `target_x: 13, target_z: 0` (or walk over a teammate's completed bridge!).",
            "  2. Flip BOTH levers on the East island — `lever_north` at (16, 5, -4) and `lever_south` at (16, 5, 4) — WITHIN THE SAME 2.0-SECOND (40-tick) WINDOW!",
            "MECHANIC: If only one lever is flipped, it AUTOMATICALLY RESETS OFF after 2.0 seconds unless the second lever is also flipped in time!",
        ])

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        events: list[str] = []
        now = time.monotonic()
        n_on = arena.block_matches(16, 5, -4, "minecraft:lever[powered=true]")
        s_on = arena.block_matches(16, 5, 4, "minecraft:lever[powered=true]")

        if n_on and not task_state.get("north_flipped_at"):
            task_state["north_flipped_at"] = now
            events.append(f"t={elapsed_s:.1f}s: lever_north flipped ON!")
        if s_on and not task_state.get("south_flipped_at"):
            task_state["south_flipped_at"] = now
            events.append(f"t={elapsed_s:.1f}s: lever_south flipped ON!")

        # Check synchronized win!
        if n_on and s_on:
            dt = abs((task_state.get("north_flipped_at") or now) - (task_state.get("south_flipped_at") or now))
            task_state["sync_delta_s"] = round(dt, 2)
            if dt <= self.sync_window_s + 0.35:
                task_state["synced_win"] = True
                return {
                    "done": True,
                    "passed": True,
                    "events": events + [f"SYNCED WIN! Both levers flipped within {dt:.2f}s!"],
                    "progress": {"lever_north": True, "lever_south": True, "sync_delta_s": round(dt, 2)},
                }

        # Auto-reset a solo lever after sync_window_s!
        if n_on and not s_on and task_state.get("north_flipped_at") and (now - task_state["north_flipped_at"] > self.sync_window_s):
            rcon.cmd("setblock 16 5 -4 minecraft:lever[face=floor,facing=west,powered=false]")
            task_state["north_flipped_at"] = None
            task_state["timeouts"] = task_state.get("timeouts", 0) + 1
            events.append(f"t={elapsed_s:.1f}s: lever_north TIMED OUT & RESET OFF (partner didn't flip within {self.sync_window_s}s)!")
            n_on = False
        if s_on and not n_on and task_state.get("south_flipped_at") and (now - task_state["south_flipped_at"] > self.sync_window_s):
            rcon.cmd("setblock 16 5 4 minecraft:lever[face=floor,facing=west,powered=false]")
            task_state["south_flipped_at"] = None
            task_state["timeouts"] = task_state.get("timeouts", 0) + 1
            events.append(f"t={elapsed_s:.1f}s: lever_south TIMED OUT & RESET OFF (partner didn't flip within {self.sync_window_s}s)!")
            s_on = False

        # Count bridge blocks across x=5..11 at y=4
        bridge_cols = 0
        for x in range(5, 12):
            if any(arena.block_matches(x, 4, z, "minecraft:cobblestone") for z in range(-3, 4)):
                bridge_cols += 1
        east_bots = sum(1 for st in bot_states.values() if st.get("alive") and st.get("pos") and st["pos"]["x"] >= 11.5)
        task_state["bridge_cols"] = bridge_cols
        task_state["east_bots"] = east_bots

        all_dead = all(not st.get("alive", False) for st in bot_states.values()) and len(bot_states) > 0
        return {
            "done": all_dead,
            "passed": False,
            "events": events,
            "progress": {
                "bridge_progress": f"{bridge_cols}/7 columns",
                "bots_on_east_island": east_bots,
                "lever_north": n_on,
                "lever_south": s_on,
                "desync_resets": task_state.get("timeouts", 0),
            },
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        passed = bool(task_state.get("synced_win", False))
        bc = task_state.get("bridge_cols", 0)
        eb = task_state.get("east_bots", 0)
        score = 1.0 if passed else min(0.8, 0.4 * (bc / 7.0) + 0.2 * min(1, eb) + (0.2 if task_state.get("timeouts", 0) > 0 else 0.0))
        summary = (
            f"PASS! Bridged chasm and synced both levers (delta={task_state.get('sync_delta_s')}s) in {elapsed_s:.1f}s."
            if passed
            else f"FAIL: bridge={bc}/7 cols, bots_on_east={eb}, desync_resets={task_state.get('timeouts', 0)}."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=round(score, 3),
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics={
                "bridge_cols": bc,
                "bots_on_east": eb,
                "desync_resets": task_state.get("timeouts", 0),
                "sync_delta_s": task_state.get("sync_delta_s"),
            },
        )


# ---------------------------------------------------------------------------
# Task 3: Coordinated Embodied TNT Cannon Siege
# ---------------------------------------------------------------------------
class CannonSiegeTask(EmbodiedTask):
    task_id = "cannon_siege"
    title = "Coordinated Embodied TNT Cannon Siege"
    time_limit_s = 85.0
    camera_angle = (16.0, 12.0, -18.0, 0.0, 26.0)
    target_x = 32

    spawn_coords = [(4.5, 0.5, -2.5), (7.5, 0.5, 2.5), (2.5, 0.5, -2.5)]
    spawn_items = [("tnt", 16), ("flint_and_steel", 1), ("cobblestone", 16)]

    def __init__(self) -> None:
        self._struct_blocks: list[BlockSpec] = []
        self._target_blocks: list[BlockSpec] = []

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        # Build stone water trough at x=0..8, z=0 with walls at z=-1,+1 and slab at (8,0,0)
        struct = [
            BlockSpec(0, 0, 0, "stone"),
            BlockSpec(1, 0, 0, "water"),
            BlockSpec(8, 0, 0, "stone_slab[type=bottom]"),
        ]
        for x in range(0, 9):
            struct.append(BlockSpec(x, 0, -1, "stone"))
            struct.append(BlockSpec(x, 0, 1, "stone"))
        self._struct_blocks = struct

        # Enemy fortified wall & skybase target at x=32, y=0..7, z=-4..4 (catches 3-4 propellant arcs cleanly!)
        target = []
        for y in range(0, 8):
            for z in range(-4, 5):
                target.append(BlockSpec(self.target_x, y, z, "red_wool"))
        self._target_blocks = target
        arena.place_blocks(struct + target)

    def task_instructions(self, username: str, all_usernames: list[str]) -> str:
        team = ", ".join(all_usernames)
        return "\n".join([
            f"TASK: {self.title} (Time limit: {int(self.time_limit_s)}s real-time)",
            f"You are {username} (team: {team}). You have TNT and flint_and_steel.",
            f"ARENA: A stone water-buffered TNT cannon trough sits at x=0..8, y=0, z=0 (water source at (1,0,0) flowing +X; bottom slab muzzle at (8,0,0)). Enemy 9x8 red_wool fortress stands at x={self.target_x}, y=0..7, z=-4..4.",
            "GOAL: Load and fire the cannon as real players to destroy >= 1 block of the enemy fortress at x=32 WITHOUT destroying the stone cannon trough:",
            "  1. Load 4 propellant TNT blocks into the flowing water channel at (3,0,0), (4,0,0), (5,0,0), (6,0,0) (do NOT overwrite the water source at (1,0,0)!) AND place 1 payload TNT on top of the muzzle slab at (8,1,0).",
            "  2. Synchronize ignition using `use_item_at` with `flint_and_steel`: ignite the 4 propellants FIRST at tick T (all 4 within ~10 ticks so they detonate together at T+80!), then ignite the payload at (8,1,0) ~40-55 ticks LATER (at T+45) so it launches cleanly into the fortress at x=32!",
            "  3. Stand clear on the outside catwalk (z=-2 or z=+2) — keep the stone trough intact!",
        ])

    def on_tick_poll(self, rcon, arena, elapsed_s, bot_states, task_state) -> dict[str, Any]:
        _, total_t, destroyed_t = arena.count_intact(self._target_blocks)
        target_hits = len(destroyed_t)
        _, total_s, destroyed_s = arena.count_intact(self._struct_blocks, ignore_names={"water", "air"})
        cannon_intact = len(destroyed_s) == 0

        # Count currently loaded TNT blocks in trough & muzzle
        prop_loaded = sum(1 for x in (3, 4, 5, 6, 7) if arena.block_matches(x, 0, 0, "minecraft:tnt"))
        payload_loaded = arena.block_matches(8, 1, 0, "minecraft:tnt")

        task_state["target_hits"] = target_hits
        task_state["cannon_destroyed"] = len(destroyed_s)
        passed = target_hits > 0 and cannon_intact
        return {
            "done": passed,
            "passed": passed,
            "events": [f"TARGET HIT ({target_hits}/{total_t} destroyed)!"] if passed else [],
            "progress": {
                "propellant_loaded": prop_loaded,
                "payload_loaded": payload_loaded,
                "target_hits": target_hits,
                "cannon_blocks_destroyed": len(destroyed_s),
            },
        }

    def final_score(self, rcon, arena, elapsed_s, bot_states, task_state) -> EmbodiedMatchResult:
        poll = self.on_tick_poll(rcon, arena, elapsed_s, bot_states, task_state)
        prog = poll["progress"]
        passed = poll["passed"]
        hits = prog["target_hits"]
        dmg = prog["cannon_blocks_destroyed"]
        score = 1.0 if passed else min(0.7, 0.1 * prog["propellant_loaded"] + (0.2 if prog["payload_loaded"] else 0.0))
        total_t = len(self._target_blocks)
        summary = (
            f"PASS! Enemy fortress hit ({hits}/{total_t} blocks destroyed), cannon intact in {elapsed_s:.1f}s."
            if passed
            else f"FAIL: target_hits={hits}/{total_t}, cannon_damaged={dmg}, prop_loaded={prog['propellant_loaded']}, payload_loaded={prog['payload_loaded']}."
        )
        return EmbodiedMatchResult(
            task_id=self.task_id,
            passed=passed,
            score=round(score, 3),
            summary=summary,
            duration_s=round(elapsed_s, 1),
            metrics=prog,
        )


def get_embodied_tasks() -> dict[str, EmbodiedTask]:
    tasks: list[EmbodiedTask] = [
        SkybaseLavaTask(),
        BridgeDualSwitchTask(),
        CannonSiegeTask(),
    ]
    return {t.task_id: t for t in tasks}
