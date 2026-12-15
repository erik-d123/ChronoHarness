"""Run parallel Embodied Multi-Agent Mineflayer sweeps on Modal (each container runs MC 1.21.4 + Node Mineflayer)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import modal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.mc import ArenaManager  # noqa: E402
from chronoharness.modal_server import PROJECT_DIR, forwarded_api_keys, bot_image, minecraft_server  # noqa: E402
from embodied.bridge import BotServerClient  # noqa: E402
from embodied.multi_agent_runner import EMBODIED_HARNESSES, run_embodied_match  # noqa: E402
from embodied.tasks import get_embodied_tasks  # noqa: E402

app = modal.App("chronoharness-embodied")


@app.function(image=bot_image, cpu=2.0, memory=3584, timeout=360, max_containers=8)
def run_embodied_remote(
    task_id: str,
    harness: str,
    model: str,
    num_bots: int,
    repeat_idx: int,
    api_env: dict[str, str],
) -> dict[str, Any]:
    os.environ.update(api_env)
    bot_client = BotServerClient()
    with minecraft_server("survival", "peaceful") as rcon:
        try:
            bot_client.start()
            rcon.setup_world_rules()
            rec = run_embodied_match(
                task=get_embodied_tasks()[task_id],
                harness=harness,
                model=model,
                num_bots=num_bots,
                rcon=rcon,
                arena=ArenaManager(rcon),
                bot_client=bot_client,
                repeat_idx=repeat_idx,
            )
            return asdict(rec)
        finally:
            bot_client.stop()


@app.local_entrypoint()
def main(
    models: str = "gpt-5-mini",
    harnesses: str = ",".join(EMBODIED_HARNESSES),
    tasks: str = "",
    num_bots: str = "1,2",
    repeats: int = 2,
    out: str = "results/embodied_modal_sweep.jsonl",
) -> None:
    model_list = [m.strip() for m in models.split(",") if m.strip()]
    harness_list = [h.strip() for h in harnesses.split(",") if h.strip()]
    bot_counts = [int(x.strip()) for x in num_bots.split(",") if x.strip()]
    tmap = get_embodied_tasks()
    task_ids = [t.strip() for t in tasks.split(",") if t.strip()] if tasks else list(tmap.keys())

    jobs: list[tuple[str, str, str, int, int, dict[str, str]]] = []
    for model in model_list:
        for harness in harness_list:
            for nb in bot_counts:
                for tid in task_ids:
                    for rep in range(repeats):
                        jobs.append((tid, harness, model, nb, rep, forwarded_api_keys(model)))

    print(f"Dispatching {len(jobs)} parallel embodied Mineflayer matches to Modal (max_containers=8)...")
    out_path = PROJECT_DIR / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    completed = 0
    errors = 0
    with out_path.open("a") as f:
        for res in run_embodied_remote.starmap(jobs, order_outputs=False, return_exceptions=True):
            if isinstance(res, Exception):
                errors += 1
                print(f"  [ERROR #{errors}] {type(res).__name__}: {str(res)[:200]}", flush=True)
                continue
            completed += 1
            f.write(json.dumps(res) + "\n")
            f.flush()
            st = "PASS" if res["passed"] else "FAIL"
            print(
                f"  [{completed}/{len(jobs)}] [{st}] {res['model']} | {res['harness']} | bots={res['num_bots']} | {res['task_id']} "
                f"(score={res['score']:.2f}, {res['duration_s']:.1f}s, ${res['total_cost_usd']:.4f})",
                flush=True,
            )
    print(f"Done! {completed}/{len(jobs)} saved ({errors} errors) -> {out_path}")
