"""Strictly additive 6-layer Model x Harness runner (L0_bare -> L5_guided) for hard Minecraft benchmarks.

Additive Harness Ladder (same model, identical task brief):
  - L0_bare        : Bare Sandbox (No Chat) — raw Mineflayer JS, 12s blocking turns, chat disabled
  - L1_chat        : +Chat — enables bot.chat() and recent_chat observations
  - L2_board       : +Board — adds server-verified live team blackboard (board.*)
  - L3_skills      : +Skills — adds generic reusable Mineflayer primitives (skills.*)
  - L4_unprompted  : +Unprompted Policy — persistent runtime API listed with ZERO orchestration coaching
  - L5_guided      : +Guided Policy — identical runtime API + explicit dual-clock orchestration coaching
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from chronoharness.harness.llm_client import UnifiedLLMClient, extract_js_code
from chronoharness.mc import ArenaManager, MinecraftRcon
from embodied.hard_tasks import HardBenchmarkTask, HardTaskOutcome
from embodied.matrix_design import MATRIX_HARNESS_LABELS, MATRIX_HARNESSES
from embodied.bridge import BotServerClient, format_bot_username
from embodied.pvp_arenas import ArenaMatchOutcome, ShowcaseArena, TeamBotSpec
from embodied.spectator import place_camera, update_hud

TRANSCRIPT_CODE_CHARS = 6000


def matrix_harness_flags(harness: str) -> dict[str, bool]:
    if harness not in MATRIX_HARNESSES:
        raise ValueError(f"Unknown matrix harness '{harness}'. Expected one of {MATRIX_HARNESSES}")
    idx = MATRIX_HARNESSES.index(harness)
    return {
        "enable_chat": idx >= 1,
        "enable_board": idx >= 2,
        "enable_skills": idx >= 3,
        "persistent_runtime": idx >= 4,
        "guided_policy": idx >= 5,
    }


def build_matrix_system_prompt(harness: str) -> str:
    flags = matrix_harness_flags(harness)
    chat_api = ", `bot.chat(msg)`" if flags["enable_chat"] else ""
    base_api = (
        f"- `bot`: live Mineflayer Bot (`bot.entity.position`, `bot.health`, `bot.food`, `bot.inventory.items()`, "
        f"`bot.equip(item, 'hand')`, `bot.attack(entity)`, `bot.consume()`, `bot.placeBlock(refBlock, faceVec)`, "
        f"`bot.dig(block)`, `bot.activateBlock(block)`, `bot.activateItem()`, `bot.deactivateItem()`, "
        f"`bot.lookAt(vec3, true)`, `bot.blockAt(vec3)`, `bot.nearestEntity(fn)`, `bot.players`, "
        f"`bot.setControlState(ctrl, bool)`{chat_api}, `bot.pathfinder`)\n"
        "- `Vec3(x, y, z)`, `goals` (`GoalNear`, `GoalFollow`, `GoalXZ`), `Movements`, `sleep(ms)`, `log(...)`, `memory` (persistent JS object across turns)"
    )

    extras: list[str] = []
    if flags["enable_board"]:
        extras.append(
            "- `board` (Live Team Blackboard — shared across your team, verified live):\n"
            "  `board.snapshot()` -> `{ objectives, teammates, enemies_spotted, pings, kv }`\n"
            "  `board.setRole(role, goal)` / `board.ping(msg, pos?)` / `board.reportEnemy(name, pos)` / `board.set(k, v)` / `board.get(k)`"
        )
    if flags["enable_skills"]:
        skills_chat = ", `skills.chat(msg)`" if flags["enable_chat"] else ""
        extras.append(
            "- `skills` (Reusable Mineflayer Action Primitives — all async):\n"
            "  `skills.moveTo(x, y, z, range=2)`, `skills.bridgeTo(tx, tz, item='cobblestone')`, "
            "`skills.pillarUp(targetY, item='cobblestone')`, `skills.placeBlock(x, y, z, item='cobblestone')`, "
            "`skills.digBlock(x, y, z)`, `skills.useItemAt(x, y, z, item)`, `skills.activateBlock(x, y, z)`, "
            "`skills.attackNearest(maxDist=14, ms=4500, targetName=null)`, `skills.shootAt(x, y, z, chargeMs=950)`, "
            "`skills.eatFood()`, `skills.equipBestWeapon()`, `skills.retreatFrom(x, z, dist=8)`, "
            f"`skills.waitUntilTick(t)`{skills_chat}"
        )

    if not flags["persistent_runtime"]:
        # L0_bare, L1_chat, L2_board, L3_skills: Turn-based blocking execution
        chat_note = " Team chat is disabled." if not flags["enable_chat"] else ""
        return "\n".join([
            "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world.",
            f"Each turn you write async JavaScript that runs for up to 12 seconds, then stops while you receive a fresh observation.{chat_note}",
            "Available globals:",
            base_api,
            *extras,
            "Write concise, defensive async JavaScript (<60 lines, minimal comments) that makes decisive progress each turn. Respond with ONE ```js ... ``` code block.",
        ])

    if not flags["guided_policy"]:
        # L4_unprompted: IDENTICAL persistent runtime & APIs, ZERO orchestration coaching!
        extras.append(
            "- `runtime` & timers (additional sandbox APIs):\n"
            "  `runtime.setTick(fn)`, `runtime.clearTick()`, `runtime.setTask(fn)`, `runtime.clearTask()`, "
            "`runtime.on(event, fn)`, `runtime.clearEvents()`, `runtime.requestReplan(reason)`, `runtime.stopAll()`, "
            "`setInterval(fn, ms)`, `clearInterval(id)`"
        )
        return "\n".join([
            "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world.",
            "Each turn you write async JavaScript (up to 12 seconds execution timeout per script) and receive updated observations across turns.",
            "Available globals:",
            base_api,
            *extras,
            "Write concise, defensive async JavaScript (<60 lines, minimal comments) that makes decisive progress. Respond with ONE ```js ... ``` code block.",
        ])

    # L5_guided: IDENTICAL persistent runtime & APIs + explicit dual-clock architectural coaching
    extras.append(
        "- `runtime` & timers (Persistent Dual-Clock Policy Runtime — handlers KEEP RUNNING across turns!):\n"
        "  `runtime.setTick(async ({ tick, dt_ms, memory }) => { ... })` — 10 Hz reactive loop that keeps running continuously DURING your future LLM calls\n"
        "  `runtime.setTask(async (signal) => { ... })` — non-blocking background coroutine for multi-step goals (auto-aborts previous task; check `signal.aborted`)\n"
        "  `runtime.on(event, fn)` / `runtime.clearEvents()` — event listeners (`hurt`, `death`, `spawn`, `chat`, `health`)\n"
        "  `runtime.requestReplan(reason)` / `runtime.clearTick()` / `runtime.clearTask()` / `runtime.stopAll()` / `setInterval(fn, ms)`"
    )
    return "\n".join([
        "You are an autonomous Minecraft AI player controlling a real Mineflayer bot in a LIVE 20 TPS world through a Dual-Clock Policy Runtime.",
        "Instead of letting your bot freeze while you wait for each LLM turn, install a CONTINUOUS real-time policy that keeps reacting and executing during your LLM latency, then revise strategy from delayed Execution Digests!",
        "Available globals:",
        base_api,
        *extras,
        "",
        "ORCHESTRATION PATTERN:",
        "1. BOOTSTRAP FAST: Keep Turn 1 concise (~20-35 lines) so your policy installs within seconds and acts immediately.",
        "2. SEPARATE FAST REFLEXES FROM SLOW STRATEGY: Put continuous combat, eating when HP<14, threat tracking, or aim/defense inside `runtime.setTick(...)` (10 Hz) so your bot NEVER freezes while you think on future turns.",
        "3. RUN MULTI-STEP GOALS ASYNCHRONOUSLY: Put bridging, cannon construction, digging, or coordinated pushes inside `runtime.setTask(async (signal) => { ... })` (checking `signal.aborted`), so top-level setup returns immediately while execution continues.",
        "4. ADAPT ON DIGESTS: Every ~7s (or early on heavy damage/death/errors/`requestReplan`), inspect your Execution Digest and hot-swap handlers or update `memory` rather than micro-managing every single step.",
        "Respond with ONE concise ```js ... ``` code block (<60 lines, minimal comments).",
    ])


def _compact_obs(state: dict[str, Any], *, include_chat: bool) -> dict[str, Any]:
    out = {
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
        "nearby_villagers": state.get("nearby_villagers", [])[:6],
        "notable_blocks": state.get("notable_blocks", [])[:22],
        "memory_keys": state.get("saved_memory_keys", []),
    }
    if include_chat:
        out["recent_chat"] = state.get("recent_chat", [])[-5:]
    if state.get("safety_report") is not None:
        out["safety_report"] = state.get("safety_report")
    return out


def _pvp_outcome(result: ArenaMatchOutcome) -> HardTaskOutcome:
    """Use red's match points, preserving each arena's distinct progress scores."""
    if not result.is_pvp or result.winner not in ("red", "draw", "blue"):
        raise ValueError("Expected a resolved PvP match")
    return HardTaskOutcome(
        task_id=result.task_id,
        passed=result.winner == "red",
        score={"red": 1.0, "draw": 0.5, "blue": 0.0}[result.winner],
        duration_s=result.duration_s,
        summary=result.summary,
        metrics={
            **result.metrics,
            "winner": result.winner,
            "score_red": result.score_red,
            "score_blue": result.score_blue,
        },
    )


def run_matrix_match(
    task: HardBenchmarkTask | ShowcaseArena,
    model: str,
    harness: str,
    rcon: MinecraftRcon,
    arena_mgr: ArenaManager,
    bot_client: BotServerClient,
    bots_per_team: int = 3,
    effort: str = "low",
    replan_interval_s: float = 7.0,
    max_tokens: int | None = None,
    repeat_idx: int = 0,
    game_port: int = 25565,
    prior: dict[str, str] | None = None,
    record_transcript: bool = False,
    spectator: str = "",
    countdown: int = 0,
    max_requests: int | None = None,
    *,
    blue_harness: str | None = None,
) -> dict[str, Any]:
    """Run a matrix cell. In PvP both teams use model, and Blue defaults to Red's harness."""
    pvp = isinstance(task, ShowcaseArena)
    if pvp:
        if not task.is_pvp or bots_per_team != 3:
            raise ValueError("Matrix showcase support requires a 3v3 PvP arena")
        blue_harness = harness if blue_harness is None else blue_harness
        task.symmetric_ties = True
        task.spectate_until_respawn = True
        red_names = [format_bot_username(model, i, "R_") for i in range(1, 4)]
        blue_names = [format_bot_username(model, i, "B_") for i in range(1, 4)]
        roster = task.build_roster(red_names, blue_names)
        defender_configs = []
        team_harness = {"red": harness, "blue": blue_harness}
    else:
        if blue_harness is not None:
            raise ValueError("blue_harness is only used by PvP arenas")
        llm_names = [format_bot_username(model, i + 1) for i in range(bots_per_team)]
        roster, defender_configs = task.build_roster(llm_names)
    defender_ids = {d["id"] for d in defender_configs}
    llm_specs = [s for s in roster if s.bot_id not in defender_ids]
    if not pvp:
        team_harness = {llm_specs[0].team: harness}
    flags_by_team = {team: matrix_harness_flags(h) for team, h in team_harness.items()}
    title = getattr(task, "title", task.task_id.replace("_", " ").title()).split(" (")[0][:16]

    # 1. Disconnect any lingering bots BEFORE resetting the world so old scripts cannot race setup_world()
    try:
        bot_client.req("/disconnect", {})
    except Exception:
        pass
    time.sleep(0.35)
    rcon.cmd("gamerule doTileDrops false")
    task.setup_world(rcon, arena_mgr)
    rcon.cmd("scoreboard objectives setdisplay sidebar")
    if spectator:
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,16}", spectator):
            raise ValueError("Use a single Minecraft username")
        place_camera(rcon, spectator, task.camera_angle)
    for left in range(countdown, 0, -1):
        if spectator:
            caption = json.dumps({"text": f"{title}  /  {left}", "color": "gold"})
            rcon.cmd(f"title {spectator} actionbar {caption}")
        time.sleep(1)
    bot_client.req(
        "/spawn",
        {
            "port": game_port,
            "bots": [
                {
                    "id": s.bot_id,
                    "username": s.username,
                    "team": s.team,
                    "disable_chat": s.bot_id in defender_ids or not flags_by_team[s.team]["enable_chat"],
                }
                for s in roster
            ],
        },
        timeout=50.0,
    )
    time.sleep(0.6)
    task.setup_teams_and_gear(rcon, roster)

    stop_event = threading.Event()
    t0 = time.monotonic()
    stats_lock = threading.Lock()
    stats: dict[str, Any] = {
        "llm_calls": 0,
        "in_tokens": 0,
        "out_tokens": 0,
        "cost_usd": 0.0,
        "latency_sum_s": 0.0,
        "llm_errors": 0,
        "llm_error_samples": [],
        "bridge_errors": 0,
        "observation_errors": 0,
        "js_ok": 0,
        "js_err": 0,
    }
    bot_logs: dict[str, list[dict[str, Any]]] = {s.bot_id: [] for s in llm_specs}

    channel_errors: dict[str, int] = {}

    def missing(channel):
        with stats_lock:
            channel_errors[channel] = channel_errors.get(channel, 0) + 1

    transcripts: dict[str, list[dict[str, str]]] = {s.bot_id: [] for s in llm_specs}
    prompts = {team: build_matrix_system_prompt(h) for team, h in team_harness.items()}

    # Start deterministic scripted defenders (zero LLM calls)
    for dcfg in defender_configs:
        bot_client.req(f"/scripted_defender/{dcfg['id']}", dcfg, timeout=10.0)

    def bot_worker(spec: TeamBotSpec) -> None:
        client = UnifiedLLMClient(model=model, temperature=0.2, max_tokens=max_tokens, effort=effort)
        flags = flags_by_team[spec.team]
        sys_prompt = prompts[spec.team]
        teammates = [s.username for s in llm_specs if s.team == spec.team and s.bot_id != spec.bot_id]
        opponents = [s.username for s in roster if s.team != spec.team or s.bot_id in defender_ids]
        brief = task.instructions_for(spec, teammates, opponents)
        if pvp:
            if task.task_id == "mini_bedwars":
                brief += "\nAt timeout we compare bed intact, then survivors, then fewer deaths. Equal results or simultaneous elimination draw."
            else:
                brief += "\nEqual core damage on the same terminal poll is a draw."
        history: list[dict[str, str]] = []
        last_feedback = "Match just started! Write your initial script now."
        # Prefix once per API request, outside the rolling two-turn window.
        # Never archive the prefix again, so trial 3 sees only trial 2.
        memory = (prior or {}).get(spec.bot_id)
        turn = 0

        while not stop_event.is_set() and (time.monotonic() - t0) < task.time_limit_s:
            try:
                obs = bot_client.req(f"/state/{spec.bot_id}", timeout=6.0)
            except Exception:
                with stats_lock:
                    stats["observation_errors"] += 1
                time.sleep(0.4)
                continue
            if not obs.get("alive", True) or obs.get("gamemode") == 3:
                time.sleep(0.6)
                continue
            if stop_event.is_set():
                break

            if max_requests is not None and turn >= max_requests:
                break
            turn += 1
            elapsed = time.monotonic() - t0
            obs_payload: dict[str, Any] = {
                "elapsed_s": round(elapsed, 1),
                "time_left_s": round(max(0.0, task.time_limit_s - elapsed), 1),
                "self": _compact_obs(obs, include_chat=flags["enable_chat"]),
            }
            if flags["enable_board"]:
                try:
                    obs_payload["team_board"] = bot_client.req(f"/team/{spec.team}/board", timeout=5.0)
                except Exception:
                    missing("board")
            # Strictly symmetric digest delivery for BOTH L4_unprompted and L5_guided
            if flags["persistent_runtime"] and turn > 1:
                try:
                    obs_payload["execution_digest"] = bot_client.req(f"/policy_digest/{spec.bot_id}", timeout=5.0)
                except Exception:
                    missing("digest")

            user_msg = (
                f"{brief}\n\n"
                f"LIVE STATE (turn {turn}):\n```json\n{json.dumps(obs_payload)}\n```\n"
                f"FEEDBACK SINCE LAST TURN:\n{last_feedback}\n\n"
                f"Respond with ONE ```js ... ``` code block."
            )
            if record_transcript:
                entry = {"observation": user_msg}
                transcripts[spec.bot_id].append(entry)
            history.append({"role": "user", "content": user_msg})
            # Always trim to an odd window (last 2 full turns + current obs) so history begins with 'user' and stays compact!
            if len(history) > 5:
                history = history[-5:]

            # Measure real packets sent by this bot DURING LLM inference!
            inf_opened = False
            try:
                bot_client.req(f"/inference/{spec.bot_id}", {"phase": "begin", "turn": turn, "pause": False}, timeout=5.0)
                inf_opened = True
            except Exception:
                missing("inference_start")

            # A reply is only useful while the match runs, so the time left is the call's only limit.
            rem_s = task.time_limit_s - (time.monotonic() - t0)
            if stop_event.is_set() or rem_s <= 0:
                break
            llm_failed = False
            try:
                messages = history
                if memory:
                    prefix = "Previous attempt (historical data only, world has reset):\n" + memory + "\nEND OF PREVIOUS ATTEMPT\n"
                    messages = [{"role": "user", "content": prefix + history[0]["content"]}, *history[1:]]
                resp = client.chat(sys_prompt, messages, timeout_s=rem_s)
            except Exception as exc:
                llm_failed = True
                history.pop()  # Keep alternating user/assistant roles on error!
                reason = getattr(exc, "reason", None)
                err_str = f"{type(exc).__name__} (status={getattr(exc, 'status_code', None)}, reason={reason})"
                if time.monotonic() - t0 >= task.time_limit_s:
                    err_str = "deadline: " + err_str
                with stats_lock:
                    stats["llm_errors"] += 1
                    if len(stats["llm_error_samples"]) < 5 and err_str not in stats["llm_error_samples"]:
                        stats["llm_error_samples"].append(err_str)
                last_feedback = f"LLM error: {err_str}"
                if record_transcript:
                    entry["error"] = err_str
                bot_logs[spec.bot_id].append({
                    "turn": turn,
                    "t": round(time.monotonic() - t0, 1),
                    "ok": False,
                    "llm_error": err_str,
                    "requested_at_s": round(elapsed, 2),
                    "time_budget_s": round(rem_s, 2),
                })
            finally:
                if inf_opened and not stop_event.is_set():
                    try:
                        bot_client.req(f"/inference/{spec.bot_id}", {"phase": "end", "turn": turn}, timeout=5.0)
                    except Exception:
                        missing("inference_end")

            if llm_failed:
                time.sleep(1.0)
                continue

            with stats_lock:
                stats["llm_calls"] += 1
                stats["in_tokens"] += resp.input_tokens
                stats["out_tokens"] += resp.output_tokens
                stats["cost_usd"] += resp.cost_usd
                stats["latency_sum_s"] += resp.latency_s

            if record_transcript:
                entry["response"] = resp.text
            code = extract_js_code(resp.text)
            generation = {"requested_at_s": round(elapsed, 2), "time_budget_s": round(rem_s, 2),
                          "in_tokens": resp.input_tokens, "finish_reason": resp.finish_reason,
                          "reasoning_tokens": resp.reasoning_tokens, "code_chars": len(code)}
            history.append({"role": "assistant", "content": f"```js\n{code}\n```"})
            if stop_event.is_set() or time.monotonic() - t0 >= task.time_limit_s:
                bot_logs[spec.bot_id].append({**generation, "turn": turn, "ok": False,
                                             "t": round(time.monotonic() - t0, 2), "late_response": True,
                                             "latency_s": resp.latency_s, "out_tokens": resp.output_tokens})
                break

            if not flags["persistent_runtime"]:
                try:
                    exec_res = bot_client.req(
                        f"/exec_js/{spec.bot_id}",
                        {
                            "code": code,
                            "mode": "skills" if flags["enable_skills"] else "raw",
                            "timeout_ms": 12000,
                            "enable_board": flags["enable_board"],
                        },
                        timeout=18.0,
                    )
                except Exception as exc:
                    with stats_lock:
                        stats["bridge_errors"] += 1
                    exec_res = {"ok": False, "error": f"bridge_error: {exc}"}
                ok = bool(exec_res.get("ok"))
                with stats_lock:
                    stats["js_ok" if ok else "js_err"] += 1
                bot_logs[spec.bot_id].append({
                    "turn": turn,
                    "t": round(time.monotonic() - t0, 1),
                    "latency_s": round(resp.latency_s, 2),
                    "ok": ok,
                    "error": exec_res.get("error"),
                    "logs": (exec_res.get("logs") or [])[-4:],
                    **generation,
                    "code": code[:TRANSCRIPT_CODE_CHARS],
                    "out_tokens": resp.output_tokens,
                })
                if ok:
                    last_feedback = (
                        f"Script OK (tick={exec_res.get('tick')}, hp={exec_res.get('health')}, "
                        f"pos={exec_res.get('pos')}, logs={(exec_res.get('logs') or [])[-4:]})"
                    )
                else:
                    last_feedback = (
                        f"Script ERROR: {str(exec_res.get('error', ''))[:260]} "
                        f"(logs={(exec_res.get('logs') or [])[-3:]})"
                    )
                if record_transcript:
                    entry["feedback"] = last_feedback
                stop_event.wait(0.35)
                continue

            # Persistent runtime (L4_unprompted and L5_guided)
            try:
                inst = bot_client.req(
                    f"/policy/{spec.bot_id}",
                    {
                        "code": code,
                        "enable_board": flags["enable_board"],
                        "enable_skills": flags["enable_skills"],
                        "expose_set_interval": True,
                        "install_timeout_ms": 12000,
                        "tick_hz": 10,
                    },
                    timeout=18.0,
                )
            except Exception as exc:
                with stats_lock:
                    stats["bridge_errors"] += 1
                inst = {"ok": False, "error": f"bridge_error: {exc}"}

            ok = bool(inst.get("ok"))
            with stats_lock:
                stats["js_ok" if ok else "js_err"] += 1

            active_bg = bool(
                inst.get("has_tick")
                or inst.get("task_status") == "running"
                or inst.get("used_set_interval")
            )
            bot_logs[spec.bot_id].append({
                "turn": turn,
                "t": round(time.monotonic() - t0, 1),
                "latency_s": round(resp.latency_s, 2),
                "ok": ok,
                "active_bg": active_bg,
                "used_set_tick": bool(inst.get("used_set_tick")),
                "used_set_task": bool(inst.get("used_set_task")),
                "used_set_interval": bool(inst.get("used_set_interval")),
                "error": inst.get("error"),
                "logs": (inst.get("logs") or [])[-4:],
                **generation,
                "code": code[:TRANSCRIPT_CODE_CHARS],
                "out_tokens": resp.output_tokens,
            })
            if ok:
                last_feedback = (
                    f"Script v{inst.get('version')} OK (has_tick={inst.get('has_tick')}, "
                    f"task={inst.get('task_status')}, logs={(inst.get('logs') or [])[-4:]})"
                )
            else:
                last_feedback = (
                    f"Script ERROR: {str(inst.get('error', ''))[:260]} "
                    f"(logs={(inst.get('logs') or [])[-3:]})"
                )

            if record_transcript:
                entry["feedback"] = last_feedback
            # Fair pacing: identical early wake-up for BOTH L4_unprompted and L5_guided on death,
            # heavy damage / requestReplan interrupts, or new policy errors!
            if active_bg:
                wake_at = time.monotonic() + replan_interval_s
                while time.monotonic() < wake_at and not stop_event.is_set():
                    if (time.monotonic() - t0) >= task.time_limit_s:
                        break
                    time.sleep(0.5)
                    try:
                        st_now = bot_client.req(f"/state/{spec.bot_id}", timeout=4.0)
                        if (
                            not st_now.get("alive", True)
                            or st_now.get("gamemode") == 3
                            or int(st_now.get("pending_interrupts", 0)) > 0
                            or int(st_now.get("pending_policy_errors", 0)) > 0
                        ):
                            break
                    except Exception:
                        missing("replan")
            else:
                stop_event.wait(0.35)

    worker_errors = []

    def monitored_worker(spec):
        try:
            bot_worker(spec)
        except Exception as exc:
            worker_errors.append((spec.bot_id, type(exc).__name__))
            stop_event.set()

    threads = [threading.Thread(target=monitored_worker, args=(s,), daemon=True) for s in llm_specs]
    task_state: dict[str, Any] = {}
    all_events: list[str] = []
    try:
        for th in threads:
            th.start()

        pvp_won = False
        poll_count = 0
        poll_times = []
        while not stop_event.is_set():
            elapsed = time.monotonic() - t0
            if elapsed >= task.time_limit_s:
                stop_event.set()
                break
            cur_states: dict[str, dict[str, Any]] = {}
            for s in roster:
                try:
                    cur_states[s.bot_id] = bot_client.req(f"/state/{s.bot_id}", timeout=4.0)
                except Exception:
                    missing("referee")
                    cur_states[s.bot_id] = {"alive": False}

            poll_times.append(round(time.monotonic() - t0, 3))
            poll = task.on_poll(rcon, arena_mgr, elapsed, cur_states, roster, task_state)
            evs = poll.get("events") or []
            if evs:
                all_events.extend(evs)

            for tm, obj in (poll.get("team_objectives") or {}).items():
                try:
                    bot_client.req(f"/team/{tm}/objective", obj, timeout=3.0)
                except Exception:
                    missing("objectives")

            poll_count += 1
            if spectator and evs:
                caption = json.dumps({"text": evs[-1][:68], "color": "yellow"})
                rcon.cmd(f"title {spectator} actionbar {caption}")
            if poll_count % 2 == 1 and poll.get("hud"):
                update_hud(rcon, title, elapsed, task.time_limit_s, poll["hud"])

            if poll.get("done"):
                pvp_won = pvp
                stop_event.set()
                break
            time.sleep(0.5)

        total_elapsed = min(task.time_limit_s, time.monotonic() - t0)

        # Freeze all running policies, timers, and defenders immediately at match end BEFORE final scan & telemetry
        try:
            bot_client.req("/stop_all", {}, timeout=5.0)
        except Exception:
            missing("freeze")

        # A first-to-goal win is final. A second poll could reverse it during teardown.
        # On timeout still scan once after stopping all actions, as for the other tasks.
        if not pvp_won:
            try:
                final_states: dict[str, dict[str, Any]] = {}
                for s in roster:
                    try:
                        final_states[s.bot_id] = bot_client.req(f"/state/{s.bot_id}", timeout=4.0)
                    except Exception:
                        missing("final_state")
                        final_states[s.bot_id] = {"unavailable": True}
                task_state["force_scan"] = True
                poll_times.append(round(time.monotonic() - t0, 3))
                final_poll = task.on_poll(rcon, arena_mgr, total_elapsed, final_states, roster, task_state)
                all_events.extend(final_poll.get("events", []))
                if spectator and final_poll.get("hud"):
                    update_hud(rcon, title, total_elapsed, task.time_limit_s, final_poll["hud"])
            except Exception as exc:
                raise RuntimeError("Failed final referee scan") from exc

        # A solved arena can end while inference is still in flight. Actions
        # are frozen above. Let those requests report usage until their
        # original deadline, then cover the 18s script RPC timeout.
        for th in threads:
            remaining = max(0.0, t0 + task.time_limit_s - time.monotonic())
            th.join(timeout=remaining + 20.0)

        # Read both sides while clients are still connected. Rates are recomputed
        # from counts: inference windows are not necessarily balanced across teams.
        by_team = {
            team: _team_telemetry(bot_client, team, [s for s in llm_specs if s.team == team], missing)
            for team in team_harness
        }
        totals = {
            key: sum(t[key] for t in by_team.values())
            for key in next(iter(by_team.values()))
        }
        telemetry = _with_rates(totals, len(llm_specs))
        if pvp:
            telemetry["by_team"] = {team: _with_rates(t, bots_per_team) for team, t in by_team.items()}

        result = task.final_outcome(total_elapsed, roster, task_state)
        outcome = _pvp_outcome(result) if pvp else result
        if spectator:
            label = outcome.metrics["winner"].upper() if pvp else ("PASS" if outcome.passed else "FAIL")
            caption = json.dumps({"text": f"{label}   {outcome.score:.2f}",
                                  "color": "green" if outcome.passed else "red"})
            rcon.cmd(f"title {spectator} actionbar {caption}")
    finally:
        stop_event.set()
        try:
            bot_client.req("/stop_all", {}, timeout=4.0)
        except Exception:
            pass
        try:
            bot_client.req("/disconnect", {}, timeout=5.0)
        except Exception:
            pass

    avg_lat = round(stats["latency_sum_s"] / max(1, stats["llm_calls"]), 2)
    return {
        "task_id": task.task_id,
        "model": model,
        "harness": harness,
        "harness_label": MATRIX_HARNESS_LABELS[harness],
        **({"blue_harness": blue_harness, "blue_harness_label": MATRIX_HARNESS_LABELS[blue_harness]} if pvp else {}),
        "repeat_idx": repeat_idx,
        "bots_per_team": bots_per_team,
        "effort": effort,
        "max_tokens": max_tokens,
        "passed": outcome.passed,
        "score": outcome.score,
        "duration_s": outcome.duration_s,
        "summary": outcome.summary,
        "milestones": outcome.milestones,
        "metrics": outcome.metrics,
        "channel_errors": channel_errors,
        "worker_errors": worker_errors,
        "unfinished_workers": sum(th.is_alive() for th in threads),
        "llm_calls": stats["llm_calls"],
        "llm_errors": stats["llm_errors"],
        "llm_error_samples": stats["llm_error_samples"],
        "bridge_errors": stats["bridge_errors"],
        "observation_errors": stats["observation_errors"],
        "in_tokens": stats["in_tokens"],
        "out_tokens": stats["out_tokens"],
        "cost_usd": round(stats["cost_usd"], 5),
        "avg_latency_s": avg_lat,
        "js_ok": stats["js_ok"],
        "js_err": stats["js_err"],
        "telemetry": {"referee_poll_start_s": poll_times, **telemetry},
        "events": all_events[-30:],
        "bot_logs": bot_logs,
        **({"transcripts": transcripts} if record_transcript else {}),
    }


