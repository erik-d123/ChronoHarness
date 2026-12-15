"""Base task abstractions and deterministic evaluation results."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon, SimulationTrace, TickTelemetryRecorder


@dataclass(frozen=True)
class BuildBounds:
    x_min: int
    x_max: int
    y_min: int
    y_max: int
    z_min: int
    z_max: int

    def contains(self, x: int, y: int, z: int) -> bool:
        return (
            self.x_min <= x <= self.x_max
            and self.y_min <= y <= self.y_max
            and self.z_min <= z <= self.z_max
        )


@dataclass
class TaskEvalResult:
    task_id: str
    passed: bool
    summary: str
    metrics: dict[str, Any] = field(default_factory=dict)
    trace: SimulationTrace | None = None
    placement_errors: list[str] = field(default_factory=list)


class SpatioTemporalTask(ABC):
    """Abstract base class for deterministic Minecraft spatio-temporal tasks."""

    task_id: str
    family: str  # "cannons" | "redstone_timing" | "live_timing"
    mode: str    # "build" | "live"
    scored_on: str  # "tnt" | "lamp" | "minecart", picks the outcome and prediction fields fed back
    description: str
    build_bounds: BuildBounds | None = None
    forbidden_blocks: set[str] = set()
    total_ticks: int = 140
    step_size: int = 2

    @abstractmethod
    def prompt_spec(self) -> str:
        """Exact task specification shown identically to every harness configuration."""

    @abstractmethod
    def setup_environment(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        """Clear arena and construct fixed fixtures (targets, walls, lamps, rails)."""

    def validate_blocks(self, blocks: list[BlockSpec]) -> list[str]:
        """Enforce build bounds and banned blocks so agents cannot cheat."""
        errors: list[str] = []
        if self.build_bounds is None:
            return errors
        for blk in blocks:
            if not self.build_bounds.contains(blk.x, blk.y, blk.z):
                errors.append(
                    f"Out of build bounds ({self.build_bounds.x_min}..{self.build_bounds.x_max}, "
                    f"{self.build_bounds.y_min}..{self.build_bounds.y_max}, "
                    f"{self.build_bounds.z_min}..{self.build_bounds.z_max}): ({blk.x},{blk.y},{blk.z}) {blk.block}"
                )
            base = blk.base_name()
            if base in self.forbidden_blocks:
                errors.append(f"Forbidden block `{base}` at ({blk.x},{blk.y},{blk.z})")
        return errors

    @abstractmethod
    def evaluate_build(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        recorder: TickTelemetryRecorder,
        blocks: list[BlockSpec],
    ) -> TaskEvalResult:
        """Place agent blocks, trigger simulation, and score deterministically."""

    def evaluate_schedule(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        recorder: TickTelemetryRecorder,
        schedule: list[dict[str, Any]],
    ) -> TaskEvalResult:
        """Evaluate a declarative tick-schedule (used by Family 3 live tasks)."""
        raise NotImplementedError(f"Task {self.task_id} does not support schedule evaluation")
