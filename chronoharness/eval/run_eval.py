"""CLI to run ChronoHarness evaluations across models, harnesses, and task families."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from chronoharness.harness.runner import HARNESS_MODES, harness_applies, run_episode
from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig, TickTelemetryRecorder
from chronoharness.tasks import get_all_tasks, get_task_map


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run ChronoHarness evaluations on a live Minecraft RCON server.")
    p.add_argument("--models", nargs="+", default=["gpt-4o-mini"], help="Model names (OpenAI / Anthropic / Gemini)")
    p.add_argument("--harnesses", nargs="+", default=["H0_baseline", "H1_causal_trace", "H2_predict_reconcile"], choices=HARNESS_MODES)
    p.add_argument("--tasks", nargs="+", default=None, help="Specific task IDs (default: all tasks)")
    p.add_argument("--families", nargs="+", default=None, choices=["cannons", "redstone_timing", "live_timing"])
    p.add_argument("--max-attempts", type=int, default=6)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--rcon-host", help="default: MC_RCON_HOST or 127.0.0.1")
    p.add_argument("--rcon-port", type=int, help="default: MC_RCON_PORT or 25575")
    p.add_argument("--rcon-password", help="default: MC_RCON_PASSWORD or chronoharness")
    p.add_argument("--tick-rate", type=int, default=400, help="Minecraft /tick rate during headless runs (use 20 if recording Spectator video)")
    p.add_argument("--out", type=Path, default=None, help="Output JSONL log path")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    task_map = get_task_map()

    if args.tasks:
        tasks = [task_map[tid] for tid in args.tasks]
    else:
        tasks = get_all_tasks()
        if args.families:
            tasks = [t for t in tasks if t.family in args.families]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = args.out or Path("results") / f"run_{stamp}.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    given = {"host": args.rcon_host, "port": args.rcon_port, "password": args.rcon_password}
    cfg = RconConfig(**{k: v for k, v in given.items() if v is not None})
    with MinecraftRcon(cfg) as rcon:
        rcon.setup_world_rules()
        rcon.set_tick_rate(args.tick_rate)
        arena = ArenaManager(rcon)
        recorder = TickTelemetryRecorder(rcon, arena)

        total_runs = len(args.models) * len(args.harnesses) * len(tasks) * args.repeats
        idx = 0
        for model in args.models:
            for harness in args.harnesses:
                for task in tasks:
                    # H3_tick_only only applies to live tasks
                    if not harness_applies(harness, task):
                        continue
                    for rep in range(args.repeats):
                        idx += 1
                        print(f"[{idx}/{total_runs}] model={model} harness={harness} task={task.task_id} rep={rep}", flush=True)
                        rec = run_episode(
                            task=task,
                            harness=harness,
                            model=model,
                            rcon=rcon,
                            arena=arena,
                            recorder=recorder,
                            max_attempts=args.max_attempts,
                            repeat_idx=rep,
                            log_path=out_path,
                        )
                        status = "PASS" if rec.passed else "FAIL"
                        print(
                            f"   -> {status} | attempts={rec.attempts_used}/{rec.max_attempts} "
                            f"| cost=${rec.total_cost_usd:.4f} | lat={rec.total_latency_s:.1f}s",
                            flush=True,
                        )
    print(f"\nSaved all results to: {out_path}")


if __name__ == "__main__":
    main()
