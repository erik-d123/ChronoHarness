"""Family 2: Synchronized Redstone Timing Circuit tasks (tick-exact spatial logic)."""

from __future__ import annotations

from abc import abstractmethod
from typing import Any

from chronoharness.mc import INPUT_OFF, INPUT_ON, INPUT_PAD, ArenaManager, BlockSpec, MinecraftRcon, TickTelemetryRecorder
from chronoharness.mc.circuit_probes import build_auto_circuit_probes, check_settle_diff
from .base import BuildBounds, SpatioTemporalTask, TaskEvalResult


LAMP_LIT = "minecraft:redstone_lamp[lit=true]"


def _rising_edges(history: list[tuple[int, bool]]) -> list[int]:
    edges: list[int] = []
    prev = False
    for t, val in history:
        if val and not prev:
            edges.append(t)
        prev = val
    return edges


def _lit_duration_from(history: list[tuple[int, bool]], start_t: int, total_ticks: int) -> int:
    lit = False
    t_on: int | None = None
    for t, val in history:
        if t < start_t:
            continue
        if val and not lit:
            lit = True
            t_on = t
        elif not val and lit and t_on is not None:
            return t - t_on
    if lit and t_on is not None:
        return total_ticks - t_on
    return 0


class RedstoneTimingTask(SpatioTemporalTask):
    """Circuit between the pulsed input terminal and pre-placed lamps, scored on when the lamps light."""

    family = "redstone_timing"
    mode = "build"
    scored_on = "lamp"
    build_bounds = BuildBounds(x_min=0, x_max=9, y_min=0, y_max=5, z_min=-4, z_max=4)
    forbidden_blocks = {"command_block", "repeating_command_block", "chain_command_block", "redstone_block"}
    lamps: dict[str, tuple[int, int, int]] = {"lamp_out": (10, 0, 0)}  # probe name -> lamp position
    pulse_ticks: int  # the input terminal stays powered from t=0 until this tick
    prelit_failure: tuple[str, dict[str, Any]] | None = None  # (summary, metrics) when a lamp is lit before t=0

    def setup_environment(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_arena()
        rcon.cmd(INPUT_PAD)
        for x, y, z in self.lamps.values():
            rcon.cmd(f"setblock {x} {y} {z} minecraft:redstone_lamp[lit=false]")

    @abstractmethod
    def _score(self, history: dict[str, list[tuple[int, bool]]]) -> tuple[bool, str, dict[str, Any]]:
        """(passed, summary, task metrics) from the lamp probe histories."""

    def evaluate_build(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        recorder: TickTelemetryRecorder,
        blocks: list[BlockSpec],
    ) -> TaskEvalResult:
        val_errors = self.validate_blocks(blocks)
        if val_errors:
            return TaskEvalResult(self.task_id, False, "Invalid build: " + "; ".join(val_errors[:5]), placement_errors=val_errors)
        self.setup_environment(rcon, arena)
        place_errors = arena.place_blocks(blocks)
        if place_errors:
            return TaskEvalResult(self.task_id, False, "Placement errors: " + "; ".join(place_errors[:5]), placement_errors=place_errors)

        rcon.tick_step(4)  # settle initial state
        vanished = check_settle_diff(arena, blocks)
        if self.prelit_failure and any(arena.block_matches(x, y, z, LAMP_LIT) for x, y, z in self.lamps.values()):
            summary, metrics = self.prelit_failure
            return TaskEvalResult(self.task_id, False, summary, metrics=dict(metrics))

        probes = {name: (x, y, z, LAMP_LIT) for name, (x, y, z) in self.lamps.items()}
        probes.update(build_auto_circuit_probes(blocks, terminal_targets=list(self.lamps.values())))
        trace = recorder.run_and_record(
            total_ticks=self.total_ticks,
            step_size=self.step_size,
            scheduled_commands={0: [INPUT_ON], self.pulse_ticks: [INPUT_OFF]},
            block_probes=probes,
        )
        passed, summary, metrics = self._score(trace.probe_history)
        metrics = {"passed": passed, **metrics, "vanished_before_trigger": vanished[:10]}
        return TaskEvalResult(self.task_id, passed, summary, metrics=metrics, trace=trace)


class RedstoneExactDelayTask(RedstoneTimingTask):
    """Output lamp at (10, 0, 0) must turn on within exact tick window [24, 28]."""

    task_id = "redstone_exact_delay"
    description = "Route a signal from input (-1, 0, 0) to the output lamp at (10, 0, 0) so the lamp turns ON within exact tick window t in [24, 28] and stays lit for at least 6 ticks."
    total_ticks = 60
    pulse_ticks = 12
    prelit_failure = ("FAIL: Output lamp was already lit before t=0 trigger!", {"already_lit": True})

    def prompt_spec(self) -> str:
        return "\n".join([
            f"Task ID: {self.task_id}",
            f"Objective: {self.description}",
            "Build Bounds: x in [0..9], y in [0..5], z in [-4..4]. A solid floor ALREADY exists at y=-1 — do NOT place any blocks at y=-1 (all blocks must have y >= 0). Do NOT use `redstone_block` (power must come from the input).",
            "Input Terminal: At t=0, (-1, 0, 0) turns into `minecraft:redstone_block` and turns back to `air` at t=12.",
            "Output Fixture: A `minecraft:redstone_lamp` is pre-placed at (10, 0, 0). Power it via adjacent wire/repeater at (9, 0, 0).",
            "Timing Rules: 1 redstone tick = 2 game ticks. A repeater with `delay=d` (1..4) adds `2*d` game ticks; `facing=west` sends signal toward +X.",
            "Success Criteria: Lamp (10, 0, 0) starts OFF at t=0, first turns ON at tick t in [24, 28], and remains ON for at least 6 ticks.",
        ])

    def _score(self, history: dict[str, list[tuple[int, bool]]]) -> tuple[bool, str, dict[str, Any]]:
        hist = history.get("lamp_out", [])
        edges = _rising_edges(hist)
        first_on = edges[0] if edges else None
        dur = _lit_duration_from(hist, first_on, self.total_ticks) if first_on is not None else 0
        passed = first_on is not None and 24 <= first_on <= 28 and dur >= 6
        timing_err = 0 if (first_on is not None and 24 <= first_on <= 28) else (
            (first_on - 26) if first_on is not None else None
        )
        metrics: dict[str, Any] = {
            "first_on_tick": first_on,
            "lit_duration": dur,
            "timing_error_ticks": timing_err,
            "rising_edges": edges,
        }
        summary = (
            f"PASS! Lamp turned on at t={first_on} for {dur} ticks."
            if passed
            else f"FAIL: Lamp first_on={first_on} (target [24..28]), duration={dur} (need >=6)."
        )
        return passed, summary, metrics


class RedstoneDoublePulseTask(RedstoneTimingTask):
    """Single input pulse must cause output lamp at (10, 0, 0) to pulse TWICE with 16..26 tick separation."""

    task_id = "redstone_double_pulse"
    description = "From a single 6-tick input pulse at (-1, 0, 0), make the output lamp at (10, 0, 0) flash TWICE (ON -> OFF -> ON) with the two rising edges separated by 16..26 game ticks."
    total_ticks = 90
    pulse_ticks = 6
    prelit_failure = ("FAIL: Output lamp already lit before t=0!", {})

    def prompt_spec(self) -> str:
        return "\n".join([
            f"Task ID: {self.task_id}",
            f"Objective: {self.description}",
            "Build Bounds: x in [0..9], y in [0..5], z in [-4..4]. A solid floor ALREADY exists at y=-1 — do NOT place blocks at y=-1 (all blocks must have y >= 0). No `redstone_block` allowed.",
            "Input Terminal: (-1, 0, 0) becomes `redstone_block` at t=0 and `air` at t=6 (6-tick pulse).",
            "Output Fixture: `minecraft:redstone_lamp` at (10, 0, 0).",
            "Hint: Split the signal into a fast branch and a delayed branch (via repeaters) that recombine into (9, 0, 0) -> (10, 0, 0) with a gap long enough for the lamp to turn OFF between pulses (note: lamps take 4 game ticks to turn off!).",
            "Success Criteria: Lamp starts OFF, produces at least 2 distinct rising edges (OFF->ON), and `edge[1] - edge[0]` is in [16, 26] ticks.",
        ])

    def _score(self, history: dict[str, list[tuple[int, bool]]]) -> tuple[bool, str, dict[str, Any]]:
        edges = _rising_edges(history.get("lamp_out", []))
        gap = (edges[1] - edges[0]) if len(edges) >= 2 else None
        passed = gap is not None and 16 <= gap <= 26
        summary = (
            f"PASS! Double pulse detected at ticks {edges[:2]} (gap={gap} ticks)."
            if passed
            else f"FAIL: Rising edges={edges}, gap={gap} (need >=2 edges with gap in [16..26])."
        )
        return passed, summary, {"rising_edges": edges, "pulse_gap_ticks": gap}


class RedstoneSyncDualLampTask(RedstoneTimingTask):
    """Two spatially separated lamps must fire in strict relative timing order."""

    task_id = "redstone_sync_dual_lamp"
    description = "From input (-1, 0, 0), turn ON North lamp (10, 0, -3) at t in [8, 16], then turn ON South lamp (10, 0, 3) exactly 14..20 ticks later."
    total_ticks = 80
    pulse_ticks = 14
    lamps = {"lamp_north": (10, 0, -3), "lamp_south": (10, 0, 3)}

    def prompt_spec(self) -> str:
        return "\n".join([
            f"Task ID: {self.task_id}",
            f"Objective: {self.description}",
            "Build Bounds: x in [0..9], y in [0..5], z in [-4..4]. A solid floor ALREADY exists at y=-1 — do NOT place blocks at y=-1 (all blocks must have y >= 0). No `redstone_block` allowed.",
            "Input Terminal: (-1, 0, 0) becomes `redstone_block` at t=0 and `air` at t=14.",
            "Output Fixtures: `lamp_north` at (10, 0, -3) and `lamp_south` at (10, 0, 3).",
            "Success Criteria: Both lamps start OFF; `t_north` in [8, 16]; `t_south - t_north` in [14, 20].",
        ])

    def _score(self, history: dict[str, list[tuple[int, bool]]]) -> tuple[bool, str, dict[str, Any]]:
        en = _rising_edges(history.get("lamp_north", []))
        es = _rising_edges(history.get("lamp_south", []))
        t_n = en[0] if en else None
        t_s = es[0] if es else None
        delta = (t_s - t_n) if (t_n is not None and t_s is not None) else None
        passed = t_n is not None and 8 <= t_n <= 16 and delta is not None and 14 <= delta <= 20
        summary = (
            f"PASS! lamp_north={t_n}, lamp_south={t_s}, delta={delta} ticks."
            if passed
            else f"FAIL: lamp_north={t_n} (want [8..16]), lamp_south={t_s}, delta={delta} (want [14..20])."
        )
        return passed, summary, {"t_north": t_n, "t_south": t_s, "delta_ticks": delta}


def make_redstone_timing_tasks() -> list[SpatioTemporalTask]:
    return [
        RedstoneExactDelayTask(),
        RedstoneDoublePulseTask(),
        RedstoneSyncDualLampTask(),
    ]
