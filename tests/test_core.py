"""Offline unit tests for ChronoHarness ACI, linter, causal trace, surprise diff, and task specs."""

from __future__ import annotations

from chronoharness.harness.causal_debugger import format_causal_trace
from chronoharness.harness.llm_client import extract_json_object
from chronoharness.harness.predict_reconcile import compute_surprise_diff, run_python_scratchpad
from chronoharness.harness.spatial_view import lint_build, render_ascii_slices
from chronoharness.mc import BlockSpec, CausalEvent, EntitySnapshot, SimulationTrace
from chronoharness.tasks import get_all_tasks, get_task_map
from chronoharness.tasks.base import TaskEvalResult


def test_task_registry_and_validation() -> None:
    tasks = get_all_tasks()
    assert len(tasks) == 11, f"Expected 11 tasks, got {len(tasks)}"
    tmap = get_task_map()
    cannon = tmap["cannon_range_28"]
    assert "x=28" in cannon.prompt_spec()
    # Forbidden obsidian must be rejected
    errs = cannon.validate_blocks([BlockSpec(0, 0, 0, "obsidian")])
    assert any("Forbidden" in e for e in errs)
    # Out-of-bounds placement must be rejected
    errs_oob = cannon.validate_blocks([BlockSpec(28, 1, 0, "tnt")])
    assert any("Out of build bounds" in e for e in errs_oob)


def test_spatial_view_and_linter() -> None:
    cannon = get_task_map()["cannon_safe_launch"]
    blocks = [
        BlockSpec(0, 0, 0, "stone"),
        BlockSpec(1, 0, 0, "water"),
        BlockSpec(2, 0, 0, "redstone_wire"),  # adjacent to water -> warning!
        BlockSpec(3, 2, 0, "repeater[delay=4]"),  # floating + missing facing -> 2 warnings!
    ]
    ascii_map = render_ascii_slices(blocks, cannon.build_bounds)  # type: ignore[arg-type]
    assert "Horizontal Slice Y=0" in ascii_map
    assert "Side Profile Z=0" in ascii_map

    warnings = lint_build(blocks, cannon.build_bounds, cannon.forbidden_blocks)
    joined = "\n".join(warnings)
    assert "WATER_HAZARD" in joined
    assert "UNSUPPORTED_REDSTONE" in joined
    assert "REPEATER_NO_FACING" in joined


def test_causal_debugger_and_surprise_diff() -> None:
    trace = SimulationTrace(
        events=[
            CausalEvent(0, "action", "redstone_block placed"),
            CausalEvent(2, "entity_spawn", "tnt_0 spawned at (3.5, 0.0, 0.5)"),
            CausalEvent(34, "entity_spawn", "tnt_1 spawned at (7.5, 1.0, 0.5)"),
            CausalEvent(114, "detonation", "tnt_1 detonated near (39.0, 1.5, 0.5)"),
        ],
        entity_tracks={
            "tnt_1": [
                EntitySnapshot(34, (7.5, 1.0, 0.5), (0.0, 0.0, 0.0), 80),
                EntitySnapshot(82, (9.2, 1.8, 0.5), (1.85, 0.45, 0.0), 32),
                EntitySnapshot(96, (24.0, 5.1, 0.5), (1.20, 0.02, 0.0), 18),
                EntitySnapshot(112, (39.0, 1.5, 0.5), (0.85, -0.45, 0.0), 2),
            ]
        },
        max_tnt_x=39.0,
        detonations=[{"tick": 114, "tag": "tnt_1", "pos": (39.0, 1.5, 0.5), "motion": (0.85, -0.45, 0.0)}],
    )
    res = TaskEvalResult(
        task_id="cannon_range_28",
        passed=False,
        summary="FAIL: target missed",
        metrics={
            "cannon_intact": True,
            "max_tnt_x": 39.0,
            "num_tnt_spawned": 2,
            "miss_vector": (11.0, -0.5, 0.5),
        },
        trace=trace,
    )
    dbg = format_causal_trace(res)
    assert "impulse_jump at t=82" in dbg
    assert "overshot" in dbg

    diff = compute_surprise_diff(
        get_task_map()["cannon_range_28"],
        {"hypothesis": "should land at x=28", "predicted_detonation_x": 28.0, "predicted_cannon_intact": True},
        res,
    )
    assert "+11.0" in diff


def test_json_extractor_and_python_repl() -> None:
    raw = 'Thoughts...\n```json\n{"blocks": [{"x": 0, "y": 0, "z": 0, "block": "stone"}]}\n```'
    obj = extract_json_object(raw)
    assert obj["blocks"][0]["block"] == "stone"
    out = run_python_scratchpad("print(round(0.4 * 42, 1))")
    assert out == "16.8"

