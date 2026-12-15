"""Intervention 2: Predict -> Execute -> Reconcile World-Model Loop + Python Physics REPL."""

from __future__ import annotations

import subprocess
import sys
from typing import Any

from chronoharness.harness.llm_client import env_without_api_keys
from chronoharness.tasks.base import SpatioTemporalTask, TaskEvalResult

TIMEOUT_S = 3.0


def run_python_scratchpad(code: str) -> str:
    """
    Execute a short Python snippet in a clean subprocess for trajectory/timing math.
    Gives the agent an executable world-model scratchpad without hardcoding physics formulas.
    """
    if not code or not code.strip():
        return "(no python code provided)"
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
            env=env_without_api_keys(),
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode != 0:
            return f"[Python error exit={proc.returncode}]\n{err[:800]}"
        return out[:1200] if out else "(python ran with no stdout)"
    except subprocess.TimeoutExpired:
        return f"[Python timeout after {TIMEOUT_S}s]"


def compute_surprise_diff(task: SpatioTemporalTask, prediction: dict[str, Any] | None, result: TaskEvalResult) -> str:
    """
    Compare the agent's pre-execution prediction against observed Minecraft reality
    and output a structured Prediction-vs-Reality Surprise Diff table.
    """
    if not prediction:
        return "=== PREDICTION vs. REALITY ===\n(No structured prediction provided this turn.)"

    m = result.metrics
    trace = result.trace
    rows: list[str] = []

    if task.scored_on == "tnt":
        # Cannon / ballistic predictions
        if "predicted_detonation_x" in prediction and prediction["predicted_detonation_x"] is not None:
            pred_x = float(prediction["predicted_detonation_x"])
            actual_x = float(m.get("max_tnt_x", 0.0))
            if trace and trace.detonations:
                actual_x = max(d["pos"][0] for d in trace.detonations)
            rows.append(f"  detonation_x     | pred={pred_x:6.1f} | actual={actual_x:6.1f} | surprise={actual_x - pred_x:+6.1f}")
        if "predicted_cannon_intact" in prediction:
            pred_ok = bool(prediction["predicted_cannon_intact"])
            actual_ok = bool(m.get("cannon_intact", False))
            flag = "MATCH" if pred_ok == actual_ok else "SURPRISE!"
            rows.append(f"  cannon_intact    | pred={str(pred_ok):6s} | actual={str(actual_ok):6s} | {flag}")
        if "predicted_tnt_count" in prediction and prediction["predicted_tnt_count"] is not None:
            pred_n = int(prediction["predicted_tnt_count"])
            actual_n = int(m.get("num_tnt_spawned", len(trace.entity_tracks) if trace else 0))
            rows.append(f"  tnt_ignited      | pred={pred_n:6d} | actual={actual_n:6d} | surprise={actual_n - pred_n:+d}")

    elif task.scored_on == "lamp":
        if "predicted_first_on_tick" in prediction and prediction["predicted_first_on_tick"] is not None:
            pred_t = int(prediction["predicted_first_on_tick"])
            actual_t = m.get("first_on_tick") or m.get("t_north")
            if actual_t is None:
                rows.append(f"  first_on_tick    | pred={pred_t:6d} | actual= NEVER | SURPRISE: signal never reached lamp!")
            else:
                rows.append(f"  first_on_tick    | pred={pred_t:6d} | actual={int(actual_t):6d} | surprise={int(actual_t) - pred_t:+d} ticks")
        if "predicted_second_tick" in prediction and prediction["predicted_second_tick"] is not None:
            pred_t2 = int(prediction["predicted_second_tick"])
            actual_t2 = m.get("t_south")
            if actual_t2 is None and m.get("rising_edges") and len(m["rising_edges"]) >= 2:
                actual_t2 = m["rising_edges"][1]
            if actual_t2 is None:
                rows.append(f"  second_event_t   | pred={pred_t2:6d} | actual= NEVER | SURPRISE: second pulse/lamp missing!")
            else:
                rows.append(f"  second_event_t   | pred={pred_t2:6d} | actual={int(actual_t2):6d} | surprise={int(actual_t2) - pred_t2:+d} ticks")

    else:
        if "predicted_max_x" in prediction and prediction["predicted_max_x"] is not None:
            pred_x = float(prediction["predicted_max_x"])
            actual_x = float(m["max_minecart_x"])
            rows.append(f"  max_minecart_x   | pred={pred_x:6.1f} | actual={actual_x:6.1f} | surprise={actual_x - pred_x:+6.1f}")

    header = "=== PREDICTION vs. REALITY SURPRISE DIFF ==="
    hyp = prediction.get("hypothesis", "")
    out = [header]
    if hyp:
        out.append(f"Stated hypothesis: {hyp}")
    if rows:
        out.extend(rows)
    else:
        out.append("  (No numeric prediction fields matched this task family.)")
    return "\n".join(out)
