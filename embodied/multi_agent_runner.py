"""Real-Time Multi-Agent Embodied Minecraft Harness Runner (H0_vanilla_chat, H1_shared_board, H2_tick_runtime)."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from chronoharness.harness.llm_client import UnifiedLLMClient, extract_json_object
from chronoharness.mc import ArenaManager, MinecraftRcon
from embodied.bridge import BotServerClient, format_bot_username
from embodied.spectator import update_hud
from embodied.tasks import EmbodiedMatchResult, EmbodiedTask, kit_bot


EMBODIED_HARNESSES = (
    "H0_vanilla_chat",   # Independent Mineflayer bots + raw obs + 1 action/call + free-form chat
    "H1_shared_board",   # + Verified Shared Spatial Blackboard (DeLM-style progress, claims, sync clock)
    "H2_tick_runtime",   # H1 + Dual-Clock Tick-Synced Skill Runtime (`run_program` with `at_tick` barriers)
)


@dataclass
class EmbodiedEpisodeRecord:
    task_id: str
    harness: str
    model: str
    num_bots: int
    repeat_idx: int
    passed: bool
    score: float
    duration_s: float
    summary: str
    total_llm_calls: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    metrics: dict[str, Any] = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    bot_logs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


class SharedSpatialBlackboard:
    """Thread-safe verified shared state ledger (W10 DeLM intervention for H1 & H2)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.claims: dict[str, str] = {}          # username -> claimed subgoal/zone
        self.sync_proposals: dict[str, int] = {}  # label -> target world_tick
        self.notes: list[str] = []                # compact verified status notes
        self.progress: dict[str, Any] = {}
        self.arena_events: list[str] = []

    def update_from_referee(self, progress: dict[str, Any], events: list[str]) -> None:
        with self._lock:
            self.progress = progress
            if events:
                self.arena_events.extend(events)
                self.arena_events = self.arena_events[-10:]

    def post_update(self, username: str, claim: str | None = None, sync_label: str | None = None, sync_tick: int | None = None, note: str | None = None) -> None:
        with self._lock:
            if claim:
                self.claims[username] = str(claim)[:80]
            if sync_label and sync_tick is not None:
                self.sync_proposals[str(sync_label)[:40]] = int(sync_tick)
            if note:
                self.notes.append(f"{username}: {str(note)[:100]}")
                self.notes = self.notes[-8:]

    def render(self) -> str:
        with self._lock:
            lines = ["=== SHARED SPATIAL BLACKBOARD (LIVE VERIFIED STATE) ==="]
            lines.append(f"Verified Progress: {json.dumps(self.progress)}")
            lines.append(f"Team Role/Zone Claims: {json.dumps(self.claims) if self.claims else '(none yet — claim a non-overlapping role!)'}")
            if self.sync_proposals:
                lines.append(f"Shared Sync-Tick Clocks: {json.dumps(self.sync_proposals)}")
            if self.arena_events:
                lines.append("Recent Arena Events: " + " | ".join(self.arena_events[-5:]))
            if self.notes:
                lines.append("Team Notes: " + " | ".join(self.notes[-4:]))
            return "\n".join(lines)


