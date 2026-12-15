"""Local CLI to run live embodied multi-agent matches (connect Spectator client to localhost:25565!)."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig
from embodied.bridge import BotServerClient
from embodied.multi_agent_runner import EMBODIED_HARNESSES, run_embodied_match
from embodied.spectator import Recording, place_camera
from embodied.tasks import get_embodied_tasks


def main() -> None:
    p = argparse.ArgumentParser(description="Run live embodied multi-agent Minecraft matches.")
    p.add_argument("--models", nargs="+", default=["gpt-5-mini"])
    p.add_argument("--harnesses", nargs="+", default=list(EMBODIED_HARNESSES), choices=EMBODIED_HARNESSES)
    p.add_argument("--tasks", nargs="+", default=None)
    p.add_argument("--num-bots", nargs="+", type=int, default=[2])
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--spectator", default=None, help="Username to auto-position in Spectator mode (e.g. PlayerName)")
    p.add_argument("--record-dir", type=Path, default=None, help="Optional directory to auto-record screen video (.mp4) via macOS screencapture+ffmpeg")
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args()

    proj = Path(__file__).resolve().parents[1]
    tmap = get_embodied_tasks()
    tasks = [tmap[tid] for tid in args.tasks] if args.tasks else list(tmap.values())
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = args.out or (proj / "results" / f"embodied_{stamp}.jsonl")

    bot_client = BotServerClient()
    bot_client.start()
    try:
        with MinecraftRcon(RconConfig()) as rcon:
            rcon.setup_world_rules()
            arena = ArenaManager(rcon)
            total = len(args.models) * len(args.harnesses) * len(tasks) * len(args.num_bots) * args.repeats
            idx = 0
            for model in args.models:
                for harness in args.harnesses:
                    for nb in args.num_bots:
                        for task in tasks:
                            for rep in range(args.repeats):
                                idx += 1
                                if args.spectator:
                                    place_camera(rcon, args.spectator, task.camera_angle)
                                recording = None
                                if args.record_dir:
                                    safe_m = model.replace("/", "_")
                                    recording = Recording(args.record_dir, f"{task.task_id}_{harness}_{safe_m}_{nb}bots_r{rep}")
                                print(f"[{idx}/{total}] {model} | {harness} | bots={nb} | {task.task_id} (rep {rep})", flush=True)
                                try:
                                    rec = run_embodied_match(
                                        task=task,
                                        harness=harness,
                                        model=model,
                                        num_bots=nb,
                                        rcon=rcon,
                                        arena=arena,
                                        bot_client=bot_client,
                                        repeat_idx=rep,
                                        log_path=out_path,
                                    )
                                finally:
                                    video = recording.stop() if recording else None
                                    if video:
                                        print(f"   [VIDEO] Saved {video}", flush=True)
                                st = "PASS" if rec.passed else "FAIL"
                                print(
                                    f"   -> {st} (score={rec.score:.2f}, {rec.duration_s:.1f}s, calls={rec.total_llm_calls}, ${rec.total_cost_usd:.4f}) | {rec.summary}",
                                    flush=True,
                                )
    finally:
        bot_client.stop()
    print(f"\nSaved embodied results to: {out_path}")


if __name__ == "__main__":
    main()
