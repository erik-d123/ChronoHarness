"""Unified B0 / H1 / H2 / H3 Arena Runner for PvP (3v3) and Co-op Minecraft 1.21.4 Benchmarks.

Harness ladder (same model, zero hardcoded Minecraft strategy):
  - B0: Turn-based raw Mineflayer JS (freezes during LLM calls, raw text chat only)
  - H1: + Live Team Blackboard (`board` — verified team state, roles, pings, enemy sightings)
  - H2: + Lax Dual-Clock Policy Runtime (`runtime.setTick` @ 10 Hz + `setTask` + `on` + delayed revision)
  - H3: H1 + H2
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chronoharness.harness.llm_client import UnifiedLLMClient, extract_js_code
from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig
from embodied.bridge import BotServerClient, format_bot_username
from embodied.pvp_arenas import ArenaMatchOutcome, ShowcaseArena, TeamBotSpec, get_showcase_arenas
from embodied.spectator import Recording, place_camera, update_hud


STUDY_ARMS = ("TICK_LIVE", "TICK_WAIT")
WRITABLE_PLAN_ARMS = ("OPEN_PLAN", "OPEN_PLAN_GUIDED")
OPEN_PLAN_ARMS = ("OPEN_CHAT", *WRITABLE_PLAN_ARMS)
HARNESS_LEVELS = ("B0", "H1", "H2", "H3", "HYBRID", *STUDY_ARMS, *OPEN_PLAN_ARMS)

def sample_world_clock(rcon: MinecraftRcon) -> dict | None:
    """Read server age through the referee connection outside the scoring window."""
    start = time.monotonic()
    try:
        response = rcon.cmd("time query gametime")
    except (OSError, RuntimeError):
        return None
    end = time.monotonic()
    match = re.fullmatch(r"The time is (\d+)", response.strip())
    if match is None:
        return None
    return {"tick": int(match[1]), "monotonic_s": (start + end) / 2, "rtt_s": end - start}


def harness_flags(level: str) -> dict[str, bool]:
    lv = level.upper()
    if lv not in HARNESS_LEVELS:
        raise ValueError(f"Unknown harness '{level}'. Expected one of {HARNESS_LEVELS}")
    return {
        "dual_clock": lv in ("H2", "H3", "HYBRID", *STUDY_ARMS, *OPEN_PLAN_ARMS),
        "enable_board": lv in ("H1", "H3", "HYBRID"),
        "hybrid_sync": lv == "HYBRID",
    }


def install_policy(bot_client: BotServerClient, bot_id: str, code: str, flags: dict[str, bool]) -> dict[str, Any]:
    slow = flags["hybrid_sync"]
    return bot_client.req(
        f"/policy/{bot_id}",
        {
            "code": code,
            "enable_board": flags["enable_board"],
            "install_timeout_ms": 10000 if slow else 4000,
            "tick_hz": 10,
        },
        timeout=16.0 if slow else 10.0,
    )


def build_system_prompt(level: str) -> str:
    flags = harness_flags(level)
    base_api = (
        "- `bot`: live Mineflayer Bot (`bot.entity.position`, `bot.health`, `bot.food`, `bot.inventory.items()`, "
        "`bot.equip(item, 'hand')`, `bot.attack(entity)`, `bot.consume()`, `bot.placeBlock(refBlock, faceVec)`, "
        "`bot.dig(block)`, `bot.activateBlock(block)`, `bot.activateItem()`, `bot.deactivateItem()`, "
        "`bot.lookAt(vec3, true)`, `bot.blockAt(vec3)`, `bot.nearestEntity(fn)`, `bot.players`, "
        "`bot.setControlState(ctrl, bool)`, `bot.chat(msg)`, `bot.pathfinder`)\n"
        "- `Vec3(x, y, z)`, `goals` (`GoalNear`, `GoalFollow`, `GoalXZ`), `Movements`, `sleep(ms)`, `log(...)`, `memory` (persistent JS object across turns)"
    )

    if level.upper() in OPEN_PLAN_ARMS:
        prompt = build_system_prompt("TICK_LIVE")
        if level.upper() in WRITABLE_PLAN_ARMS:
            prompt += (
                "\nOptional team-only JSON notebook, initially empty. "
                "teamPlan.put(key, value) replaces one team-authored entry (16 keys, 512 bytes/value). "
                "teamPlan.read() returns an object keyed by all current entries. Choose your own keys and values."
            )
        if level.upper() == "OPEN_PLAN_GUIDED":
            prompt += ("\nEarly in the match, publish your intended role under your username with teamPlan.put "
                       "and consult a teammate's entry with teamPlan.read before choosing your next action.")
        return prompt

    if level.upper() in STUDY_ARMS:
        return "\n".join([
            "You play Minecraft in a live 20 TPS arena. Write one concise async JavaScript setup or revision.",
            "Use the same raw Mineflayer APIs throughout the match:", base_api,
            "runtime.setTick(async ({ tick, dt_ms, memory }) => { ... }) installs a reactive callback scheduled at up to 10 Hz.",
            "Callbacks may skip ticks. Check current state on each invocation. The previous policy remains active between revisions.",
            "runtime.setTask(async signal => { ... }) starts a background task; check signal.aborted. runtime.on(event, fn) registers a listener.",
            "runtime.stopAll(), runtime.clearTick(), runtime.clearTask(), runtime.clearEvents() and runtime.requestReplan(reason) are available.",
            "Install quickly (4s limit). You get an observation and execution digest about every 7s or earlier on interrupts.",
            "Respond with one JavaScript code block.",
        ])

    extras: list[str] = []
    if flags["enable_board"]:
        extras.append(
            "- `board` (H1 Live Team Blackboard — shared across your team, verified live):\n"
            "  `board.snapshot()` -> `{ objectives, teammates, enemies_spotted, pings, kv, team_lib }`\n"
            "  `board.setRole(role, goal)` / `board.ping(msg, pos?)` / `board.reportEnemy(name, pos)` / `board.set(k, v)` / `board.get(k)`"
        )

    if not flags["dual_clock"]:
        # B0 / H1: Turn-based blocking JS execution
        return "\n".join([
            "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world.",
            "You control the bot by writing async JavaScript (no pre-built skills). Each script runs for up to 12 seconds, then stops while you receive a new observation.",
            "Available globals:",
            base_api,
            *extras,
            "Write concise, defensive async JavaScript that makes decisive progress each turn. Respond with ONE ```js ... ``` code block.",
        ])

    if flags.get("hybrid_sync"):
        return "\n".join([
            "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world through a Hybrid Sync + Dual-Clock Runtime.",
            "On each turn you can freely combine BOTH:",
            "  (A) Immediate synchronous JS steps at top level (up to 10s, returning instant `log(...)` output right away — ideal for inspecting exact block coordinates and step-by-step building!), AND/OR",
            "  (B) Persistent background handlers via `runtime` that KEEP RUNNING continuously at 10 Hz even while you think on future turns (ideal for real-time combat, eating, dodging, and defending!).",
            "Available globals:",
            base_api,
            "- `runtime` (Hybrid Dual-Clock Runtime):\n"
            "  `runtime.setTick(async ({ tick, dt_ms, memory }) => { ... })` — persistent 10 Hz reactive loop that runs uninterrupted during LLM latency\n"
            "  `runtime.setTask(async (signal) => { ... })` — optional non-blocking background coroutine (auto-aborts previous task; check `signal.aborted`)\n"
            "  `runtime.on(event, fn)` / `runtime.clearEvents()` — raw Mineflayer listeners (`hurt`, `death`, `spawn`, `chat`, `entityHurt`, `health`)\n"
            "  `runtime.requestReplan(reason)` / `runtime.clearTick()` / `runtime.clearTask()` / `runtime.stopAll()`",
            *extras,
            "",
            "GUIDELINES:",
            "1. Keep Turn 1 concise (~20–35 lines) so your bot acts within 3–5 seconds.",
            "2. For precision construction (e.g. cannons/bridges), prefer short synchronous inspect->place->verify steps at top level so you see exact block results immediately, while keeping a lightweight `runtime.setTick` active for survival/combat.",
            "3. For live combat/defense, install a continuous `runtime.setTick` + `runtime.setTask` and hot-swap or tune `memory` from the delayed Execution Digest.",
            "Respond with ONE concise ```js ... ``` code block.",
        ])

    # H2 / H3: Lax Programmable Dual-Clock Policy Runtime
    return "\n".join([
        "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world through a Dual-Clock Policy Runtime.",
        "Instead of freezing while you think, you write and hot-swap a CONTINUOUS real-time JavaScript policy that keeps running at 10 Hz in the background during your LLM inference latency!",
        "Available globals:",
        base_api,
        "- `runtime` (H2 Dual-Clock Policy Runtime):\n"
        "  `runtime.setTick(async ({ tick, dt_ms, memory }) => { ... })` — continuous 10 Hz reactive loop (non-overlapping, keeps running while you think on future turns!)\n"
        "  `runtime.setTask(async (signal) => { ... })` — non-blocking background coroutine for multi-step goals (auto-aborts previous task; check `signal.aborted` in loops)\n"
        "  `runtime.on(event, fn)` / `runtime.clearEvents()` — raw Mineflayer listeners (`hurt`, `death`, `spawn`, `chat`, `entityHurt`, `health`)\n"
        "  `runtime.requestReplan(reason)` — wake up your slow LLM planner early on critical events\n"
        "  `runtime.clearTick()` / `runtime.clearTask()` / `runtime.stopAll()`",
        *extras,
        "",
        "HOW IT WORKS:",
        "1. SPEED MATTERS — KEEP TURN 1 SHORT (~20–35 lines, minimal helpers!) so your bot starts moving and reacting within 3–5 seconds instead of sitting idle while you generate a long script.",
        "2. Your code block is an async setup/patch script that MUST return quickly (< 4s) after registering or updating handlers / `memory`. Put continuous reactions inside `runtime.setTick(...)` and multi-step actions inside `runtime.setTask(async (signal) => { ... })`.",
        "3. Every ~7s (or earlier on damage/death/errors/`requestReplan`), you receive a delayed Execution Digest (ticks executed, logs, errors, interrupts, live state). Hot-swap or incrementally expand your policy (or tweak `memory`) while the running policy keeps protecting and acting for you!",
        "Respond with ONE concise ```js ... ``` code block.",
    ])


def _compact_obs(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "team": state.get("team"),
        "alive": state.get("alive"),
        "hp": state.get("health"),
        "food": state.get("food"),
        "deaths": state.get("deaths"),
        "pos": state.get("pos"),
        "tick": state.get("world_tick"),
        "inv": state.get("inventory"),
        "teammates": state.get("teammates", [])[:5],
        "enemies": state.get("enemies", [])[:6],
        "nearby_hostiles": state.get("nearby_hostiles", [])[:8],
        "nearby_tnt": state.get("nearby_tnt", [])[:4],
        "notable_blocks": state.get("notable_blocks", [])[:20],
        "recent_chat": state.get("recent_chat", [])[-5:],
        "memory_keys": state.get("saved_memory_keys", []),
    }


def run_arena_match(
    arena_task: ShowcaseArena,
    red_model: str,
    red_harness: str,
    rcon: MinecraftRcon,
    arena_mgr: ArenaManager,
    bot_client: BotServerClient,
    blue_model: str | None = None,
    blue_harness: str | None = None,
    bots_per_team: int = 3,
    effort: str | None = "medium",
    replan_interval_s: float = 7.0,
    spectator: str | None = None,
    record_dir: Path | None = None,
    log_path: Path | None = None,
    max_calls_per_bot: int | None = None,
    game_port: int = 25565,
    replay_controller: Callable[[BotServerClient, TeamBotSpec, float, threading.Event], None] | None = None,
    record_replay_windows: bool = False,
) -> dict[str, Any]:
    """Execute one live PvP or Co-op arena match with B0/H1/H2/H3 harnesses."""
    if arena_task.is_pvp:
        blue_model = blue_model or red_model
        blue_harness = blue_harness or red_harness
        red_names = [format_bot_username(red_model, i + 1, team_prefix="R_") for i in range(bots_per_team)]
        blue_names = [format_bot_username(blue_model, i + 1, team_prefix="B_") for i in range(bots_per_team)]
        roster = arena_task.build_roster(red_names, blue_names)
    else:
        red_names = [format_bot_username(red_model, i + 1) for i in range(bots_per_team)]
        roster = arena_task.build_roster(red_names, None)

    team_config: dict[str, tuple[str, str]] = {
        "red": (red_model, red_harness.upper()),
        "team1": (red_model, red_harness.upper()),
    }
    if arena_task.is_pvp and blue_model and blue_harness:
        team_config["blue"] = (blue_model, blue_harness.upper())

    track_plan = any(team_config[s.team][1] in OPEN_PLAN_ARMS for s in roster)
    # 1. Reset world and spawn bots with team metadata
    arena_task.setup_world(rcon, arena_mgr)
    bot_client.req("/disconnect", {})
    time.sleep(0.4)
    bot_client.req(
        "/spawn",
        {
            "port": game_port,
            "bots": [
                {"id": s.bot_id, "username": s.username, "team": s.team,
                 "track_plan": track_plan, "enable_plan": team_config[s.team][1] in WRITABLE_PLAN_ARMS}
                for s in roster
            ],
        },
        timeout=45.0,
    )
    time.sleep(0.6)
    arena_task.setup_teams_and_gear(rcon, roster)

    if spectator:
        place_camera(rcon, spectator, arena_task.camera_angle)

    recording = None
    if record_dir is not None:
        if arena_task.is_pvp:
            r_tag = format_bot_username(red_model, 0).rsplit("_", 1)[0]
            b_tag = format_bot_username(blue_model or red_model, 0).rsplit("_", 1)[0]
            stem = f"{arena_task.task_id}_R_{r_tag}_{red_harness}_vs_B_{b_tag}_{blue_harness}"
        else:
            r_tag = format_bot_username(red_model, 0).rsplit("_", 1)[0]
            stem = f"{arena_task.task_id}_{red_harness}_{r_tag}_{bots_per_team}bots"
        recording = Recording(record_dir, stem)

    stop_event = threading.Event()
    clock_start = sample_world_clock(rcon)
    origin_ms = time.time_ns() // 1_000_000
    t0 = time.monotonic()
    stats_lock = threading.Lock()
    team_stats: dict[str, dict[str, Any]] = {}
    for tm in set(s.team for s in roster):
        team_stats[tm] = {"llm_calls": 0, "in_tokens": 0, "out_tokens": 0, "cost": 0.0, "ok": 0, "err": 0, "policy_ticks": 0}
    bot_logs: dict[str, list[dict[str, Any]]] = {s.bot_id: [] for s in roster}
    usage = {tm: {"issued": 0, "returned": 0, "errors": 0, "input_tokens": 0,
                  "output_tokens": 0, "estimated_usd": 0.0} for tm in team_stats}

    by_team_names: dict[str, list[str]] = {}
    for s in roster:
        by_team_names.setdefault(s.team, []).append(s.username)

    telemetry_errors: list[str] = []

    def bot_worker(spec: TeamBotSpec) -> None:
        model, h_level = team_config[spec.team]
        flags = harness_flags(h_level)
        client = UnifiedLLMClient(model=model, temperature=0.2, max_tokens=4096, effort=effort)
        sys_prompt = build_system_prompt(h_level)
        teammates = [u for u in by_team_names.get(spec.team, []) if u != spec.username]
        opponents = [u for tm, us in by_team_names.items() if tm != spec.team for u in us]
        brief = arena_task.instructions_for(spec, teammates, opponents)
        history: list[dict[str, str]] = []
        last_feedback = "Match just started! Write your initial script/policy now."
        turn = 0

        while not stop_event.is_set() and (time.monotonic() - t0) < arena_task.time_limit_s:
            if max_calls_per_bot is not None and turn >= max_calls_per_bot:
                break
            try:
                obs = bot_client.req(f"/state/{spec.bot_id}", timeout=6.0)
            except Exception:
                time.sleep(0.4)
                continue
            if not obs.get("alive", True):
                # In PvP with intact bed, wait briefly for respawn; if eliminated, stay idle until match end
                time.sleep(0.7)
                continue

            if stop_event.is_set():
                break
            turn += 1
            elapsed = time.monotonic() - t0
            obs_payload: dict[str, Any] = {
                "elapsed_s": round(elapsed, 1),
                "time_left_s": round(max(0.0, arena_task.time_limit_s - elapsed), 1),
                "self": _compact_obs(obs),
            }
            if flags["enable_board"]:
                try:
                    obs_payload["team_board"] = bot_client.req(f"/team/{spec.team}/board", timeout=5.0)
                except Exception:
                    pass

            user_msg = (
                f"{brief}\n\n"
                f"LIVE STATE (turn {turn}):\n```json\n{json.dumps(obs_payload)}\n```\n"
                f"FEEDBACK SINCE LAST TURN:\n{last_feedback}\n\n"
                f"Respond with ONE ```js ... ``` code block."
            )
            history.append({"role": "user", "content": user_msg})
            if len(history) > 8:
                history = history[-8:]

            window = h_level in STUDY_ARMS
            if window:
                try:
                    bot_client.req(f"/inference/{spec.bot_id}", {"phase": "begin", "turn": turn, "pause": h_level == "TICK_WAIT"})
                except Exception as exc:
                    telemetry_errors.append(f"{spec.bot_id} begin {turn}: {type(exc).__name__}")
                    return
            with stats_lock:
                usage[spec.team]["issued"] += 1
            try:
                resp = client.chat(sys_prompt, history)
            except Exception as exc:
                with stats_lock:
                    usage[spec.team]["errors"] += 1
                last_feedback = f"LLM error: {type(exc).__name__}"
                time.sleep(1.0)
                continue
            finally:
                if window:
                    try:
                        bot_client.req(f"/inference/{spec.bot_id}", {"phase": "end", "turn": turn})
                    except Exception as exc:
                        telemetry_errors.append(f"{spec.bot_id} end {turn}: {type(exc).__name__}")

            with stats_lock:
                ledger = usage[spec.team]
                ledger["returned"] += 1
                ledger["input_tokens"] += resp.input_tokens
                ledger["output_tokens"] += resp.output_tokens
                ledger["estimated_usd"] += resp.cost_usd
            if stop_event.is_set() or time.monotonic() - t0 >= arena_task.time_limit_s:
                break

            code = extract_js_code(resp.text)
            history.append({"role": "assistant", "content": f"```js\n{code[:1800]}\n```"})

            if flags["dual_clock"]:
                install_t0 = time.monotonic()
                try:
                    inst = install_policy(bot_client, spec.bot_id, code, flags)
                except Exception as exc:
                    inst = {"ok": False, "error": str(exc), "logs": []}
                install_elapsed = time.monotonic() - install_t0

                with stats_lock:
                    st_t = team_stats[spec.team]
                    st_t["llm_calls"] += 1
                    st_t["in_tokens"] += resp.input_tokens
                    st_t["out_tokens"] += resp.output_tokens
                    st_t["cost"] += resp.cost_usd
                    st_t["ok" if inst.get("ok") else "err"] += 1

                bot_logs[spec.bot_id].append({
                    "turn": turn,
                    "elapsed_s": round(time.monotonic() - t0, 1),
                    "model": model,
                    "harness": h_level,
                    "llm_s": round(resp.latency_s, 2),
                    "ok": bool(inst.get("ok")),
                    "policy_version": inst.get("version"),
                    "has_tick": inst.get("has_tick"),
                    "task_status": inst.get("task_status"),
                    "error": str(inst.get("error") or "")[:240],
                    "logs": (inst.get("logs") or [])[-3:],
                })

                # Wait on the slow clock while the 10 Hz policy runs live; wake early on interrupts!
                # In HYBRID mode, subtract time already spent on synchronous top-level steps so
                # step-by-step building keeps a tight REPL cadence.
                wait_target = (
                    max(0.8, replan_interval_s - install_elapsed)
                    if flags.get("hybrid_sync")
                    else replan_interval_s
                )
                wait_start = time.monotonic()
                accum_ticks = 0
                accum_logs: list[str] = list(inst.get("logs") or [])
                accum_errs: list[Any] = []
                accum_ints: list[Any] = []
                last_digest: dict[str, Any] = {}
                if not inst.get("ok"):
                    time.sleep(1.0)
                    last_feedback = f"POLICY INSTALL ERROR (previous tick handler preserved): {inst.get('error')}"
                    continue

                while not stop_event.is_set() and (time.monotonic() - t0) < arena_task.time_limit_s:
                    time.sleep(0.5)
                    waited = time.monotonic() - wait_start
                    try:
                        d = bot_client.req(f"/policy_digest/{spec.bot_id}", timeout=5.0)
                        last_digest = d
                        accum_ticks += int(d.get("ticks_since_last_turn", 0))
                        accum_logs.extend(d.get("recent_logs", []))
                        accum_errs.extend(d.get("recent_errors", []))
                        accum_ints.extend(d.get("interrupts", []))
                    except Exception:
                        pass
                    if waited >= wait_target:
                        break
                    if accum_ints and waited >= 2.2:
                        break

                with stats_lock:
                    team_stats[spec.team]["policy_ticks"] += accum_ticks

                digest_summary = {
                    "installed_version": inst.get("version"),
                    "ticks_executed": accum_ticks,
                    "task_status": last_digest.get("task_status", inst.get("task_status")),
                    "task_result": last_digest.get("task_result"),
                    "interrupts": accum_ints[-5:],
                    "errors": accum_errs[-5:],
                    "logs": accum_logs[-6:],
                }
                last_feedback = f"DELAYED POLICY DIGEST ({round(time.monotonic() - wait_start, 1)}s elapsed):\n{json.dumps(digest_summary)}"
            else:
                # B0 / H1: Turn-based blocking execution (bot freezes during next LLM call!)
                try:
                    res = bot_client.req(
                        f"/exec_js/{spec.bot_id}",
                        {
                            "code": code,
                            "mode": "raw",
                            "timeout_ms": 12000,
                            "enable_board": flags["enable_board"],
                        },
                        timeout=18.0,
                    )
                except Exception as exc:
                    res = {"ok": False, "error": str(exc), "logs": []}

                with stats_lock:
                    st_t = team_stats[spec.team]
                    st_t["llm_calls"] += 1
                    st_t["in_tokens"] += resp.input_tokens
                    st_t["out_tokens"] += resp.output_tokens
                    st_t["cost"] += resp.cost_usd
                    st_t["ok" if res.get("ok") else "err"] += 1

                bot_logs[spec.bot_id].append({
                    "turn": turn,
                    "elapsed_s": round(time.monotonic() - t0, 1),
                    "model": model,
                    "harness": h_level,
                    "llm_s": round(resp.latency_s, 2),
                    "ok": bool(res.get("ok")),
                    "error": str(res.get("error") or "")[:240],
                    "logs": (res.get("logs") or [])[-3:],
                })
                if res.get("ok"):
                    last_feedback = f"JS OK (result={res.get('result')}, logs={res.get('logs', [])[-5:]})"
                else:
                    last_feedback = f"JS ERROR: {res.get('error')} | logs={res.get('logs', [])[-3:]}"

    def play(spec: TeamBotSpec) -> None:
        if replay_controller is None:
            bot_worker(spec)
        else:
            replay_controller(bot_client, spec, t0, stop_event)

    threads = [threading.Thread(target=play, args=(s,), daemon=True) for s in roster]
    for th in threads:
        th.start()

    arena_state: dict[str, Any] = {}
    event_timeline = []
    positions = []
    endpoint = None
    latest_state = None
    title_tag = f"R:{red_harness} vs B:{blue_harness}" if arena_task.is_pvp else f"{red_harness} | {arena_task.task_id}"
    last_hud = 0.0

    while (time.monotonic() - t0) < arena_task.time_limit_s:
        elapsed = time.monotonic() - t0
        bot_states: dict[str, dict[str, Any]] = {}
        try:
            for s in roster:
                bot_states[s.bot_id] = bot_client.req(f"/state/{s.bot_id}", timeout=4.0)
        except Exception:
            # A failed observation conveys no information about a player's death.
            time.sleep(0.1)
            continue

        poll = arena_task.on_poll(rcon, arena_mgr, elapsed, bot_states, roster, arena_state)
        observed = time.monotonic() - t0
        if observed > arena_task.time_limit_s:
            break
        latest_state = arena_state.copy()
        endpoint = {
            "last_poll_s": round(observed, 3),
            "poll_start_s": round(elapsed, 3),
            "bot_world_ticks": {bid: v.get("world_tick") for bid, v in bot_states.items()},
            "reason": "objective" if poll["done"] else "deadline",
            "hud": dict(poll["hud"]),
        }
        if replay_controller is not None or track_plan:
            positions.append({
                "elapsed_s": round(observed, 2), "hud": dict(poll["hud"]),
                "players": {bid: [v.get("pos"), v.get("deaths")] for bid, v in bot_states.items()},
            })
        for ev in poll["events"]:
            event_timeline.append({"elapsed_s": round(observed, 3), "event": ev})
            print(f"  [t={observed:5.1f}s] {ev}", flush=True)
        if poll["done"]:
            break

        # Push verified team objectives to H1/H3 blackboards
        for tm, obj in (poll.get("team_objectives") or {}).items():
            try:
                bot_client.req(f"/team/{tm}/objective", obj, timeout=3.0)
            except Exception:
                pass

        if time.monotonic() - last_hud >= 1.5:
            update_hud(rcon, title_tag, elapsed, arena_task.time_limit_s, poll.get("hud", {}))
            last_hud = time.monotonic()

        time.sleep(max(0.0, min(0.5, arena_task.time_limit_s - (time.monotonic() - t0))))

    stop_event.set()
    if endpoint is None or latest_state is None:
        raise RuntimeError("Arena produced no complete poll before its deadline")
    finish_s = endpoint["last_poll_s"] if endpoint["reason"] == "objective" else arena_task.time_limit_s
    endpoint["sample_lag_s"] = round(finish_s - endpoint["last_poll_s"], 3)
    outcome: ArenaMatchOutcome = arena_task.final_outcome(finish_s, roster, latest_state)
    clock_end = sample_world_clock(rcon)
    capture_windows = record_replay_windows or any(team_config[s.team][1] in STUDY_ARMS for s in roster)
    # Scoring is complete before any teardown requests.
    policy_histories: dict[str, Any] = {}
    for s in roster:
        try:
            ph = bot_client.req(f"/policy_history/{s.bot_id}", timeout=3.0)
            if ph.get("history"):
                policy_histories[s.bot_id] = ph["history"]
            bot_client.req(f"/policy/{s.bot_id}/stop", {}, timeout=3.0)
        except Exception:
            pass

    join_until = time.monotonic() + (50.0 if capture_windows or track_plan else 4.0)
    for th in threads:
        th.join(timeout=max(0.0, join_until - time.monotonic()))

    windows = {}
    for s in roster:
        if record_replay_windows or team_config[s.team][1] in STUDY_ARMS:
            try:
                windows[s.bot_id] = bot_client.req(f"/inference/{s.bot_id}", timeout=3)["windows"]
            except Exception as exc:
                telemetry_errors.append(f"{s.bot_id} read: {type(exc).__name__}")

    video = recording.stop() if recording else None

    with stats_lock:
        usage_snapshot = copy.deepcopy(usage)
        stats_snapshot = copy.deepcopy(team_stats)
    for ledger in usage_snapshot.values():
        ledger["unresolved"] = ledger["issued"] - ledger["returned"] - ledger["errors"]
        ledger["estimated_usd"] = round(ledger["estimated_usd"], 6)
    for st_t in stats_snapshot.values():
        st_t["cost"] = round(st_t["cost"], 5)

    record = {
        **asdict(outcome),
        "red_model": red_model,
        "red_harness": red_harness.upper(),
        "blue_model": blue_model if arena_task.is_pvp else None,
        "blue_harness": blue_harness.upper() if (arena_task.is_pvp and blue_harness) else None,
        "bots_per_team": bots_per_team,
        "effort": effort,
        "team_stats": stats_snapshot,
        "events": [item["event"] for item in event_timeline],
        "event_timeline": event_timeline,
        "endpoint": endpoint,
        "clock_origin_ms": origin_ms,
        "server_clock": {"start": clock_start, "end": clock_end},
        "endpoint_ms": origin_ms + round(1000 * finish_s),
        "inference_windows": windows,
        "telemetry_errors": list(telemetry_errors),
        "usage": usage_snapshot,
        "prompt_sha256": {
            tm: hashlib.sha256(build_system_prompt(h).encode()).hexdigest()
            for tm, (_, h) in team_config.items() if tm in team_stats
        },
        "video": str(video) if video else None,
        "bot_logs": bot_logs,
        "policy_histories": policy_histories,
    }
    if track_plan:
        record["plan_traces"] = {
            tm: bot_client.req(f"/team/{tm}/plan_trace", timeout=5.0)["events"] for tm in team_stats
        }
        record["positions"] = positions
    if replay_controller is not None:
        record["positions"] = positions
        record["prompt_sha256"] = {}
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(record) + "\n")
    return record


def source_commit() -> str:
    root = Path(__file__).resolve().parents[1]
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def run_study_match(
    arena_task: ShowcaseArena,
    model: str,
    red_harness: str,
    blue_harness: str,
    *,
    bridge_port: int,
    rcon_config: RconConfig,
    **match_args: Any,
) -> dict[str, Any]:
    """One same-model match on its own bridge process, stamped with the world seed."""
    bridge = BotServerClient(port=bridge_port)
    try:
        bridge.start()
        with MinecraftRcon(rcon_config) as rcon:
            rcon.setup_world_rules()
            record = run_arena_match(
                arena_task,
                model,
                red_harness,
                rcon,
                ArenaManager(rcon),
                bridge,
                blue_model=model,
                blue_harness=blue_harness,
                **match_args,
            )
            record["world_seed"] = rcon.cmd("seed")
    finally:
        bridge.stop()
    return record


def main() -> None:
    p = argparse.ArgumentParser(description="Run B0/H1/H2/H3 PvP and Co-op Minecraft 1.21.4 arena matches.")
    p.add_argument("--task", default="mini_bedwars", choices=sorted(get_showcase_arenas().keys()))
    p.add_argument("--red-model", default="claude-haiku-5-5", help="Model for Red team (or sole team in Co-op)")
    p.add_argument("--red-harness", default="H3", choices=HARNESS_LEVELS)
    p.add_argument("--blue-model", default=None, help="Model for Blue team in PvP (defaults to --red-model)")
    p.add_argument("--blue-harness", default="B0", choices=HARNESS_LEVELS)
    p.add_argument("--bots-per-team", type=int, default=3)
    p.add_argument("--effort", default="medium", help="Reasoning effort for adaptive Claude/OpenAI models")
    p.add_argument("--replan-interval", type=float, default=7.0, help="Slow-clock replan seconds for H2/H3")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--swap-sides", action="store_true", help="Alternate Red/Blue sides on odd repeats in PvP")
    p.add_argument("--spectator", default=None, help="Spectator username to auto-position")
    p.add_argument("--record-dir", type=Path, default=None, help="Directory for macOS Spectator .mp4 recordings")
    p.add_argument("--out", type=Path, default=Path("results/arena_runs.jsonl"))
    args = p.parse_args()

    arena_task = get_showcase_arenas()[args.task]
    bot_client = BotServerClient()
    bot_client.start()
    try:
        with MinecraftRcon(RconConfig()) as rcon:
            rcon.setup_world_rules()
            arena_mgr = ArenaManager(rcon)
            for rep in range(args.repeats):
                rm, rh = args.red_model, args.red_harness
                bm, bh = args.blue_model or args.red_model, args.blue_harness
                if arena_task.is_pvp and args.swap_sides and (rep % 2 == 1):
                    rm, rh, bm, bh = bm, bh, rm, rh
                label = (
                    f"Red({rm}/{rh}) vs Blue({bm}/{bh})"
                    if arena_task.is_pvp
                    else f"{rm}/{rh} ({args.bots_per_team} bots)"
                )
                print(f"\n=== [{rep + 1}/{args.repeats}] {arena_task.task_id} | {label} ===", flush=True)
                rec = run_arena_match(
                    arena_task=arena_task,
                    red_model=rm,
                    red_harness=rh,
                    blue_model=bm if arena_task.is_pvp else None,
                    blue_harness=bh if arena_task.is_pvp else None,
                    bots_per_team=args.bots_per_team,
                    effort=args.effort,
                    replan_interval_s=args.replan_interval,
                    rcon=rcon,
                    arena_mgr=arena_mgr,
                    bot_client=bot_client,
                    spectator=args.spectator,
                    record_dir=args.record_dir,
                    log_path=args.out,
                )
                print(f"-> {rec['summary']} | stats={rec['team_stats']}", flush=True)
    finally:
        bot_client.stop()


if __name__ == "__main__":
    main()