def _bot_system_prompt(harness: str) -> str:
    actions_doc = (
        "AVAILABLE EMBODIED ACTIONS:\n"
        '- `move_to`: {"action": "move_to", "x": 15, "y": 5, "z": -4, "range": 1}\n'
        '- `pillar_up`: {"action": "pillar_up", "target_y": 7, "item": "cobblestone"} (jumps & stacks blocks under feet up to target_y!)\n'
        '- `place_block`: {"action": "place_block", "x": 5, "y": 6, "z": 0, "item": "cobblestone"}\n'
        '- `bridge_to`: {"action": "bridge_to", "target_x": 13, "target_z": 0, "item": "cobblestone"} (safely bridges across open gaps!)\n'
        '- `use_item_at`: {"action": "use_item_at", "x": 4, "y": 0, "z": 0, "item": "flint_and_steel"}\n'
        '- `activate_block`: {"action": "activate_block", "x": 16, "y": 5, "z": -4} (flips lever or presses button)\n'
        '- `wait_until_tick`: {"action": "wait_until_tick", "target_tick": 19500}\n'
        '- `wait`: {"action": "wait", "seconds": 2}\n'
        '- `chat`: {"action": "chat", "message": "brief message to teammates"}\n'
    )
    if harness == "H0_vanilla_chat":
        return (
            "You are an embodied AI player in a LIVE, REAL-TIME (20 ticks/sec) Minecraft world.\n"
            "The world keeps ticking while you think! Emit ONE action JSON per turn.\n"
            + actions_doc
            + '\nRespond ONLY with ONE JSON block:\n```json\n{"thought": "1-sentence plan", "action": "...", ...}\n```'
        )
    if harness == "H1_shared_board":
        return (
            "You are an embodied AI player in a LIVE, REAL-TIME (20 ticks/sec) Minecraft world with a Shared Spatial Blackboard.\n"
            "Read the Shared Blackboard to avoid colliding or duplicating work with teammates. Claim a distinct zone/role!\n"
            + actions_doc
            + '\nRespond ONLY with ONE JSON block (you may update the blackboard in the SAME turn as your action):\n'
            '```json\n{\n  "thought": "1-sentence plan",\n  "claim": "my non-overlapping zone/role",\n'
            '  "sync_label": "optional_sync_event",\n  "sync_tick": null,\n  "note": "optional short verified update",\n'
            '  "action": "...", ...\n}\n```'
        )
    # H2_tick_runtime
    return (
        "You are an embodied AI player in a LIVE, REAL-TIME (20 ticks/sec) Minecraft world with BOTH a Shared Spatial Blackboard AND a Zero-Latency Tick-Synced Skill Runtime (`run_program`).\n"
        "IMPORTANT: Instead of calling the LLM after every single block or tick, compile a MULTI-STEP `run_program`! "
        "Any step may include `\"at_tick\": <world_tick>` so your body waits at zero latency and executes on the EXACT synchronized world tick!\n"
        + actions_doc
        + '- `run_program`: {"action": "run_program", "abort_on_damage": true, "steps": [{"action": "pillar_up", "target_y": 7, "item": "cobblestone"}, {"action": "place_block", "x": 5, "y": 6, "z": 0, "item": "cobblestone"}, {"at_tick": 19500, "action": "activate_block", "x": 16, "y": 5, "z": -4}]}\n'
        '\nRespond ONLY with ONE JSON block:\n```json\n{\n  "thought": "1-sentence plan",\n  "claim": "my non-overlapping zone/role",\n'
        '  "sync_label": "optional_sync_event",\n  "sync_tick": null,\n  "note": "optional short update",\n'
        '  "action": "run_program",\n  "steps": [...]\n}\n```'
    )


