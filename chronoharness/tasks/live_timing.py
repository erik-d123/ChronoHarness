"""Family 3: Live Time-Sensitive Control tasks (isolating LLM latency vs. Tick-Schedule Runtime)."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon, SimulationTrace, TickTelemetryRecorder
from .base import SpatioTemporalTask, TaskEvalResult
from .cannons import nearest_miss


class LiveTask(SpatioTemporalTask):
    """Pre-built arena driven by timed actions, either a tick schedule or turn-by-turn live control."""

    family = "live_timing"
    mode = "live"
    track_entity_types: list[str]
    start_commands: list[str] = []  # run at t=0 of every trial

    @abstractmethod
    def action_to_commands(self, action: dict[str, Any]) -> dict[int, list[str]]:
        """Translate a high-level action dict into vanilla Minecraft RCON commands, keyed by ticks after the action."""

    @abstractmethod
    def score_after_trace(self, arena: ArenaManager, trace: SimulationTrace) -> TaskEvalResult:
        """Score a finished trial from the arena's final state and the recorded trace."""

    def _in_firing_order(self, schedule: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Order in which schedule items are turned into commands (as submitted unless a task overrides it)."""
        return schedule

    def evaluate_build(self, rcon, arena, recorder, blocks) -> TaskEvalResult:
        raise NotImplementedError("Use evaluate_schedule for live tasks")

    def evaluate_schedule(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        recorder: TickTelemetryRecorder,
        schedule: list[dict[str, Any]],
    ) -> TaskEvalResult:
        self.setup_environment(rcon, arena)
        sched_cmds: dict[int, list[str]] = {0: list(self.start_commands)} if self.start_commands else {}
        for item in self._in_firing_order(schedule):
            t = max(0, min(self.total_ticks, int(item.get("at_tick", 0))))
            for delay, cmds in self.action_to_commands(item).items():
                sched_cmds.setdefault(min(self.total_ticks, t + delay), []).extend(cmds)

        trace = recorder.run_and_record(
            total_ticks=self.total_ticks,
            step_size=self.step_size,
            scheduled_commands=sched_cmds,
            track_entity_types=self.track_entity_types,
        )
        return self.score_after_trace(arena, trace)


@dataclass
class LiveManualCannonConfig:
    task_id: str
    description: str
    target_x: int
    target_y_min: int = 0
    target_y_max: int = 4
    propellant_xs: tuple[int, ...] = (2, 3, 4, 5, 6)
    trough_y: int = 0
    total_ticks: int = 160


class LiveManualCannonTask(LiveTask):
    """
    Pre-built water-buffered stone trough with NO redstone.
    The agent must ignite propellant TNT(s) and payload TNT at exact ticks via runtime actions.
    Under H0 (real-time sync loop), LLM inference latency consumes game ticks at 20 TPS!
    Under H3 (Tick-Schedule Runtime), the agent submits a declarative tick schedule executed at 1-tick precision.
    """

    scored_on = "tnt"
    track_entity_types = ["minecraft:tnt"]

    def __init__(self, cfg: LiveManualCannonConfig) -> None:
        self.cfg = cfg
        self.task_id = cfg.task_id
        self.description = cfg.description
        self.total_ticks = cfg.total_ticks
        self._struct_blocks: list[BlockSpec] = []
        self._target_blocks: list[BlockSpec] = []

    def _build_fixture(self) -> tuple[list[BlockSpec], list[BlockSpec]]:
        y0 = self.cfg.trough_y
        muzzle_x = max(self.cfg.propellant_xs) + 2
        struct: list[BlockSpec] = [BlockSpec(0, y0, 0, "stone")]
        for x in range(0, muzzle_x + 1):
            struct.append(BlockSpec(x, y0, -1, "stone"))
            struct.append(BlockSpec(x, y0, 1, "stone"))
            if y0 > 0:
                # Floor under elevated trough
                struct.append(BlockSpec(x, y0 - 1, 0, "stone"))
        struct.append(BlockSpec(muzzle_x, y0, 0, "stone_slab[type=bottom]"))
        struct.append(BlockSpec(1, y0, 0, "water"))
        # Empty water trough (propellants are loaded/ignited on command); payload rests on muzzle slab
        tnt_blocks = [BlockSpec(muzzle_x, y0 + 1, 0, "tnt")]

        target: list[BlockSpec] = []
        for y in range(self.cfg.target_y_min, self.cfg.target_y_max + 1):
            for z in range(-2, 3):
                target.append(BlockSpec(self.cfg.target_x, y, z, "red_wool"))
        return struct + tnt_blocks, target

    def prompt_spec(self) -> str:
        y0 = self.cfg.trough_y
        muzzle_x = max(self.cfg.propellant_xs) + 2
        px_str = ", ".join(f"({x},{y0},0)" for x in self.cfg.propellant_xs)
        return "\n".join([
            f"Task ID: {self.task_id}",
            f"Objective: {self.description}",
            f"Pre-built Arena: A water-filled stone cannon trough sits at x=0..{muzzle_x}, y={y0}, z=0 (water source at (1,{y0},0), slab muzzle at ({muzzle_x},{y0},0)).",
            f"Loaded TNT blocks: Propellant slots at {px_str}; Payload TNT on muzzle slab at ({muzzle_x},{y0 + 1},0).",
            f"Target: 5x{self.cfg.target_y_max - self.cfg.target_y_min + 1} `red_wool` target at x={self.cfg.target_x}, y={self.cfg.target_y_min}..{self.cfg.target_y_max}, z=-2..2.",
            "Available Actions:",
            "- `ignite_propellant`: ignites N propellant blocks (`count`: 1.." + str(len(self.cfg.propellant_xs)) + ") simultaneously in the trough.",
            "- `ignite_payload`: ignites the payload TNT on the muzzle slab.",
            "Physics Reminder: Primed TNT explodes 80 ticks (4.0s) after ignition. If payload is lit early (e.g. t=10..25), it explodes mid-air (airburst); if lit after t=80, propellant explodes before payload is primed!",
            "Success Criteria: Destroy >=1 block of the target without damaging the stone trough.",
        ])

    def setup_environment(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_arena()
        self._struct_blocks, self._target_blocks = self._build_fixture()
        arena.place_blocks(self._struct_blocks + self._target_blocks)
        rcon.tick_step(20)  # settle water

    def action_to_commands(self, action: dict[str, Any]) -> dict[int, list[str]]:
        y0 = self.cfg.trough_y
        muzzle_x = max(self.cfg.propellant_xs) + 2
        name = action.get("action", "")
        cmds: list[str] = []
        if name == "ignite_propellant":
            count = int(action.get("count", len(self.cfg.propellant_xs)))
            count = max(1, min(count, len(self.cfg.propellant_xs)))
            chosen_xs = list(self.cfg.propellant_xs)[-count:]
            for x in chosen_xs:
                cmds.append(f"summon minecraft:tnt {x}.5 {y0}.0 0.5 {{fuse:80}}")
        elif name == "ignite_payload":
            cmds.append(f"setblock {muzzle_x} {y0 + 1} 0 minecraft:air")
            cmds.append(f"summon minecraft:tnt {muzzle_x}.5 {y0 + 0.55:.2f} 0.5 {{fuse:80}}")
        return {0: cmds} if cmds else {}

    def score_after_trace(self, arena: ArenaManager, trace: SimulationTrace) -> TaskEvalResult:
        intact, total_struct, destroyed = arena.count_intact(
            self._struct_blocks, ignore_names={"tnt", "water", "air"}
        )
        cannon_intact = len(destroyed) == 0
        _, target_total, destroyed_t = arena.count_intact(self._target_blocks)
        target_hits = len(destroyed_t)

        target = (float(self.cfg.target_x), 0.5 * (self.cfg.target_y_min + self.cfg.target_y_max), 0.0)
        miss_dist, miss_vec = nearest_miss(trace.detonations, target)
        passed = cannon_intact and target_hits > 0
        metrics = {
            "passed": passed,
            "cannon_intact": cannon_intact,
            "cannon_blocks_destroyed": len(destroyed),
            "target_blocks_hit": target_hits,
            "target_blocks_total": target_total,
            "max_tnt_x": round(trace.max_tnt_x, 2),
            "miss_distance": miss_dist,
            "miss_vector": miss_vec,
        }
        summary = (
            f"PASS! Target hit ({target_hits}/{target_total}), trough intact."
            if passed
            else f"FAIL: target_hits={target_hits}/{target_total}, cannon_destroyed={len(destroyed)}, miss_dist={miss_dist}, max_x={trace.max_tnt_x:.1f}."
        )
        return TaskEvalResult(self.task_id, passed, summary, metrics=metrics, trace=trace)


class LiveMinecartGateTask(LiveTask):
    """
    A minecart launches from x=0 along powered rails toward x=28.
    An iron gate at x=18 blocks the track; `open_gate` opens it for ONLY 10 ticks!
    The agent must time `open_gate` so the moving minecart passes through x=18 and reaches x>=24.
    """

    task_id = "live_minecart_gate"
    scored_on = "minecart"
    description = "A minecart launches at t=0 from x=0 along a powered rail track toward x=28. Trigger `open_gate` (stays open for only 10 ticks, usable once!) at the exact tick window so the minecart passes through the gate at x=18 and reaches x >= 24."

    total_ticks = 90
    track_entity_types = ["minecraft:minecart"]
    start_commands = ["summon minecraft:minecart 1.5 0.2 0.5 {Motion:[0.4d,0.0d,0.0d]}"]
    _gate_used = False

    def prompt_spec(self) -> str:
        return "\n".join([
            f"Task ID: {self.task_id}",
            f"Objective: {self.description}",
            "Track Layout: Powered rails from x=0..28 along y=0, z=0 (redstone blocks underneath floor keep rails powered). A solid stopper gate blocks (18, 0, 0) and (18, 1, 0).",
            "Entity: A minecart spawns at (1.5, 0.2, 0.5) with initial velocity +X at t=0 (powered rail top speed in Minecraft is ~8 blocks/sec = 0.4 blocks/tick).",
            "Available Action: `open_gate` (ONE use per trial) — opens the gate at x=18 for exactly 10 ticks, then slams it shut again!",
            "Success Criteria: Minecart passes through x=18 and reaches x >= 24.",
        ])

    def setup_environment(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_arena()
        self._gate_used = False
        # Power rails from beneath
        rcon.cmd("fill 0 -1 0 28 -1 0 minecraft:redstone_block")
        rcon.cmd("setblock 0 0 0 minecraft:stone")  # backstop
        for x in range(1, 29):
            if x == 18:
                continue
            rcon.cmd(f"setblock {x} 0 0 minecraft:powered_rail[shape=east_west,powered=true]")
        # Closed gate at x=18
        rcon.cmd("setblock 18 0 0 minecraft:iron_block")
        rcon.cmd("setblock 18 1 0 minecraft:iron_block")

    def action_to_commands(self, action: dict[str, Any]) -> dict[int, list[str]]:
        # Only honor the FIRST open_gate action of a trial (single-use gate!), it shuts again 10 ticks later
        if action.get("action") != "open_gate" or self._gate_used:
            return {}
        self._gate_used = True
        return {
            0: [
                "setblock 18 0 0 minecraft:powered_rail[shape=east_west,powered=true]",
                "setblock 18 1 0 minecraft:air",
            ],
            10: [
                "setblock 18 0 0 minecraft:iron_block",
                "setblock 18 1 0 minecraft:iron_block",
            ],
        }

    def _in_firing_order(self, schedule: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # the earliest open_gate is the one that counts
        return sorted(schedule, key=lambda d: int(d.get("at_tick", 0)))

    def score_after_trace(self, arena: ArenaManager, trace: SimulationTrace) -> TaskEvalResult:
        max_x = 0.0
        for snaps in trace.entity_tracks.values():
            for s in snaps:
                if s.pos[0] > max_x:
                    max_x = s.pos[0]
        passed = max_x >= 24.0
        metrics = {"passed": passed, "max_minecart_x": round(max_x, 2)}
        summary = (
            f"PASS! Minecart cleared gate and reached x={max_x:.1f}."
            if passed
            else f"FAIL: Minecart stopped at max_x={max_x:.1f} (needed >= 24.0; gate at x=18)."
        )
        return TaskEvalResult(self.task_id, passed, summary, metrics=metrics, trace=trace)


def make_live_timing_tasks() -> list[SpatioTemporalTask]:
    return [
        LiveManualCannonTask(
            LiveManualCannonConfig(
                task_id="live_manual_cannon_30",
                description="Manually ignite propellant and payload TNT in the pre-built trough at the exact ticks needed to destroy the target wall at x=30.",
                target_x=30,
                target_y_min=0,
                target_y_max=4,
                propellant_xs=(2, 3, 4, 5, 6),
                trough_y=0,
                total_ticks=160,
            )
        ),
        LiveManualCannonTask(
            LiveManualCannonConfig(
                task_id="live_manual_airburst",
                description="Trigger a mid-air airburst! Manually time propellant and payload ignition so the payload detonates IN MID-AIR right at the floating 5x3 target at x=22, y=2..4 (letting it hit the floor misses).",
                target_x=22,
                target_y_min=2,
                target_y_max=4,
                propellant_xs=(2, 3, 4, 5, 6),
                trough_y=0,
                total_ticks=160,
            )
        ),
        LiveMinecartGateTask(),
    ]
