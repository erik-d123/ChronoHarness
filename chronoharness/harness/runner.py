"""Unified ChronoHarness runner supporting H0, H1, H2, and H3 ablations."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon, TickTelemetryRecorder
from chronoharness.tasks.base import SpatioTemporalTask, TaskEvalResult
from .causal_debugger import format_causal_trace
from .llm_client import UnifiedLLMClient, extract_json_object
from .predict_reconcile import compute_surprise_diff, run_python_scratchpad
from .spatial_view import execute_build_code, lint_build, render_ascii_slices
from .tick_runtime import run_live_sync_trial


HARNESS_MODES = (
    "H0_baseline",           # Outcome-only; live-sync latency on Family 3
    "H1_causal_trace",       # + Spatial ASCII view + Static Linter + Causal Tick-Diff (+ Tick-Schedule on Family 3)
    "H2_predict_reconcile",  # H1 + Predict->Execute->Reconcile surprise diff + Python physics REPL
    "H3_tick_only",          # Family 3 ablation: Tick-Schedule Runtime with outcome-only feedback (isolates latency vs trace)
)


def harness_applies(harness: str, task: SpatioTemporalTask) -> bool:
    """H3_tick_only is an ablation for live tasks only, every other harness runs on all tasks."""
    return harness != "H3_tick_only" or task.mode == "live"


@dataclass
class EpisodeRecord:
    task_id: str
    family: str
    harness: str
    model: str
    repeat_idx: int
    passed: bool
    attempts_used: int
    max_attempts: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    total_latency_s: float
    final_metrics: dict[str, Any] = field(default_factory=dict)
    attempts: list[dict[str, Any]] = field(default_factory=list)


def _system_prompt(task: SpatioTemporalTask, harness: str) -> str:
    if task.mode == "build":
        base = (
            "You are an expert Minecraft engineer solving a spatio-temporal construction & timing task.\n"
            "On each turn, return ONE JSON code block specifying your COMPLETE build:\n"
            "```json\n"
            "{\n"
            '  "reasoning": "concise design explanation (2-4 sentences)",\n'
        )
        if harness == "H2_predict_reconcile":
            base += (
                '  "python_code": "optional short Python snippet to calculate delays/trajectories (stdout is shown back to you)",\n'
                '  "prediction": {\n'
                '    "hypothesis": "what you expect to happen physically and why",\n'
                '    "predicted_detonation_x": 30.0,\n'
                '    "predicted_cannon_intact": true,\n'
                '    "predicted_tnt_count": 4,\n'
                '    "predicted_first_on_tick": 26,\n'
                '    "predicted_second_tick": 46\n'
                "  },\n"
            )
        if harness in ("H1_causal_trace", "H2_predict_reconcile"):
            base += (
                '  "build_code": "Python script using place(x,y,z,block), fill(x1,y1,z1,x2,y2,z2,block), clear(x,y,z) — e.g. fill(1,0,-1,8,0,-1,\'stone\'); place(2,0,0,\'water\')"\n'
                "}\n"
                "```\n"
                "Programmatic Builder ACI: write clean Python inside `build_code` using `place(x, y, z, block)`, `fill(x1, y1, z1, x2, y2, z2, block)`, and `clear(x, y, z)` (do NOT manually list 100 JSON dicts!).\n"
            )
        else:
            base += (
                '  "blocks": [\n'
                '    {"x": 0, "y": 0, "z": 0, "block": "stone"},\n'
                '    {"x": 2, "y": 1, "z": 1, "block": "repeater[facing=west,delay=4]"}\n'
                "  ]\n"
                "}\n"
                "```\n"
            )
        base += (
            "Use exact vanilla Minecraft 1.21 block IDs (e.g. `stone`, `water`, `tnt`, `stone_slab[type=bottom]`, `redstone_wire`, `repeater[facing=west,delay=4]`).\n"
            "Keep `reasoning` concise (2-4 sentences). Always output the FULL build for your current design (the arena resets completely before each trial)."
        )
        return base

    # Live task with Tick-Schedule Runtime (H1, H2, H3_tick_only)
    sched_prompt = (
        "You are controlling a time-sensitive Minecraft environment via a Time-Decoupled Tick-Schedule Runtime.\n"
        "Your schedule executes at exact game ticks (1-tick precision, zero inference latency during execution).\n"
        "Return ONE JSON code block:\n"
        "```json\n"
        "{\n"
        '  "reasoning": "concise timing calculation",\n'
    )
    if harness == "H2_predict_reconcile":
        sched_prompt += (
            '  "python_code": "optional Python snippet to simulate trajectory/timing",\n'
            '  "prediction": {\n'
            '    "hypothesis": "what you expect to happen",\n'
            '    "predicted_detonation_x": 30.0,\n'
            '    "predicted_cannon_intact": true,\n'
            '    "predicted_max_x": 28.0\n'
            "  },\n"
        )
    sched_prompt += (
        '  "schedule": [\n'
        '    {"at_tick": 0, "action": "ignite_propellant", "count": 3},\n'
        '    {"at_tick": 44, "action": "ignite_payload"}\n'
        "  ]\n"
        "}\n"
        "```"
    )
    return sched_prompt


def _parse_blocks(obj: dict[str, Any]) -> list[BlockSpec]:
    raw = obj.get("blocks", [])
    blocks: list[BlockSpec] = []
    for item in raw:
        if isinstance(item, dict) and all(k in item for k in ("x", "y", "z", "block")):
            blocks.append(BlockSpec.from_dict(item))
    return blocks


def _format_outcome_only(task: SpatioTemporalTask, result: TaskEvalResult) -> str:
    """Minimal outcome-only feedback for a failed attempt under H0_baseline and H3_tick_only."""
    m = result.metrics
    parts = ["Result: FAIL"]
    if result.placement_errors:
        parts.append("Errors: " + "; ".join(result.placement_errors[:4]))
    elif task.scored_on == "tnt":
        parts.append(
            f"target_blocks_hit={m.get('target_blocks_hit', 0)}/{m.get('target_blocks_total', 0)}, "
            f"cannon_blocks_destroyed={m.get('cannon_blocks_destroyed', 0)}, "
            f"max_tnt_x={m.get('max_tnt_x', 0.0)}"
        )
    elif task.scored_on == "lamp":
        parts.append("Condition met: False (lamp did not match exact timing spec).")
    else:
        parts.append(f"Goal reached: False (final_max_x={m['max_minecart_x']}).")
    return "\n".join(parts)


def run_episode(
    task: SpatioTemporalTask,
    harness: str,
    model: str,
    rcon: MinecraftRcon,
    arena: ArenaManager,
    recorder: TickTelemetryRecorder,
    max_attempts: int = 6,
    repeat_idx: int = 0,
    log_path: Path | None = None,
) -> EpisodeRecord:
    """Execute one complete multi-attempt episode of (task, harness, model)."""
    if harness not in HARNESS_MODES:
        raise ValueError(f"Unknown harness `{harness}`; choose from {HARNESS_MODES}")

    client = UnifiedLLMClient(model=model)
    total_in = 0
    total_out = 0
    total_cost = 0.0
    total_lat = 0.0
    attempts_log: list[dict[str, Any]] = []
    passed = False
    final_metrics: dict[str, Any] = {}

    def finish() -> EpisodeRecord:
        rec = EpisodeRecord(
            task_id=task.task_id,
            family=task.family,
            harness=harness,
            model=model,
            repeat_idx=repeat_idx,
            passed=passed,
            attempts_used=len(attempts_log),
            max_attempts=max_attempts,
            total_input_tokens=total_in,
            total_output_tokens=total_out,
            total_cost_usd=round(total_cost, 5),
            total_latency_s=round(total_lat, 2),
            final_metrics=final_metrics,
            attempts=attempts_log,
        )
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a") as f:
                f.write(json.dumps(asdict(rec)) + "\n")
        return rec

    # Special path: H0_baseline on Family 3 uses real-time synchronous execution (exposing LLM latency!)
    if task.mode == "live" and harness == "H0_baseline":
        for attempt in range(1, max_attempts + 1):
            eval_res, meta = run_live_sync_trial(task, client, rcon, arena, recorder)
            total_in += meta["input_tokens"]
            total_out += meta["output_tokens"]
            total_cost += meta["cost_usd"]
            total_lat += meta["latency_s"]
            final_metrics = eval_res.metrics
            print(
                f"    att {attempt}/{max_attempts} ({meta['latency_s']:.1f}s, ${meta['cost_usd']:.4f}): {eval_res.summary[:100]}",
                flush=True,
            )
            attempts_log.append({
                "attempt": attempt,
                "passed": eval_res.passed,
                "summary": eval_res.summary,
                "metrics": eval_res.metrics,
                "latency_s": round(meta["latency_s"], 2),
            })
            if eval_res.passed:
                passed = True
                break
        return finish()

    # Iterative Build or Tick-Schedule loop
    system = _system_prompt(task, harness)
    messages: list[dict[str, str]] = [
        {"role": "user", "content": task.prompt_spec() + f"\n\nYou have up to {max_attempts} attempts. Provide attempt 1 JSON."}
    ]

    for attempt in range(1, max_attempts + 1):
        resp = client.chat(system, messages)
        total_in += resp.input_tokens
        total_out += resp.output_tokens
        total_cost += resp.cost_usd
        total_lat += resp.latency_s
        messages.append({"role": "assistant", "content": resp.text})

        try:
            obj = extract_json_object(resp.text)
        except ValueError as e:
            print(f"    att {attempt}/{max_attempts} ({resp.latency_s:.1f}s): PARSE ERROR: {e}", flush=True)
            attempts_log.append({"attempt": attempt, "passed": False, "parse_error": str(e), "raw_tail": resp.text[-300:]})
            messages.append({"role": "user", "content": f"JSON parse error: {e}. Respond ONLY with a compact, valid JSON block."})
            continue

        python_stdout = ""
        if harness == "H2_predict_reconcile" and obj.get("python_code"):
            python_stdout = run_python_scratchpad(str(obj["python_code"]))

        lint_warnings: list[str] = []
        ascii_view = ""

        if task.mode == "build":
            build_err = ""
            if harness in ("H1_causal_trace", "H2_predict_reconcile") and obj.get("build_code"):
                blocks, build_out = execute_build_code(str(obj["build_code"]))
                if not blocks and build_out:
                    build_err = build_out
            else:
                blocks = _parse_blocks(obj)

            if build_err:
                eval_res = TaskEvalResult(task.task_id, False, f"FAIL: {build_err}", placement_errors=[build_err])
            else:
                if harness in ("H1_causal_trace", "H2_predict_reconcile"):
                    lint_warnings = lint_build(blocks, task.build_bounds, task.forbidden_blocks)
                    if task.build_bounds is not None:
                        ascii_view = render_ascii_slices(blocks, task.build_bounds)
                eval_res = task.evaluate_build(rcon, arena, recorder, blocks)
            payload_logged: Any = [asdict(b) for b in blocks]
        else:
            schedule = obj.get("schedule", [])
            if not isinstance(schedule, list):
                schedule = []
            eval_res = task.evaluate_schedule(rcon, arena, recorder, schedule)
            payload_logged = schedule

        final_metrics = eval_res.metrics
        print(
            f"    att {attempt}/{max_attempts} ({resp.latency_s:.1f}s, ${resp.cost_usd:.4f}): {eval_res.summary[:100]}",
            flush=True,
        )
        attempts_log.append({
            "attempt": attempt,
            "passed": eval_res.passed,
            "summary": eval_res.summary,
            "metrics": eval_res.metrics,
            "prediction": obj.get("prediction"),
            "lint_warnings": lint_warnings,
            "python_stdout": python_stdout,
            "payload_size": len(payload_logged),
            "blocks": payload_logged if task.mode == "build" else None,
            "schedule": payload_logged if task.mode == "live" else None,
            "latency_s": round(resp.latency_s, 2),
        })

        if eval_res.passed:
            passed = True
            break

        # Build feedback message strictly matching the harness configuration!
        fb_parts: list[str] = [f"Attempt {attempt}/{max_attempts} feedback:"]
        if harness in ("H0_baseline", "H3_tick_only"):
            fb_parts.append(_format_outcome_only(task, eval_res))
        else:
            if ascii_view:
                fb_parts.append("=== SPATIAL VIEW OF YOUR BUILD ===\n" + ascii_view)
            if lint_warnings:
                fb_parts.append("=== PRE-FLIGHT STATIC LINT WARNINGS ===\n" + "\n".join(f"- {w}" for w in lint_warnings[:10]))
            fb_parts.append(format_causal_trace(eval_res))
            if harness == "H2_predict_reconcile":
                if python_stdout:
                    fb_parts.append("=== YOUR PYTHON SCRATCHPAD OUTPUT ===\n" + python_stdout)
                fb_parts.append(compute_surprise_diff(task, obj.get("prediction"), eval_res))
                fb_parts.append(
                    "Reconcile the surprise diff above: update your physical model (use `python_code` if helpful), state your revised `prediction`, and submit your improved design."
                )

        fb_parts.append(f"Provide attempt {attempt + 1} JSON.")
        messages.append({"role": "user", "content": "\n\n".join(fb_parts)})

    return finish()