def run_embodied_match(
    task: EmbodiedTask,
    harness: str,
    model: str,
    num_bots: int,
    rcon: MinecraftRcon,
    arena: ArenaManager,
    bot_client: BotServerClient,
    repeat_idx: int = 0,
    log_path: Path | None = None,
) -> EmbodiedEpisodeRecord:
    """Run one complete real-time multi-agent embodied Minecraft match."""
    if harness not in EMBODIED_HARNESSES:
        raise ValueError(f"Unknown embodied harness: {harness}")

    # 1. Reset world and spawn live Mineflayer bots named after the model!
    bot_client.req("/disconnect", {})
    task.setup_world(rcon, arena)
    spawns = task.bot_spawns(num_bots)
    for idx, s in enumerate(spawns, start=1):
        s.username = format_bot_username(model, idx)
    bot_client.req("/spawn", {"bots": [{"id": s.bot_id, "username": s.username} for s in spawns]})
    for s in spawns:
        kit_bot(rcon, s)
        rcon.cmd(f"effect give {s.username} minecraft:saturation 999 5 true")
    time.sleep(0.8)

    all_usernames = [s.username for s in spawns]
    stop_event = threading.Event()
    board = SharedSpatialBlackboard()
    task_state: dict[str, Any] = {}
    all_events: list[str] = []
    latest_states: dict[str, dict[str, Any]] = {}
    state_lock = threading.Lock()

    stats_lock = threading.Lock()
    stats = {"calls": 0, "in_tok": 0, "out_tok": 0, "cost": 0.0}
    bot_logs: dict[str, list[dict[str, Any]]] = {s.bot_id: [] for s in spawns}

    t_start = time.monotonic()
    system = _bot_system_prompt(harness)

    # Initial poll to populate board
    for s in spawns:
        latest_states[s.bot_id] = bot_client.req(f"/state/{s.bot_id}")
    init_poll = task.on_tick_poll(rcon, arena, 0.0, latest_states, task_state)
    board.update_from_referee(init_poll.get("progress", {}), init_poll.get("events", []))

    def bot_worker(spec) -> None:
        client = UnifiedLLMClient(model=model, max_tokens=2048)
        brief = task.task_instructions(spec.username, all_usernames)
        history: list[dict[str, str]] = []
        last_action_result: dict[str, Any] | None = None
        turn = 0

        while not stop_event.is_set() and (time.monotonic() - t_start) < task.time_limit_s:
            turn += 1
            try:
                st = bot_client.req(f"/state/{spec.bot_id}", timeout=10.0)
            except Exception as e:
                bot_logs[spec.bot_id].append({"turn": turn, "error": f"state_err: {e}"})
                time.sleep(0.5)
                continue
            with state_lock:
                latest_states[spec.bot_id] = st
            if not st.get("alive", False):
                time.sleep(1.0)
                continue

            elapsed = time.monotonic() - t_start
            rem = max(0.0, task.time_limit_s - elapsed)
            obs_parts = [
                brief if turn == 1 else f"Turn {turn} | Elapsed: {elapsed:.1f}s / {task.time_limit_s:.0f}s (remaining: {rem:.1f}s)",
                f"MY STATE: pos={st['pos']} hp={st['health']} world_tick={st['world_tick']} inv={st['inventory']}",
                f"TEAMMATES: {st['teammates']}",
            ]
            if st.get("recent_chat"):
                obs_parts.append(f"RECENT CHAT: {st['recent_chat'][-5:]}")
            if harness == "H0_vanilla_chat" and st.get("notable_blocks"):
                obs_parts.append(f"NEARBY BLOCKS: {st['notable_blocks'][:15]}")
            if harness in ("H1_shared_board", "H2_tick_runtime"):
                obs_parts.append(board.render())
            if last_action_result is not None:
                obs_parts.append(f"PREVIOUS ACTION RESULT: {json.dumps(last_action_result)[:400]}")

            user_msg = "\n".join(obs_parts)
            # Keep bounded rolling history (turn 1 brief + last 4 turns) to stay fast in real time
            if len(history) > 12:
                history = history[:2] + history[-8:]
            history.append({"role": "user", "content": user_msg})

            try:
                resp = client.chat(system, history)
            except Exception as e:
                bot_logs[spec.bot_id].append({"turn": turn, "error": f"llm_err: {e}"})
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

            try:
                cmd_obj = extract_json_object(resp.text)
            except ValueError as e:
                last_action_result = {"ok": False, "error": f"JSON parse error: {e}"}
                bot_logs[spec.bot_id].append({"turn": turn, "parse_error": str(e)})
                continue

            if harness in ("H1_shared_board", "H2_tick_runtime"):
                board.post_update(
                    spec.username,
                    claim=cmd_obj.get("claim"),
                    sync_label=cmd_obj.get("sync_label"),
                    sync_tick=cmd_obj.get("sync_tick"),
                    note=cmd_obj.get("note"),
                )

            # Enforce harness boundary: H0/H1 cannot use run_program!
            if harness != "H2_tick_runtime" and cmd_obj.get("action") == "run_program":
                steps = cmd_obj.get("steps") or []
                cmd_obj = steps[0] if steps else {"action": "wait", "seconds": 1}

            try:
                act_res = bot_client.req(f"/action/{spec.bot_id}", cmd_obj, timeout=30.0)
            except Exception as e:
                act_res = {"ok": False, "error": f"exec_err: {e}"}
            last_action_result = act_res
            bot_logs[spec.bot_id].append({
                "turn": turn,
                "elapsed_s": round(time.monotonic() - t_start, 1),
                "llm_s": round(resp.latency_s, 2),
                "action": cmd_obj.get("action"),
                "ok": act_res.get("ok"),
                "error": act_res.get("error"),
            })

    # Launch all bot threads concurrently!
    threads = [threading.Thread(target=bot_worker, args=(s,), daemon=True) for s in spawns]
    for th in threads:
        th.start()

    # Main thread acts as live arena referee (handles hazards, resets, early PASS)
    while not stop_event.is_set():
        elapsed = time.monotonic() - t_start
        if elapsed >= task.time_limit_s:
            stop_event.set()
            break
        # Refresh bot states for referee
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
        board.update_from_referee(poll.get("progress", {}), evs)
        # Update live Minecraft sidebar HUD every ~1s
        if int(elapsed * 2) % 2 == 0:
            update_hud(rcon, f"{harness.split('_', 1)[0]} | {task.task_id}", elapsed, task.time_limit_s, poll.get("progress", {}))
        if poll.get("done"):
            stop_event.set()
            break
        time.sleep(0.5)

    # Wait briefly for bot threads to exit cleanly
    for th in threads:
        th.join(timeout=4.0)

    total_elapsed = min(task.time_limit_s, time.monotonic() - t_start)
    with state_lock:
        final_states = dict(latest_states)
    res: EmbodiedMatchResult = task.final_score(rcon, arena, total_elapsed, final_states, task_state)

    try:
        bot_client.req("/disconnect", {})
    except Exception:
        pass

    rec = EmbodiedEpisodeRecord(
        task_id=task.task_id,
        harness=harness,
        model=model,
        num_bots=num_bots,
        repeat_idx=repeat_idx,
        passed=res.passed,
        score=res.score,
        duration_s=res.duration_s,
        summary=res.summary,
        total_llm_calls=stats["calls"],
        total_input_tokens=stats["in_tok"],
        total_output_tokens=stats["out_tok"],
        total_cost_usd=round(stats["cost"], 5),
        metrics=res.metrics,
        events=all_events,
        bot_logs=bot_logs,
    )
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(asdict(rec)) + "\n")
    return rec
