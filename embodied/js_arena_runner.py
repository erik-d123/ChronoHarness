"""Free-Code JS Embodied Runner: compare `raw_js` (ZERO pre-built skills) vs `builtin_skills` across modern models."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chronoharness.harness.llm_client import UnifiedLLMClient, extract_js_code
from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig
from embodied.combat_tasks import get_combat_tasks
from embodied.bridge import BotServerClient, format_bot_username
from embodied.spectator import Recording, place_camera, update_hud
from embodied.tasks import EmbodiedTask, get_embodied_tasks, kit_bot


def js_system_prompt(mode: str) -> str:
    if mode == "raw":
        return (
            "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world.\n"
            "You have NO pre-built skills — you control the bot directly by writing async JavaScript!\n"
            "Available globals in your async JS body:\n"
            "- `bot`: live Mineflayer Bot instance (`bot.entity.position`, `bot.health`, `bot.food`, `bot.inventory.items()`, "
            "`bot.equip(item, 'hand')`, `bot.attack(entity)`, `bot.consume()`, `bot.placeBlock(refBlock, faceVec)`, "
            "`bot.activateBlock(block)`, `bot.activateItem()`, `bot.deactivateItem()`, `bot.lookAt(vec3, true)`, "
            "`bot.blockAt(vec3)`, `bot.nearestEntity(fn)`, `bot.setControlState(ctrl, bool)`, `bot.chat(msg)`, `bot.pathfinder`)\n"
            "- `Vec3(x, y, z)`, `goals` (`GoalNear`, `GoalFollow`, `GoalXZ`), `Movements`, `sleep(ms)`, `log(...)`\n"
            "- `memory`: persistent JS object kept across turns — you can define and save your own reusable helper functions on `memory.fn = async () => {...}`!\n\n"
            "Write concise, defensive async JavaScript (runs for up to 12 seconds per turn, then you get a fresh observation). "
            "Respond with ONE ```js ... ``` code block."
        )
    return (
        "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world.\n"
        "You control the bot by writing async JavaScript with BOTH raw Mineflayer (`bot`, `Vec3`, `goals`, `sleep`, `memory`) AND a built-in `skills` library:\n"
        "- `await skills.attackNearest(maxDist=14, durationMs=4500, targetName=null)`\n"
        "- `await skills.shootAt(x, y, z, chargeMs=950)`\n"
        "- `await skills.eatFood()` / `await skills.equipBestWeapon()` / `await skills.retreatFrom(x, z, dist=8)`\n"
        "- `await skills.moveTo(x, y, z, range=2)` / `await skills.pillarUp(targetY, item='cobblestone')`\n"
        "- `await skills.placeBlock(x, y, z, item='cobblestone')` / `await skills.bridgeTo(tx, tz, item='cobblestone')`\n"
        "- `await skills.useItemAt(x, y, z, item)` (e.g. `flint_and_steel`) / `await skills.activateBlock(x, y, z)`\n"
        "- `await skills.waitUntilTick(targetTick)` / `skills.chat(msg)`\n"
        "- `memory`: persistent JS object to store your own helper functions or state across turns.\n\n"
        "Combine `skills` and raw `bot` logic into decisive ~5-12s scripts each turn. Respond with ONE ```js ... ``` code block."
    )


def run_js_match(
    task: EmbodiedTask,
    mode: str,  # "raw" | "skills"
    models: list[str],  # one model per bot! (e.g. ["gpt-6.2-sol", "claude-haiku-5-5"] or 3x same model)
    rcon: MinecraftRcon,
    arena: ArenaManager,
    bot_client: BotServerClient,
    spectator: str | None = None,
    record_dir: Path | None = None,
    log_path: Path | None = None,
) -> dict[str, Any]:
    num_bots = len(models)
    bot_client.req("/disconnect", {})
    task.setup_world(rcon, arena)

    if spectator:
        place_camera(rcon, spectator, task.camera_angle)

    spawns = task.bot_spawns(num_bots)
    # Name every bot after its exact model!
    model_counts: dict[str, int] = {}
    for s, m in zip(spawns, models):
        model_counts[m] = model_counts.get(m, 0) + 1
        s.username = format_bot_username(m, model_counts[m])

    bot_client.req("/spawn", {"bots": [{"id": s.bot_id, "username": s.username} for s in spawns]})
    for s in spawns:
        kit_bot(rcon, s)
    time.sleep(0.8)

    recording = None
    if record_dir is not None:
        mtag = "_".join(sorted({format_bot_username(m, 1).rsplit("_", 1)[0] for m in models}))
        recording = Recording(record_dir, f"{task.task_id}_{mode}_{mtag}_{num_bots}bots")

    all_usernames = [s.username for s in spawns]
    stop_event = threading.Event()
    task_state: dict[str, Any] = {}
    all_events: list[str] = []
    latest_states: dict[str, dict[str, Any]] = {}
    state_lock = threading.Lock()
    stats_lock = threading.Lock()
    stats = {"calls": 0, "in_tok": 0, "out_tok": 0, "cost": 0.0, "js_ok": 0, "js_err": 0}
    bot_logs: dict[str, list[dict[str, Any]]] = {s.bot_id: [] for s in spawns}

    t_start = time.monotonic()
    system = js_system_prompt(mode)

    def bot_worker(spec, model_name: str) -> None:
        client = UnifiedLLMClient(model=model_name, max_tokens=2048)
        brief = task.task_instructions(spec.username, all_usernames)
        history: list[dict[str, str]] = []
        last_exec: dict[str, Any] | None = None
        turn = 0

        while not stop_event.is_set() and (time.monotonic() - t_start) < task.time_limit_s:
            turn += 1
            try:
                st = bot_client.req(f"/state/{spec.bot_id}", timeout=10.0)
            except Exception:
                time.sleep(0.5)
                continue
            with state_lock:
                latest_states[spec.bot_id] = st
            if not st.get("alive", False):
                time.sleep(1.0)
                continue

            elapsed = time.monotonic() - t_start
            obs = [
                brief if turn == 1 else f"Turn {turn} | Elapsed: {elapsed:.1f}s / {task.time_limit_s:.0f}s",
                f"ME ({spec.username}): pos={st['pos']} hp={st['health']}/20 food={st['food']}/20 tick={st['world_tick']}",
                f"INVENTORY: {st['inventory']}",
                f"TEAMMATES: {st['teammates']}",
                f"NEARBY HOSTILES: {st.get('nearby_hostiles', [])}",
            ]
            if st.get("recent_chat"):
                obs.append(f"CHAT: {st['recent_chat'][-5:]}")
            if st.get("saved_memory_keys"):
                obs.append(f"MY SAVED `memory` KEYS: {st['saved_memory_keys']}")
            if last_exec is not None:
                obs.append(f"LAST JS EXEC: ok={last_exec.get('ok')} err={last_exec.get('error')} logs={last_exec.get('logs', [])[-6:]}")

            if len(history) > 10:
                history = history[:2] + history[-6:]
            history.append({"role": "user", "content": "\n".join(obs)})

            try:
                resp = client.chat(system, history)
            except Exception as e:
                bot_logs[spec.bot_id].append({"turn": turn, "llm_error": str(e)[:200]})
                time.sleep(1.0)
                continue

            with stats_lock:
                stats["calls"] += 1
                stats["in_tok"] += resp.input_tokens
                stats["out_tok"] += resp.output_tokens
                stats["cost"] += resp.cost_usd
            history.append({"role": "assistant", "content": resp.text})
            if stop_event.is_set():
                break

            code = extract_js_code(resp.text)
            try:
                exec_res = bot_client.req(
                    f"/exec_js/{spec.bot_id}",
                    {"code": code, "mode": mode, "timeout_ms": 12000},
                    timeout=18.0,
                )
            except Exception as e:
                exec_res = {"ok": False, "error": f"exec_http_err: {e}", "logs": []}
            last_exec = exec_res
            with stats_lock:
                if exec_res.get("ok"):
                    stats["js_ok"] += 1
                else:
                    stats["js_err"] += 1
            bot_logs[spec.bot_id].append({
                "turn": turn,
                "elapsed_s": round(time.monotonic() - t_start, 1),
                "model": model_name,
                "llm_s": round(resp.latency_s, 2),
                "ok": exec_res.get("ok"),
                "error": (exec_res.get("error") or "")[:180],
                "logs": exec_res.get("logs", [])[-3:],
            })

    threads = [threading.Thread(target=bot_worker, args=(s, m), daemon=True) for s, m in zip(spawns, models)]
    for th in threads:
        th.start()

    try:
        while not stop_event.is_set():
            elapsed = time.monotonic() - t_start
            if elapsed >= task.time_limit_s:
                stop_event.set()
                break
            cur_states: dict[str, dict[str, Any]] = {}
            for s in spawns:
                try:
                    cur_states[s.bot_id] = bot_client.req(f"/state/{s.bot_id}", timeout=5.0)
                except Exception:
                    with state_lock:
                        cur_states[s.bot_id] = latest_states.get(s.bot_id, {"alive": False})
            with state_lock:
                latest_states.update(cur_states)

            poll = task.on_tick_poll(rcon, arena, elapsed, cur_states, task_state)
            evs = poll.get("events", [])
            if evs:
                all_events.extend(evs)
                for ev in evs:
                    print(f"   [EVENT] {ev}", flush=True)
            if int(elapsed * 2) % 2 == 0:
                update_hud(rcon, f"{mode} | {task.task_id}", elapsed, task.time_limit_s, poll.get("progress", {}))
            if poll.get("done"):
                stop_event.set()
                break
            time.sleep(0.5)
    finally:
        stop_event.set()
        for th in threads:
            th.join(timeout=4.0)
        video = recording.stop() if recording else None
        if video:
            print(f"   [VIDEO] Saved {video}", flush=True)

    total_elapsed = min(task.time_limit_s, time.monotonic() - t_start)
    with state_lock:
        final_states = dict(latest_states)
    res = task.final_score(rcon, arena, total_elapsed, final_states, task_state)
    try:
        bot_client.req("/disconnect", {})
    except Exception:
        pass

    record = {
        "task_id": task.task_id,
        "mode": mode,
        "models": models,
        "usernames": all_usernames,
        "passed": res.passed,
        "score": res.score,
        "duration_s": res.duration_s,
        "summary": res.summary,
        "llm_calls": stats["calls"],
        "js_ok": stats["js_ok"],
        "js_err": stats["js_err"],
        "cost_usd": round(stats["cost"], 5),
        "metrics": res.metrics,
        "events": all_events,
        "video": str(video) if video else None,
        "bot_logs": bot_logs,
    }
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(record) + "\n")
    return record


def main() -> None:
    p = argparse.ArgumentParser(description="Run free-code JS embodied arenas (raw vs builtin skills).")
    p.add_argument("--tasks", nargs="+", default=["fortress_tnt_raid"])
    p.add_argument("--modes", nargs="+", default=["raw"], choices=["raw", "skills"])
    p.add_argument("--model", default=None, help="Single homogeneous model for all bots in the run")
    p.add_argument("--num-bots", type=int, default=3, help="Number of bots when using --model")
    p.add_argument("--models", nargs="+", default=None, help="Explicit per-bot model list (overrides --model)")
    p.add_argument("--spectator", default=None)
    p.add_argument("--record-dir", type=Path, default=None)
    p.add_argument("--out", type=Path, default=Path("results/js_arena_runs.jsonl"))
    args = p.parse_args()

    all_tasks = {**get_embodied_tasks(), **get_combat_tasks()}
    models = args.models if args.models else [args.model or "gpt-6.1-terra"] * args.num_bots

    bot_client = BotServerClient()
    bot_client.start()
    try:
        with MinecraftRcon(RconConfig()) as rcon:
            rcon.setup_world_rules()
            arena = ArenaManager(rcon)
            for tid in args.tasks:
                task = all_tasks[tid]
                for mode in args.modes:
                    print(f"\n=== Running {task.task_id} | mode={mode} | models={models} ===", flush=True)
                    rec = run_js_match(
                        task=task,
                        mode=mode,
                        models=models,
                        rcon=rcon,
                        arena=arena,
                        bot_client=bot_client,
                        spectator=args.spectator,
                        record_dir=args.record_dir,
                        log_path=args.out,
                    )
                    print(
                        f"-> {'PASS' if rec['passed'] else 'FAIL'} | score={rec['score']} | js_ok={rec['js_ok']}/{rec['js_ok']+rec['js_err']} "
                        f"| calls={rec['llm_calls']} | ${rec['cost_usd']:.4f} | {rec['summary']}",
                        flush=True,
                    )
    finally:
        bot_client.stop()


if __name__ == "__main__":
    main()
