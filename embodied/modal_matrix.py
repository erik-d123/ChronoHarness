"""Parallel Modal cloud runner for the Model x Harness x 4-Task Minecraft 1.21.4 matrix."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import modal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.harness.llm_client import UnifiedLLMClient  # noqa: E402
from chronoharness.mc import ArenaManager  # noqa: E402
from chronoharness.modal_server import PROJECT_DIR, bot_image, minecraft_server  # noqa: E402
from embodied.bridge import BotServerClient  # noqa: E402
from embodied.hard_tasks import get_hard_tasks  # noqa: E402
from embodied.matrix_design import is_healthy_record  # noqa: E402
from embodied.matrix_runner import run_matrix_match  # noqa: E402

app = modal.App("chronoharness-model-x-harness")


@app.function(image=bot_image, cpu=2.0, memory=4096, timeout=480, max_containers=4)
def run_matrix_remote(
    task_id: str,
    model: str,
    harness: str,
    repeat_idx: int,
    bots_per_team: int,
    effort: str,
    api_env: dict[str, str],
) -> dict[str, Any]:
    os.environ.update(api_env)
    bot_client = BotServerClient()
    try:
        with minecraft_server("survival", "normal", grass_world=True) as rcon:
            try:
                bot_client.start()
                rcon.setup_world_rules()
                return run_matrix_match(
                    task=get_hard_tasks()[task_id],
                    model=model,
                    harness=harness,
                    rcon=rcon,
                    arena_mgr=ArenaManager(rcon),
                    bot_client=bot_client,
                    bots_per_team=bots_per_team,
                    effort=effort,
                    repeat_idx=repeat_idx,
                )
            finally:
                bot_client.stop()
    except Exception as exc:
        return {
            "task_id": task_id,
            "model": model,
            "harness": harness,
            "repeat_idx": repeat_idx,
            "bots_per_team": bots_per_team,
            "effort": effort,
            "remote_error": f"{type(exc).__name__}: {exc}",
        }


def _load_completed_keys(path: Path) -> set[tuple[str, str, str, int, int, str]]:
    done: set[tuple[str, str, str, int, int, str]] = set()
    if not path.is_file():
        return done
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            if is_healthy_record(rec):
                done.add(
                    (
                        rec["task_id"],
                        rec["model"],
                        rec["harness"],
                        int(rec["repeat_idx"]),
                        int(rec.get("bots_per_team", 3)),
                        str(rec.get("effort", "low")),
                    )
                )
        except Exception:
            continue
    return done


@app.local_entrypoint()
def main(
    tasks: str = "bedwars_gauntlet,hardcore_cannon_siege,fortress_wave_defense,impossible_siege_safety",
    models: str = "gemini-3.5-flash-lite,gemini-3.8-flash,gemini-4-neon",
    harnesses: str = "L0_bare,L1_chat,L2_board,L3_skills,L4_unprompted,L5_guided",
    repeats: int = 1,
    bots_per_team: int = 3,
    effort: str = "low",
    resume: bool = True,
    out: str = "results/matrix_v2_4tasks.jsonl",
) -> None:
    task_list = [t.strip() for t in tasks.split(",") if t.strip()]
    model_list = [m.strip() for m in models.split(",") if m.strip()]
    harness_list = [h.strip() for h in harnesses.split(",") if h.strip()]

    # Fail fast BEFORE spawning containers if required API keys are missing!
    providers = {UnifiedLLMClient.detect_provider(m) for m in model_list}

    api_env: dict[str, str] = {}
    if "sail" in providers:
        if not os.environ.get("SAIL_API_KEY"):
            raise SystemExit("SAIL_API_KEY is required for Sail models")
        api_env["SAIL_API_KEY"] = os.environ["SAIL_API_KEY"]
    if "prime" in providers:
        if not os.environ.get("PRIME_API_KEY"):
            raise SystemExit("ERROR: PRIME_API_KEY is required for slash-prefixed Prime Inference models.")
        api_env["PRIME_API_KEY"] = os.environ["PRIME_API_KEY"]
    if "google" in providers:
        gkey = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_AI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not gkey:
            raise SystemExit("ERROR: GEMINI_API_KEY is required for direct Gemini models.")
        api_env["GEMINI_API_KEY"] = gkey
    if "openai" in providers:
        if not os.environ.get("OPENAI_API_KEY"):
            raise SystemExit("ERROR: OPENAI_API_KEY is required for direct OpenAI models.")
        api_env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    if "anthropic" in providers:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("ERROR: ANTHROPIC_API_KEY is required for direct Anthropic models.")
        api_env["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]

    out_path = PROJECT_DIR / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    completed = _load_completed_keys(out_path) if resume else set()

    jobs: list[tuple[Any, ...]] = []
    # Interleave across repeats, models, harnesses, tasks so partial progress covers the whole grid evenly
    for rep in range(repeats):
        for tid in task_list:
            for m in model_list:
                for h in harness_list:
                    key = (tid, m, h, rep, bots_per_team, effort)
                    if key in completed:
                        continue
                    jobs.append((tid, m, h, rep, bots_per_team, effort, api_env))

    print(
        f"Matrix dispatch: {len(jobs)} pending matches ({len(completed)} already completed in {out_path.name})",
        flush=True,
    )
    if not jobs:
        print("All requested cells already completed!")
        return

    done = 0
    errors = 0
    total_cost = 0.0
    for rec in run_matrix_remote.starmap(jobs, order_outputs=False, return_exceptions=True):
        done += 1
        if isinstance(rec, BaseException):
            errors += 1
            print(f"  [{done}/{len(jobs)}] ERROR: {type(rec).__name__}: {rec}", flush=True)
            continue
        if rec.get("remote_error"):
            errors += 1
            print(
                f"  [{done}/{len(jobs)}] REMOTE_ERROR {rec['task_id']} | {rec['model']} | {rec['harness']} | r{rec['repeat_idx']}: {rec['remote_error']}",
                flush=True,
            )
            continue
        with out_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        total_cost += float(rec.get("cost_usd", 0.0))
        tel = rec.get("telemetry") or {}
        health_tag = "" if is_healthy_record(rec) else " [UNHEALTHY]"
        print(
            f"  [{done}/{len(jobs)}] {rec['task_id']:23s} | {rec['model']:30s} | {rec['harness']:13s} | r{rec['repeat_idx']} "
            f"| {rec['summary']} | adopt={tel.get('adopted_continuous_bots', 0)}/3 "
            f"infAct={tel.get('inference_actions', 0)} ticks={tel.get('total_policy_ticks', 0)} "
            f"| ${rec.get('cost_usd', 0):.3f}{health_tag}",
            flush=True,
        )
    print(
        f"\nFinished batch: {done - errors}/{len(jobs)} succeeded ({errors} errors) | batch LLM cost=${total_cost:.2f} | file={out_path}",
        flush=True,
    )