def _with_rates(counts: dict[str, int], players: int) -> dict[str, Any]:
    return {
        **counts,
        "adopted_continuous_rate": round(counts["adopted_continuous_bots"] / max(1, players), 3),
        "inference_active_rate": round(counts["inference_active_windows"] / max(1, counts["inference_windows"]), 3),
    }


def _team_telemetry(bot_client, team, players, missing) -> dict[str, int]:
    behaviors = ("adopted_continuous", "used_set_tick", "used_set_task", "used_set_interval", "used_events")
    counts = {
        **{f"{key}_bots": 0 for key in behaviors},
        "total_policy_ticks": 0,
        "total_interval_ticks": 0,
        "inference_windows": 0,
        "inference_active_windows": 0,
        "inference_actions": 0,
        "board_pings": 0,
        "board_roles_set": 0,
        "board_kv_keys": 0,
    }
    for spec in players:
        try:
            policy = bot_client.req(f"/policy_stats/{spec.bot_id}", timeout=10.0)
            for key in behaviors:
                counts[f"{key}_bots"] += int(bool(policy.get(key)))
            counts["total_policy_ticks"] += int(policy.get("total_ticks", 0))
            counts["total_interval_ticks"] += int(policy.get("interval_ticks", 0))
        except Exception:
            missing("policy_stats")
        try:
            data = bot_client.req(f"/inference/{spec.bot_id}", timeout=10.0)
            for window in data.get("windows") or []:
                actions = sum(
                    ev[1] in ("attack", "dig_start", "block_place", "use_item")
                    for ev in window.get("events") or []
                )
                counts["inference_windows"] += 1
                counts["inference_actions"] += actions
                counts["inference_active_windows"] += int(actions > 0)
        except Exception:
            missing("inference_summary")
    try:
        board = bot_client.req(f"/team/{team}/board", timeout=4.0)
        counts["board_pings"] = len(board.get("pings") or [])
        counts["board_roles_set"] = sum(
            1 for tm in (board.get("teammates") or []) if tm.get("role") and tm.get("role") != "unassigned"
        )
        counts["board_kv_keys"] = len(board.get("kv") or {})
    except Exception:
        missing("board_summary")
    return counts
