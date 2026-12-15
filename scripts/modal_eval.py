"""Run parallel ChronoHarness sweeps on Modal (each worker runs its own headless MC 1.21.4 server)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import modal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.harness.runner import harness_applies, run_episode  # noqa: E402
from chronoharness.mc import ArenaManager, TickTelemetryRecorder  # noqa: E402
from chronoharness.modal_server import PROJECT_DIR, forwarded_api_keys, minecraft_server, rcon_image  # noqa: E402
from chronoharness.tasks import get_all_tasks, get_task_map  # noqa: E402

app = modal.App("chronoharness-eval")


@app.function(image=rcon_image, cpu=2.0, memory=3072, timeout=600, max_containers=6)
def run_single_episode_remote(
    task_id: str,
    harness: str,
    model: str,
    max_attempts: int,
    repeat_idx: int,
    api_env: dict[str, str],
) -> dict[str, Any]:
    """Boot a clean vanilla MC 1.21.4 server inside the container and run one episode."""
    os.environ.update(api_env)
    with minecraft_server("creative", "peaceful") as rcon:
        rcon.setup_world_rules()
        rcon.set_tick_rate(400)
        arena = ArenaManager(rcon)
        rec = run_episode(
            task=get_task_map()[task_id],
            harness=harness,
            model=model,
            rcon=rcon,
            arena=arena,
            recorder=TickTelemetryRecorder(rcon, arena),
            max_attempts=max_attempts,
            repeat_idx=repeat_idx,
        )
        return asdict(rec)


@app.local_entrypoint()
def main(
    models: str = "gpt-5-mini",
    harnesses: str = "H0_baseline,H1_causal_trace,H2_predict_reconcile",
    tasks: str = "",
    max_attempts: int = 6,
    repeats: int = 2,
    out: str = "results/modal_sweep.jsonl",
) -> None:
    model_list = [m.strip() for m in models.split(",") if m.strip()]
    harness_list = [h.strip() for h in harnesses.split(",") if h.strip()]
    tmap = get_task_map()
    task_objs = [tmap[t.strip()] for t in tasks.split(",") if t.strip()] if tasks else get_all_tasks()

    jobs: list[tuple[str, str, str, int, int, dict[str, str]]] = []
    for model in model_list:
        for harness in harness_list:
            for task in task_objs:
                if not harness_applies(harness, task):
                    continue
                for rep in range(repeats):
                    jobs.append((task.task_id, harness, model, max_attempts, rep, forwarded_api_keys(model)))

    print(f"Dispatching {len(jobs)} parallel Minecraft episodes to Modal (max_containers=6)...")
    out_path = PROJECT_DIR / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    completed = 0
    errors = 0
    with out_path.open("a") as f:
        for res in run_single_episode_remote.starmap(jobs, order_outputs=False, return_exceptions=True):
            if isinstance(res, Exception):
                errors += 1
                print(f"  [WORKER ERROR #{errors}] {type(res).__name__}: {str(res)[:200]}", flush=True)
                continue
            completed += 1
            f.write(json.dumps(res) + "\n")
            f.flush()
            status = "PASS" if res["passed"] else "FAIL"
            print(
                f"  [{completed}/{len(jobs)}] [{status}] {res['model']} | {res['harness']} | {res['task_id']} (rep {res['repeat_idx']}) "
                f"att={res['attempts_used']}/{res['max_attempts']} cost=${res['total_cost_usd']:.4f}",
                flush=True,
            )
    print(f"Done! {completed}/{len(jobs)} saved ({errors} errors) -> {out_path}")
