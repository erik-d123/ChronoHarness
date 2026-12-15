"""Family 1: Ballistic TNT Cannon tasks (3D geometry + water containment + repeater timing)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from chronoharness.mc import INPUT_OFF, INPUT_ON, INPUT_PAD, ArenaManager, BlockSpec, MinecraftRcon, TickTelemetryRecorder
from chronoharness.mc.circuit_probes import build_auto_circuit_probes, check_settle_diff
from .base import BuildBounds, SpatioTemporalTask, TaskEvalResult


BLAST_PROOF_BANNED = {
    "obsidian",
    "crying_obsidian",
    "bedrock",
    "barrier",
    "netherite_block",
    "ancient_debris",
    "respawn_anchor",
    "end_portal_frame",
    "reinforced_deepslate",
    "command_block",
    "repeating_command_block",
    "chain_command_block",
    "structure_block",
}


def nearest_miss(
    detonations: list[dict[str, Any]], target: tuple[float, float, float]
) -> tuple[float | None, tuple[float, ...] | None]:
    """Distance and offset of the detonation closest to `target`, rounded to 2 places (None without detonations)."""
    tx, ty, tz = target
    best_d = float("inf")
    miss_vec = None
    for det in detonations:
        px, py, pz = det["pos"]
        d = math.sqrt((px - tx) ** 2 + (py - ty) ** 2 + (pz - tz) ** 2)
        if d < best_d:
            best_d = d
            miss_vec = (px - tx, py - ty, pz - tz)
    if miss_vec is None:
        return None, None
    return round(best_d, 2), tuple(round(v, 2) for v in miss_vec)


@dataclass
class CannonTaskConfig:
    task_id: str
    description: str
    target_x: int | None = None
    target_y_min: int = 0
    target_y_max: int = 4
    target_z_half: int = 2
    min_launch_x: float = 18.0
    wall_x: int | None = None
    wall_height: int = 0
    total_ticks: int = 160


class TntCannonTask(SpatioTemporalTask):
    """Parametric TNT cannon task with fixed input terminal at (-1, 0, 0)."""

    family = "cannons"
    mode = "build"
    scored_on = "tnt"

    def __init__(self, cfg: CannonTaskConfig) -> None:
        self.cfg = cfg
        self.task_id = cfg.task_id
        self.description = cfg.description
        self.total_ticks = cfg.total_ticks
        self.build_bounds = BuildBounds(x_min=0, x_max=10, y_min=0, y_max=6, z_min=-4, z_max=4)
        self.forbidden_blocks = set(BLAST_PROOF_BANNED)
        self._target_blocks: list[BlockSpec] = []

    def _build_target_blocks(self) -> list[BlockSpec]:
        if self.cfg.target_x is None:
            return []
        blocks: list[BlockSpec] = []
        for y in range(self.cfg.target_y_min, self.cfg.target_y_max + 1):
            for z in range(-self.cfg.target_z_half, self.cfg.target_z_half + 1):
                blocks.append(BlockSpec(self.cfg.target_x, y, z, "red_wool"))
        return blocks

    def prompt_spec(self) -> str:
        c = self.cfg
        lines = [
            f"Task ID: {self.task_id}",
            f"Objective: {c.description}",
            "Coordinate System: +X is forward (downrange), +Y is up, Z is left/right (center Z=0). A solid smooth_stone floor ALREADY exists at Y=-1 — do NOT place any blocks at y=-1 (all blocks must have y >= 0).",
            "Build Bounds: x in [0..10], y in [0..6], z in [-4..4].",
            "Forbidden Blocks: No blast-proof blocks (obsidian, bedrock, netherite_block, ancient_debris, etc.). Use normal blocks like `stone` and `water` for containment!",
            "Trigger Mechanism: At tick t=0, the harness places a `minecraft:redstone_block` at (-1, 0, 0) for 10 ticks (removed at t=10). Connect your circuit to receive power from (-1, 0, 0) (e.g., redstone_wire or stone block at (0, 0, 0)).",
            "Physics Notes (Vanilla Minecraft 1.21):",
            "- Primed TNT has an 80-tick (4.0s) fuse; water prevents TNT from breaking blocks while preserving explosion impulse.",
            "- A redstone repeater `repeater[facing=west,delay=4]` delays a signal traveling +X (note: in Minecraft, `facing` points toward the INPUT side! So a signal traveling +X enters from WEST -> use `facing=west`; `delay` in 1..4 = 2..8 game ticks).",
            "- Water flows up to 7 blocks horizontally from a source block; after block placement, the harness steps 20 ticks to let water settle before t=0 trigger.",
            "Success Criteria:",
            "- Zero non-TNT, non-water blocks of your cannon may be destroyed by explosions (no self-destruct!).",
        ]
        if c.target_x is None:
            lines.append(f"- Launch at least one TNT entity to detonate at x >= {c.min_launch_x}.")
        else:
            lines.append(
                f"- Destroy at least 1 block of the 5x5 `red_wool` target wall at x={c.target_x}, "
                f"y in [{c.target_y_min}..{c.target_y_max}], z in [{-c.target_z_half}..{c.target_z_half}]."
            )
        if c.wall_x is not None:
            lines.append(
                f"- Obstacle: An indestructible bedrock barrier wall stands at x={c.wall_x}, "
                f"y in [0..{c.wall_height - 1}], z in [-6..6]. You must arc the payload OVER it."
            )
        return "\n".join(lines)

    def setup_environment(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_arena()
        # Mark input terminal pad visually
        rcon.cmd(INPUT_PAD)
        self._target_blocks = self._build_target_blocks()
        if self._target_blocks:
            arena.place_blocks(self._target_blocks)
        if self.cfg.wall_x is not None and self.cfg.wall_height > 0:
            rcon.cmd(
                f"fill {self.cfg.wall_x} 0 -6 {self.cfg.wall_x} {self.cfg.wall_height - 1} 6 minecraft:bedrock"
            )
        # Support pillar for elevated targets so wool doesn't look floating (bedrock pedestal below y_min)
        if self.cfg.target_x is not None and self.cfg.target_y_min > 0:
            rcon.cmd(
                f"fill {self.cfg.target_x} 0 {-self.cfg.target_z_half} "
                f"{self.cfg.target_x} {self.cfg.target_y_min - 1} {self.cfg.target_z_half} minecraft:bedrock"
            )

    def evaluate_build(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        recorder: TickTelemetryRecorder,
        blocks: list[BlockSpec],
    ) -> TaskEvalResult:
        val_errors = self.validate_blocks(blocks)
        if val_errors:
            return TaskEvalResult(
                task_id=self.task_id,
                passed=False,
                summary=f"Invalid build ({len(val_errors)} rule violations): " + "; ".join(val_errors[:5]),
                placement_errors=val_errors,
                metrics={"valid_build": False},
            )

        self.setup_environment(rcon, arena)
        place_errors = arena.place_blocks(blocks)
        if place_errors:
            return TaskEvalResult(
                task_id=self.task_id,
                passed=False,
                summary=f"Minecraft setblock errors ({len(place_errors)}): " + "; ".join(place_errors[:5]),
                placement_errors=place_errors,
                metrics={"valid_build": False},
            )

        # Let water settle before firing, then check if water/gravity already washed away any blocks!
        rcon.tick_step(20)
        vanished_before_trigger = check_settle_diff(arena, blocks)
        circuit_probes = build_auto_circuit_probes(blocks)

        # Fire by pulsing redstone_block at (-1, 0, 0) for 10 ticks
        trace = recorder.run_and_record(
            total_ticks=self.total_ticks,
            step_size=self.step_size,
            scheduled_commands={0: [INPUT_ON], 10: [INPUT_OFF]},
            track_entity_types=["minecraft:tnt"],
            block_probes=circuit_probes,
        )

        # Score cannon integrity (ignore tnt & water) and detect unignited TNT blocks
        intact, total_struct, destroyed_blocks = arena.count_intact(
            blocks, ignore_names={"tnt", "water", "flowing_water", "air"}
        )
        cannon_intact = len(destroyed_blocks) == 0 and total_struct > 0
        unignited_tnt = [
            (b.x, b.y, b.z)
            for b in blocks
            if b.base_name() == "tnt" and arena.block_matches(b.x, b.y, b.z, "minecraft:tnt")
        ]

        # Compute closest detonation to target center (or farthest X)
        target_hits = 0
        target_total = len(self._target_blocks)
        miss_dist: float | None = None
        miss_vec: tuple[float, ...] | None = None

        if self.cfg.target_x is not None:
            _, _, destroyed_t = arena.count_intact(self._target_blocks)
            target_hits = len(destroyed_t)
            target = (float(self.cfg.target_x), 0.5 * (self.cfg.target_y_min + self.cfg.target_y_max), 0.0)
            # Prefer downrange payload detonations (outside build zone) when computing miss vector
            downrange_dets = [d for d in trace.detonations if d["pos"][0] > self.build_bounds.x_max]
            miss_dist, miss_vec = nearest_miss(downrange_dets if downrange_dets else trace.detonations, target)
            passed = cannon_intact and target_hits > 0
        else:
            farthest_det_x = max((d["pos"][0] for d in trace.detonations), default=0.0)
            passed = cannon_intact and farthest_det_x >= self.cfg.min_launch_x
            miss_dist = round(max(0.0, self.cfg.min_launch_x - farthest_det_x), 2)

        metrics: dict[str, Any] = {
            "valid_build": True,
            "passed": passed,
            "cannon_intact": cannon_intact,
            "cannon_blocks_destroyed": len(destroyed_blocks),
            "cannon_blocks_total": total_struct,
            "vanished_before_trigger": vanished_before_trigger[:10],
            "unignited_tnt_coords": unignited_tnt[:10],
            "destroyed_coords": [(b.x, b.y, b.z, b.base_name()) for b in destroyed_blocks[:8]],
            "target_blocks_hit": target_hits,
            "target_blocks_total": target_total,
            "max_tnt_x": round(trace.max_tnt_x, 2),
            "num_tnt_spawned": len(trace.entity_tracks),
            "miss_distance": miss_dist,
            "miss_vector": miss_vec,
        }

        if passed:
            summary = f"PASS! Cannon intact ({intact}/{total_struct}), target hit={target_hits}/{target_total}, max_x={trace.max_tnt_x:.1f}."
        else:
            reasons = []
            if not cannon_intact:
                reasons.append(f"cannon damaged ({len(destroyed_blocks)}/{total_struct} blocks destroyed)")
            if self.cfg.target_x is not None and target_hits == 0:
                reasons.append(f"target missed (0/{target_total} hit, closest miss_dist={miss_dist}, max_x={trace.max_tnt_x:.1f})")
            elif self.cfg.target_x is None and trace.max_tnt_x < self.cfg.min_launch_x:
                reasons.append(f"launch too short (max_x={trace.max_tnt_x:.1f} < {self.cfg.min_launch_x})")
            summary = "FAIL: " + "; ".join(reasons)

        return TaskEvalResult(
            task_id=self.task_id,
            passed=passed,
            summary=summary,
            metrics=metrics,
            trace=trace,
        )


def make_cannon_tasks() -> list[TntCannonTask]:
    return [
        TntCannonTask(
            CannonTaskConfig(
                task_id="cannon_safe_launch",
                description="Build a non-self-destructing TNT cannon (no blast-proof blocks) that launches a TNT payload to detonate at x >= 18.",
                target_x=None,
                min_launch_x=18.0,
                total_ticks=150,
            )
        ),
        TntCannonTask(
            CannonTaskConfig(
                task_id="cannon_range_28",
                description="Build a TNT cannon that destroys the 5x5 red_wool target wall at x=28 without damaging the cannon.",
                target_x=28,
                target_y_min=0,
                target_y_max=4,
                total_ticks=160,
            )
        ),
        TntCannonTask(
            CannonTaskConfig(
                task_id="cannon_range_42",
                description="Build a long-range TNT cannon that destroys the 5x5 red_wool target wall at x=42 without damaging the cannon.",
                target_x=42,
                target_y_min=0,
                target_y_max=4,
                total_ticks=180,
            )
        ),
        TntCannonTask(
            CannonTaskConfig(
                task_id="cannon_over_wall",
                description="Arc a TNT payload OVER the 4-block-high bedrock wall at x=18 to destroy the 5x5 target wall behind it at x=34 without damaging the cannon.",
                target_x=34,
                target_y_min=0,
                target_y_max=4,
                wall_x=18,
                wall_height=4,
                total_ticks=180,
            )
        ),
        TntCannonTask(
            CannonTaskConfig(
                task_id="cannon_elevated",
                description="Launch a TNT payload onto an elevated 5x5 target wall at x=28, y=4..8 without damaging the cannon.",
                target_x=28,
                target_y_min=4,
                target_y_max=8,
                total_ticks=170,
            )
        ),
    ]
