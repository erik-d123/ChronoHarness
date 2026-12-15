"""Parallel Modal cloud sweep for B0/H1/H2/H3 PvP (BedWars, Cannon Duel) and Co-op (Prep & Survive) arenas."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import modal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.mc import ArenaManager  # noqa: E402
from chronoharness.modal_server import PROJECT_DIR, forwarded_api_keys, bot_image, minecraft_server  # noqa: E402
from embodied.arena_harness import run_arena_match  # noqa: E402
from embodied.bridge import BotServerClient  # noqa: E402
from embodied.pvp_arenas import get_showcase_arenas  # noqa: E402

app = modal.App("chronoharness-arena-pvp")


@app.function(image=bot_image, cpu=2.0, memory=4096, timeout=420, max_containers=8)
def run_arena_remote(
    task_id: str,
    red_model: str,
    red_harness: str,
    blue_model: str | None,
    blue_harness: str | None,
    bots_per_team: int,
    effort: str,
    repeat_idx: int,
    api_env: dict[str, str],
) -> dict[str, Any]:
    os.environ.update(api_env)
    bot_client = BotServerClient()
    with minecraft_server("survival", "normal") as rcon:
        try:
            bot_client.start()
            rcon.setup_world_rules()
            rec = run_arena_match(
                arena_task=get_showcase_arenas()[task_id],
                red_model=red_model,
                red_harness=red_harness,
                blue_model=blue_model,
                blue_harness=blue_harness,
                bots_per_team=bots_per_team,
                effort=effort,
                rcon=rcon,
                arena_mgr=ArenaManager(rcon),
                bot_client=bot_client,
            )
            rec["repeat_idx"] = repeat_idx
            return rec
        finally:
            bot_client.stop()


@app.local_entrypoint()
def main(
    tasks: str = "mini_bedwars,tnt_cannon_duel",
    red_model: str = "claude-haiku-5-5",
    red_harness: str = "H3",
    blue_model: str = "",
    blue_harness: str = "B0",
    harnesses: str = "",
    bots_per_team: int = 3,
    bots_list: str = "",
    effort: str = "medium",
    repeats: int = 2,
    swap_sides: bool = True,
    out: str = "results/modal_arena_runs.jsonl",
) -> None:
    """
    Examples:
      # PvP mirror or cross-model showdown (with side-swapping):
      modal run embodied/modal_arena.py --tasks mini_bedwars,tnt_cannon_duel \
        --red-model claude-haiku-5-5 --red-harness H3 \
        --blue-model claude-haiku-5-5 --blue-harness B0 --repeats 4

      # Co-op harness ablation sweep:
      modal run embodied/modal_arena.py --tasks prep_and_survive \
        --red-model claude-haiku-5-5 --harnesses B0,H1,H2,H3 --repeats 2
    """
    task_list = [t.strip() for t in tasks.split(",") if t.strip()]
    h_sweep = [h.strip() for h in harnesses.split(",") if h.strip()]
    nb_list = [int(x.strip()) for x in bots_list.split(",") if x.strip()] if bots_list.strip() else [bots_per_team]
    bm_default = blue_model.strip() or red_model

    jobs: list[tuple[Any, ...]] = []
    for tid in task_list:
        for nb in nb_list:
            if h_sweep:
                for h in h_sweep:
                    for rep in range(repeats):
                        jobs.append((tid, red_model, h, None, None, nb, effort, rep, forwarded_api_keys(red_model)))
            else:
                for rep in range(repeats):
                    rm, rh, bm, bh = red_model, red_harness, bm_default, blue_harness
                    if swap_sides and (rep % 2 == 1):
                        rm, rh, bm, bh = bm, bh, rm, rh
                    jobs.append((tid, rm, rh, bm, bh, nb, effort, rep, forwarded_api_keys(rm, bm)))

    print(f"Dispatching {len(jobs)} live arena matches on Modal...", flush=True)
    out_path = PROJECT_DIR / out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    done = 0
    for rec in run_arena_remote.starmap(jobs, order_outputs=False, return_exceptions=True):
        done += 1
        if isinstance(rec, BaseException):
            print(f"  [{done}/{len(jobs)}] ERROR: {type(rec).__name__}: {rec}", flush=True)
            continue
        with out_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(
            f"  [{done}/{len(jobs)}] {rec['task_id']} | R={rec['red_model']}/{rec['red_harness']}"
            f"{' vs B=' + str(rec['blue_model']) + '/' + str(rec['blue_harness']) if rec.get('is_pvp') else ''}"
            f" | {rec['summary']} | stats={rec['team_stats']}",
            flush=True,
        )
    print(f"\nSaved {done} results to {out_path}")
