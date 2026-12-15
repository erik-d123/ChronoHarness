"""Intervention 3: Real-Time Sync Latency Runner vs. Time-Decoupled Tick-Schedule Runtime."""

from __future__ import annotations

from typing import Any

from chronoharness.mc import ArenaManager, MinecraftRcon, SimulationTrace, TickTelemetryRecorder
from chronoharness.tasks.base import TaskEvalResult
from chronoharness.tasks.live_timing import LiveTask
from .llm_client import UnifiedLLMClient, extract_json_object


LIVE_SYNC_SYSTEM = """You are controlling a live, real-time Minecraft world running at 20 game ticks per second.
IMPORTANT: Time continues advancing in the world WHILE you think and generate each response!
On each turn, output a JSON object with your next immediate action:
```json
{
  "reasoning": "brief thought",
  "action": "ignite_propellant | ignite_payload | open_gate | wait | done",
  "count": 3,
  "wait_ticks": 10
}
```
Only emit ONE action per turn. Use `"done"` once you want the simulation to finish playing out."""

MAX_STEPS = 6  # LLM turns per trial


def run_live_sync_trial(
    task: LiveTask,
    client: UnifiedLLMClient,
    rcon: MinecraftRcon,
    arena: ArenaManager,
    recorder: TickTelemetryRecorder,
) -> tuple[TaskEvalResult, dict[str, Any]]:
    """
    Baseline H0 for Family 3: Synchronous turn-by-turn live control.
    Between the observation and action execution, the server advances by
    `round(llm_latency_s * 20)` real-time game ticks!
    """
    task.setup_environment(rcon, arena)
    rcon.tick_freeze()
    for c in task.start_commands:
        rcon.cmd(c)

    current_tick = 0
    total_tokens_in = 0
    total_tokens_out = 0
    total_cost = 0.0
    total_latency_s = 0.0
    action_log: list[dict[str, Any]] = []
    pending: dict[int, list[str]] = {}  # trial tick -> delayed commands of earlier actions (the gate closing)
    trace = SimulationTrace()

    def advance(ticks: int, fire_pending: bool = True) -> None:
        """Step the world and append what the recorder saw to the trial trace, shifted to trial ticks."""
        nonlocal current_tick
        due = [t for t in pending if current_tick < t <= current_tick + ticks] if fire_pending else []
        sub = recorder.run_and_record(
            total_ticks=ticks,
            step_size=task.step_size,
            scheduled_commands={t - current_tick: pending.pop(t) for t in due},
            track_entity_types=task.track_entity_types,
        )
        for ev in sub.events:
            ev.tick += current_tick
            trace.events.append(ev)
        for tag, snaps in sub.entity_tracks.items():
            for s in snaps:
                s.tick += current_tick
            trace.entity_tracks.setdefault(tag, []).extend(snaps)
        trace.max_tnt_x = max(trace.max_tnt_x, sub.max_tnt_x)
        for det in sub.detonations:
            det["tick"] += current_tick
            trace.detonations.append(det)
        current_tick += ticks

    messages: list[dict[str, str]] = [
        {"role": "user", "content": task.prompt_spec() + "\n\nCurrent game tick: t=0. Emit your first action JSON."}
    ]

    for step in range(MAX_STEPS):
        if current_tick >= task.total_ticks:
            break
        resp = client.chat(LIVE_SYNC_SYSTEM, messages)
        total_tokens_in += resp.input_tokens
        total_tokens_out += resp.output_tokens
        total_cost += resp.cost_usd
        total_latency_s += resp.latency_s
        messages.append({"role": "assistant", "content": resp.text})

        # Advance Minecraft by real wall-clock inference latency (20 TPS)!
        latency_ticks = max(2, int(round(resp.latency_s * 20)))
        step_ticks = min(latency_ticks, task.total_ticks - current_tick)
        advance(step_ticks)

        try:
            act = extract_json_object(resp.text)
        except ValueError:
            act = {"action": "wait", "wait_ticks": 4}

        action_name = act.get("action", "done")
        action_log.append({
            "step": step,
            "llm_latency_s": round(resp.latency_s, 2),
            "latency_ticks_elapsed": step_ticks,
            "executed_at_tick": current_tick,
            "action": act,
        })

        if action_name == "done":
            break
        elif action_name == "wait":
            # waits never fire pending commands, a gate close that falls due inside one is skipped for good
            advance(max(2, min(int(act.get("wait_ticks", 10)), task.total_ticks - current_tick)), fire_pending=False)
        else:
            timed = task.action_to_commands(act)
            for c in timed.pop(0, []):
                rcon.cmd(c)
            for delay, cmds in timed.items():
                pending[current_tick + delay] = cmds

        messages.append({
            "role": "user",
            "content": (
                f"Your API call took {resp.latency_s:.2f}s ({step_ticks} game ticks elapsed while thinking). "
                f"Action `{action_name}` executed at t={current_tick}/{task.total_ticks}. Emit next action JSON (or `done`)."
            ),
        })

    # Play out remaining simulation ticks
    rem = task.total_ticks - current_tick
    if rem > 0:
        advance(rem)

    eval_res = task.score_after_trace(arena, trace)
    eval_res.metrics["live_action_log"] = action_log

    meta = {
        "input_tokens": total_tokens_in,
        "output_tokens": total_tokens_out,
        "cost_usd": total_cost,
        "latency_s": total_latency_s,
    }
    return eval_res, meta
