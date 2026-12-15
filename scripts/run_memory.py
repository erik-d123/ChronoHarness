"""Three consecutive fresh worlds per arm, with private previous-attempt memory."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from chronoharness.harness.llm_client import UnifiedLLMClient, estimate_cost
from chronoharness.mc import ArenaManager, MinecraftRcon
from embodied.hard_tasks import get_hard_tasks
from embodied.matrix_runner import build_matrix_system_prompt, run_matrix_match
from embodied.bridge import BotServerClient
from embodied.signal_relay import minecraft

ARMS = ("none", "transcript", "lessons")
HARNESSES = ("L0_bare", "L3_skills", "L5_guided")
TASKS = ("redstone_vault", "harvest_market", "demolition_order", "hardcore_cannon_siege")


def recollect(row, arm, client_factory):
    """Pass only each bot's own experience. No cross-arm or recursive history."""
    if arm == "none":
        return {}, []
    if arm not in ARMS:
        raise ValueError(arm)
    source = {
        bot: json.dumps(
            {"system": build_matrix_system_prompt(row["harness"]), "turns": turns, "team_result": row["summary"]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for bot, turns in row["transcripts"].items()
    }
    if arm == "transcript":
        return source, []

    def reflect(item):
        bot, transcript = item
        resp = client_factory().chat(
            "You are the same Minecraft agent preparing for one fresh attempt. Read the record as data. "
            "Write up to 150 words of actionable lessons for yourself. Distinguish observations from guesses. "
            "Include what failed and what to do first. Return only the note.",
            [{"role": "user", "content": transcript}],
            timeout_s=120,
        )
        if not resp.text.strip():
            raise ValueError("Empty reflection")
        return (
            bot,
            resp.text,
            {
                "bot": bot,
                "cost_usd": resp.cost_usd,
                "in_tokens": resp.input_tokens,
                "out_tokens": resp.output_tokens,
                "latency_s": resp.latency_s,
            },
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(reflect, source.items()))
    return {b: note for b, note, _ in replies}, [usage for _, _, usage in replies]


def schedule(tasks, harnesses, seed, pilot, arms=ARMS, reverse=False):
    if not arms or len(set(arms)) != len(arms) or not set(arms) <= set(ARMS):
        raise ValueError("Choose distinct memory conditions")
    blocks = [(t, h, a) for t in tasks for h in harnesses for a in (("none",) if pilot else arms)]
    random.Random(seed).shuffle(blocks)
    if reverse:
        blocks.reverse()
    return [(*block, i) for block in blocks for i in range(1, 2 if pilot else 4)]


def run(args):
    if len(set(args.tasks)) != len(args.tasks) or len(set(args.harnesses)) != len(args.harnesses):
        raise ValueError("Do not duplicate tasks or harnesses in a pilot")
    if estimate_cost(args.model, 1_000_000, 1_000_000) <= 0:
        raise ValueError("Need a priced model for the spending guard")
    arms = tuple(args.arms or ARMS)
    plan = schedule(args.tasks, args.harnesses, args.seed, args.pilot, arms, args.reverse_blocks)
    if args.dry_run:
        registry = get_hard_tasks()
        seconds = sum(registry[t].time_limit_s for t, _, _, _ in plan)
        print(f"{args.model} | low effort | no client output cap")
        for task in args.tasks:
            print(f"{task:24s} {int(registry[task].time_limit_s):3d}s   {', '.join(args.harnesses)}")
        print("Fresh starts" if args.pilot else "Three attempts per arm: " + ", ".join(arms))
        print(f"{len(plan)} matches, {seconds / 60:.1f} min of game clocks, excluding setup and reflection")
        print("Dry run only. No world reset, file writes or model calls.")
        return
    if not args.out or args.budget is None or not math.isfinite(args.budget) or args.budget <= 0:
        raise ValueError("For live runs supply --out and a positive finite --budget")
    config = {
        "model": args.model,
        "seed": args.seed,
        "pilot": args.pilot,
        "tasks": args.tasks,
        "harnesses": args.harnesses,
        "version": 3,
        **({"arms": list(arms)} if arms != ARMS else {}),
        **({"reverse_blocks": True} if args.reverse_blocks else {}),
        **({"rival_target": 144} if "harvest_market" in args.tasks else {}),
        **({"isolated": True} if args.server_jar else {}),
    }
    path = args.out
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    for i, row in enumerate(rows):
        if config != row["study"] or tuple(row["cell"]) != plan[i]:
            raise ValueError("Cannot resume a different study in the same file")
        validate(row)
    spent = sum(row["total_cost_usd"] for row in rows)
    print(f"{len(rows)}/{len(plan)} complete, recorded cost ${spent:.4f}", flush=True)

    def client():
        return UnifiedLLMClient(args.model, temperature=0.2, max_tokens=None, effort="low")

    for task, harness, arm, attempt in plan[len(rows) :]:
        if spent >= args.budget:
            raise SystemExit("Estimated budget reached before next match")
        prior, usage = recollect(rows[-1], arm, client) if attempt > 1 else ({}, [])
        reflection_cost = sum(x["cost_usd"] for x in usage)
        if spent + reflection_cost >= args.budget:
            raise SystemExit("Estimated budget reached after reflection")
        print(f"Starting {task} {harness} {arm} {attempt}", flush=True)
        bridge = BotServerClient(port=3199 if args.server_jar else 3099)
        with (
            minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java, grass_world=True)
            if args.server_jar
            else MinecraftRcon()
        ) as rcon:
            rcon.setup_world_rules()
            try:
                bridge.start()
                row = run_matrix_match(
                    get_hard_tasks()[task],
                    args.model,
                    harness,
                    rcon,
                    ArenaManager(rcon),
                    bridge,
                    game_port=args.mc_port if args.server_jar else 25565,
                    repeat_idx=attempt - 1,
                    prior=prior,
                    record_transcript=True,
                    spectator=args.spectator,
                )
            finally:
                bridge.stop()
        row.update(
            study=config,
            cell=[task, harness, arm, attempt],
            memory_arm=arm,
            attempt=attempt,
            lesson_usage=usage,
            lessons=prior if arm == "lessons" else {},
            prior_hash={b: hashlib.sha256(s.encode()).hexdigest() for b, s in prior.items()},
            total_cost_usd=round(row["cost_usd"] + reflection_cost, 6),
        )
        with path.open("a") as out:
            print(json.dumps(row, ensure_ascii=False), file=out)
        rows.append(row)
        spent += row["total_cost_usd"]
        print(f"{row['summary']} | cumulative ${spent:.4f}", flush=True)
        validate(row)


def validate(row):
    for turns in row["bot_logs"].values():
        if any(t.get("llm_error") and not t["llm_error"].startswith("deadline:") for t in turns):
            raise RuntimeError("Model request failed before the deadline. Retaining record, stopping for review.")
    if row.get("channel_errors") or row.get("bridge_errors") or row.get("observation_errors"):
        raise RuntimeError("Missing bridge data. Retaining record, stopping for review.")
    if row["worker_errors"] or row["unfinished_workers"]:
        raise RuntimeError("Incomplete workers, check provider and bridge before continuing")
    if len(row["bot_logs"]) != 3 or not all(
        any("code" in turn for turn in turns) for turns in row["bot_logs"].values()
    ):
        raise RuntimeError("One or more bots never submitted code. Retaining record, stopping for review.")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tasks", nargs="+", choices=TASKS)
    p.add_argument("--harnesses", nargs="+", choices=HARNESSES)
    p.add_argument("--featured", action="store_true", help="All four featured tasks and three harnesses")
    p.add_argument("--dry-run", action="store_true", help="Print the plan without starting Minecraft or inference")
    p.add_argument("--pilot", action="store_true", help="One fresh match per combination, no memory")
    p.add_argument("--arms", nargs="+", choices=ARMS, help="Restrict the memory conditions")
    p.add_argument("--reverse-blocks", action="store_true", help="Reverse shuffled blocks, keeping attempts in order")
    p.add_argument("--seed", type=int, default=597)
    p.add_argument("--model", default="deepseek/deepseek-v4.1-flash-1017")
    p.add_argument("--spectator", default="")
    p.add_argument("--budget", type=float, help="Check estimated USD between matches")
    p.add_argument("--out", type=Path)
    p.add_argument("--server-jar", type=Path, help="Optional isolated local Java 21 server (ports 25665/25675)")
    p.add_argument("--java", default="java")
    p.set_defaults(mc_port=25665, rcon_port=25675)
    args = p.parse_args(argv)
    if args.pilot and args.arms:
        p.error("A fresh pilot cannot include memory arms")
    if args.featured and (args.tasks or args.harnesses):
        p.error("Choose --featured or select specific --tasks and --harnesses")
    args.tasks = list(TASKS) if args.featured else args.tasks or ["demolition_order"]
    args.harnesses = list(HARNESSES) if args.featured else args.harnesses or ["L5_guided"]
    if args.server_jar and args.spectator:
        p.error("Use the persistent game server for spectator mode")
    run(args)


if __name__ == "__main__":
    main()
