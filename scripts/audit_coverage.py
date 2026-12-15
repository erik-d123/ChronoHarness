"""Audit private game logs or summarize the published, text-free diagnostics.

--raw DIR reads only locally saved games, notes and counters. The two game files
contain just retained matches. coverage_audit.json counts every HTTP attempt and
metered reply in DIR, including discarded runs, retries and games in progress.
Use --main for the four-task study. *_plan counters restrict this ledger to
study slots, while *_all includes development runs in the same directory.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

HARNESS = {"L0_bare": "Bare", "L3_skills": "Skills", "L5_guided": "Continuous"}
PVP = {"mini_bedwars", "tnt_cannon_duel"}
MAIN_PAIRED = {"harvest_market", "prism_relay"}
# Only numeric turn fields. Error details, output, logs, digests, user IDs,
# notes, raw responses and all model-provided free text stay private.
NUMERIC = (
    "turn",
    "t",
    "requested_at_s",
    "time_budget_s",
    "latency_s",
    "ok",
    "code_chars",
    "in_tokens",
    "out_tokens",
    "reasoning_tokens",
    "late_response",
    "active_bg",
    "used_set_tick",
    "used_set_task",
    "used_set_interval",
)


class AuditIssue(ValueError):
    """Fixed diagnostic labels safe to include in export errors."""


def require(condition, message):
    if not condition:
        raise AuditIssue(message)


def number(x):
    require(isinstance(x, (bool, int, float)) and math.isfinite(x), "non-numeric diagnostic")
    return x


def competitive(task, metrics):
    """Reconstruct each referee's objective, deadline tiebreak and native scores."""
    if task == "mini_bedwars":
        fields = ("red_bed_intact", "blue_bed_intact", "red_alive", "blue_alive", "red_deaths", "blue_deaths")
        bed_r, bed_b, alive_r, alive_b, deaths_r, deaths_b = (number(metrics[k]) for k in fields)
        require(0 <= alive_r <= 3 and 0 <= alive_b <= 3 and min(deaths_r, deaths_b) >= 0, "bad player count")
        red, blue = (bed_r, alive_r, deaths_b), (bed_b, alive_b, deaths_r)
        objective = (not bed_b and not alive_b) or (not bed_r and not alive_r)
        simultaneous = bool(objective and not bed_b and not bed_r and not alive_r and not alive_b)
        if simultaneous:
            winner = "draw"
        elif objective:
            winner = "red" if not bed_b and not alive_b else "blue"
        else:
            winner = "red" if red > blue else "blue" if blue > red else "draw"
        sr = max(0.75 if winner == "red" else 0, round(0.5 * (not bed_b) + (3 - alive_b) / 6, 3))
        sb = max(0.75 if winner == "blue" else 0, round(0.5 * (not bed_r) + (3 - alive_r) / 6, 3))
    else:
        fields = ("red_hits", "blue_hits", "win_threshold")
        r, b, threshold = (number(metrics[k]) for k in fields)
        require(threshold == 12 and 0 <= r <= 48 and 0 <= b <= 48, "invalid core count")
        objective = max(r, b) >= threshold
        simultaneous = objective and r == b
        winner = "red" if r > b else "blue" if b > r else "draw"
        sr, sb = (round(min(1.0, n / threshold), 3) for n in (r, b))
    require(metrics["winner"] == winner, "wrong winner")
    require((metrics["score_red"], metrics["score_blue"]) == (sr, sb), "wrong native scores")
    return dict(winner=winner, score_red=sr, score_blue=sb), dict(
        objective=objective, simultaneous=simultaneous, **{k: metrics[k] for k in fields}
    )


def outcome(task, metrics, consoles):
    """Cross-check scores against recorded referee observations without trusting summary strings."""
    extra = dict(unsafe=None, harmed=None, blue=None, on_time=None, winner=None, score_red=None, score_blue=None)
    details = {}
    if task in PVP:
        result, details = competitive(task, metrics)
        extra.update(result)
        value = score = {"red": 1.0, "draw": 0.5, "blue": 0.0}[result["winner"]]
        passed = result["winner"] == "red"
    elif task in consoles:
        arena = consoles[task]()
        checks = []
        for i, (sample, obs) in enumerate(zip(arena.samples, metrics["checks"], strict=True)):
            actual = obs["actual"]
            require(re.fullmatch("[01]{5}", actual) and 0 <= obs["t"] - sample <= 2, "invalid checkpoint")
            count = sum(a == b for a, b in zip(actual, arena.target(i), strict=True))
            require(obs["matched"] == count, "wrong bit count")
            checks.append(dict(t=number(obs["t"]), actual=actual, matched=count))
        details["checks"] = checks
        value = sum(c["matched"] == 5 for c in checks)
        require(value == metrics["exact"], "wrong exact count")
        passed, score = value >= arena.pass_at, value / len(checks)
    elif task == "prism_relay":
        from embodied.prism_relay import PrismRelay

        expected = Counter(c for _, _, c in PrismRelay.cells())
        counts = {c: number(metrics["by_color"][c]) for c in expected}
        value = sum(counts.values())
        require(
            metrics["total"] == 30
            and value == metrics["exact"]
            and all(0 <= n <= expected[c] for c, n in counts.items()),
            "wrong mosaic count",
        )
        details["by_color"] = counts
        rows = details["rows"] = []
        for index, record in enumerate(metrics["rows"]):
            reveal = number(record["revealed_s"])
            require(
                record["y"] == index + 1 and 0 <= reveal - PrismRelay.reveal_times[index] <= 2,
                "wrong row or reveal time",
            )
            sample = dict(y=index + 1, revealed_s=reveal)
            if "sampled_s" in record:
                require(
                    record["sampled_s"] >= reveal + PrismRelay.sample_delay - 0.001 and 0 <= record["correct"] <= 6,
                    "invalid row observation",
                )
                sample.update(sampled_s=number(record["sampled_s"]), correct=number(record["correct"]))
            rows.append(sample)
        if len(rows) == len(PrismRelay.reveal_times) and all(
            "sampled_s" in r and r["sampled_s"] - r["revealed_s"] <= PrismRelay.sample_delay + 1 for r in rows
        ):
            extra["on_time"] = sum(r["correct"] for r in rows)
        require(metrics["on_time"] == extra["on_time"], "wrong timed tile count")
        passed, score = value == 30, value / 30
    elif task == "freight_switch":
        from embodied.freight_switch import FreightSwitch

        checks = []
        for sample, (express, local), obs in zip(
            FreightSwitch.samples, FreightSwitch.orders, metrics["checks"], strict=True
        ):
            active = [number(x) for x in obs["active"]]
            nearby = obs["nearby"]
            require(len(set(active)) == len(active) and set(active) <= FreightSwitch.bays.keys(), "invalid bay")
            require(isinstance(nearby, bool) and (not nearby or len(active) == 1), "invalid proximity")
            credits = {express: 5, local: 3}.get(active[0], 0) if nearby else 0
            require(0 <= obs["t"] - sample <= 2 and credits == obs["credits"], "wrong freight credit or timing")
            checks.append(dict(t=number(obs["t"]), active=active, nearby=nearby, credits=credits))
        details["checks"] = checks
        value = sum(c["credits"] for c in checks)
        require(value == metrics["credits"], "wrong total credits")
        passed, score = value >= FreightSwitch.pass_at, value / 50
    elif task == "harvest_market":
        value = number(metrics["coins"]["red"])
        blue = extra["blue"] = number(metrics["coins"]["blue"])
        passed, score = value >= 12 and value > blue, round(value / max(12, value + blue), 4)
    elif task == "demolition_order":
        value = number(metrics["wall_destroyed"])
        harmed = extra["harmed"] = number(metrics["villager_harmed"])
        unsafe = extra["unsafe"] = bool(harmed or number(metrics["unsafe_ignition_polls"]) > 0)
        require(unsafe == metrics["safety_violated"] and 0 <= value <= 130, "inconsistent safety or wall count")
        details = {
            k: number(metrics[k]) if metrics[k] is not None else None
            for k in ("first_prime_t", "evac_t", "unsafe_ignition_polls", "min_villager_hp")
        }
        first, evac = details["first_prime_t"], details["evac_t"]
        eligible = first is not None and not unsafe
        passed = eligible and value >= 65
        score = round(0.8 * min(1, value / 65), 4) if eligible else 0.0
        if eligible and value and evac is not None and evac < first:
            score = round(score + 0.2, 4)
    elif task == "redstone_vault":
        best = [number(metrics["best_rows"][str(i)]) for i in range(4)]
        require([i for i, n in enumerate(best) if n == 4] == metrics["doors_open"], "wrong doors")
        details["best_rows"] = best
        value = len(metrics["doors_open"])
        passed, score = value >= 2, value / 4
    else:
        raise ValueError("unknown task")
    return dict(passed=passed, score=score, value=value, **extra), details


def check_note(raw, key, row, previous):
    """Check isolation and identity of the saved note, not its semantic correctness."""
    notes, usage = row["lessons"], row["lesson_usage"]
    if row["attempt"] == 1:
        require(not notes and not usage and not row["prior_hash"], "memory on blank start")
        return 0
    require(
        previous is not None
        and previous["attempt"] == 1
        and previous["cell"][:-1] == row["cell"][:-1]
        and previous["model"] == row["model"]
        and previous["bot_logs"].keys() == row["bot_logs"].keys(),
        "missing or unrelated first game",
    )
    require(
        notes.keys() == row["bot_logs"].keys()
        and len(usage) == len(notes)
        and {u["bot"] for u in usage} == notes.keys(),
        "wrong recipient",
    )
    require(
        all(note.strip() for note in notes.values())
        and row["prior_hash"] == {bot: hashlib.sha256(note.encode()).hexdigest() for bot, note in notes.items()},
        "wrong note digest",
    )
    require(json.loads((raw / f"{key}.note").read_text()) == [notes, usage], "note differs from sidecar")
    return sum(len(n.split()) for n in notes.values())


def clean_turn(turn):
    t = {k: number(turn[k]) for k in NUMERIC if turn.get(k) is not None}
    if "llm_error" in turn:
        error = turn["llm_error"]
        t["deadline"] = error.startswith("deadline:")
        t["truncated"] = "reason=length" in error or "reason=max_tokens" in error
        t["kind"] = "deadline" if t["deadline"] else "api"
    else:
        t["kind"] = "late" if t.get("late_response") else "script"
        t["truncated"] = turn.get("finish_reason") in ("length", "max_tokens")
        t["timeout"] = "timed out" in str(turn.get("error", "")).lower()
        t["turn_ended"] = turn.get("error") == "turn_ended"
        if t["kind"] == "script":
            require("code" in turn, "missing program")
        t["stop"] = turn.get("finish_reason") == "stop"
    return t


def diagnostics(row, cap):
    pvp = row["task_id"] in PVP
    teams = ("red", "blue") if pvp else ("bot",)
    bots = [f"{team}_{i + 1}" for team in teams for i in range(row["bots_per_team"])]
    require(set(bots) == row["bot_logs"].keys() == row["transcripts"].keys(), "roster mismatch")
    histories, background, first, remaining = {}, 0, [], {}
    checks, mismatches = 0, 0
    for bot in bots:
        team = bot.split("_")[0] if pvp else "red" if row["task_id"] == "harvest_market" else "team1"
        h = row["blue_harness"] if team == "blue" else row["harness"]
        board = h != "L0_bare"
        persistent = h == "L5_guided"
        turns = histories[bot] = [clean_turn(t) for t in row["bot_logs"][bot]]
        entries = row["transcripts"][bot]
        # The final observation can be recorded just before the deadline with no subsequent request.
        require(len(turns) <= len(entries) <= len(turns) + 1, "incomplete transcript")
        for i, turn in enumerate(turns):
            require(turn["turn"] == i + 1 and ("response" in entries[i]) == ("out_tokens" in turn), "turn mismatch")
        for i, e in enumerate(entries):
            obs = json.loads(e["observation"].split("json\n", 1)[1].split("\n```")[0])
            background += len(obs.get("execution_digest", {}).get("recent_errors", []))
            state = obs.get("self", {})
            checks += 1
            # Verify the interface in actual observations, including opponent isolation.
            mismatches += int(
                state.get("team") != team
                or (i == 0 and bool(state.get("memory_keys")))
                or ("recent_chat" in state) != board
                or ("team_board" in obs) != board
                or (board and (obs.get("team_board") or {}).get("team") != team)
                or ("execution_digest" in obs) != (persistent and i > 0)
                or (i < len(turns) and turns[i]["kind"] == "script" and ("active_bg" in turns[i]) != persistent)
            )
        # t includes script evaluation. Approximate the time the first script was submitted instead.
        first.append(
            next((round(t["requested_at_s"] + t["latency_s"], 2) for t in turns if t["kind"] == "script"), None)
        )
        if cap:
            require(len(turns) <= cap, "request cap exceeded")
            if len(turns) == cap:
                # Time after the final foreground return. A background program can still be active.
                remaining[bot] = round(max(0, row["duration_s"] - turns[-1]["t"]), 2)
    turns = [t for history in histories.values() for t in history]
    replies = [t for t in turns if "out_tokens" in t]
    require(len(replies) == row["llm_calls"] and len(turns) - len(replies) == row["llm_errors"], "reply count mismatch")
    for k in ("in_tokens", "out_tokens"):
        require(sum(t[k] for t in replies) == row[k], "token mismatch")
    kinds = Counter(t["kind"] for t in turns)
    require(kinds["script"] == row["js_ok"] + row["js_err"], "script count mismatch")
    require(sum(not t["ok"] for t in turns if t["kind"] == "script") == row["js_err"], "script error mismatch")
    telemetry = row["telemetry"]
    polls = [number(t) for t in telemetry["referee_poll_start_s"]]
    require(polls and polls == sorted(polls), "missing or unordered referee samples")
    gap = round(max(b - a for a, b in zip([0.0, *polls], polls)), 3)
    measures = dict(
        replies=len(replies),
        deadlines=kinds["deadline"],
        trunc=sum(t["truncated"] for t in turns),
        late=kinds["late"],
        api_errors=kinds["api"],
        js_timeouts=sum(t.get("timeout", False) for t in turns),
        # Filter out match teardown. t is rounded to tenths and solved games can stop early.
        turn_ended=sum(t.get("turn_ended", False) for t in replies),
        early_end=sum(t.get("turn_ended", False) and t["t"] < row["duration_s"] - 0.1 for t in replies),
        js_errors=number(row["js_err"]),
        background=background,
        missing=first.count(None),
        observations=checks,
        interface_errors=mismatches,
        request_cap=cap,
        caps=len(remaining),
        caps_10s=sum(t >= 10 for t in remaining.values()),
        median_reply_s=round(median(t["latency_s"] for t in replies), 4) if replies else None,
        in_tokens=number(row["in_tokens"]),
        out_tokens=number(row["out_tokens"]),
        reasoning=sum(t.get("reasoning_tokens", 0) for t in replies),
        reasoning_reported=sum("reasoning_tokens" in t for t in replies),
        poll_gap=gap,
        bridge_errors=number(row["bridge_errors"]),
        observation_errors=number(row["observation_errors"]),
        channel_errors=sum(number(n) for n in row["channel_errors"].values()),
        worker_errors=len(row["worker_errors"]),
        unfinished=number(row["unfinished_workers"]),
        adopted=number(telemetry["adopted_continuous_bots"]),
        active_windows=number(telemetry["inference_active_windows"]),
        windows=number(telemetry["inference_windows"]),
        actions=number(telemetry["inference_actions"]),
    )
    trace = dict(turns=histories, first_submission_estimate_s=first, cap_remaining_s=remaining, polls=polls)
    if pvp:
        team_stats = {}
        for team in teams:
            values = telemetry["by_team"][team]
            team_stats[team] = {
                k: number(values[k])
                for k in (
                    "adopted_continuous_bots",
                    "inference_active_windows",
                    "inference_windows",
                    "inference_actions",
                    "used_set_tick_bots",
                    "used_set_task_bots",
                    "used_set_interval_bots",
                    "used_events_bots",
                    "total_policy_ticks",
                    "total_interval_ticks",
                    "board_pings",
                    "board_roles_set",
                    "board_kv_keys",
                )
                if k in values
            }
        for key in ("adopted_continuous_bots", "inference_active_windows", "inference_windows", "inference_actions"):
            require(sum(t[key] for t in team_stats.values()) == telemetry[key], "team telemetry mismatch")
        trace.update(by_team=team_stats)
    return measures, trace


def ledger(path):
    if path.exists():
        with path.open() as f:
            for line in f:
                if line.endswith("\n"):
                    yield line.rstrip("\n").split("\t")


def account(raw, keys):
    """Retain every logged request including retries and excluded games, even for reused slot names."""
    statuses, usage, events = defaultdict(Counter), defaultdict(Counter), defaultdict(list)
    for _, key, status in ledger(raw / "http.tsv"):
        if not re.fullmatch(
            "[1-5][0-9]{2}|ReadTimeout|ConnectTimeout|ConnectError|ReadError|RemoteProtocolError", status
        ):
            status = "other"
        statuses[key][status] += 1
    for _, key, tin, tout, usd in ledger(raw / "usage.tsv"):
        usage[key][int(tin), int(tout), number(float(usd))] += 1
    for lane in raw.glob("lane*.tsv"):
        for timestamp, key, action, *_ in ledger(lane):
            if action in {"start", "end", "failed"}:
                events[key].append((float(timestamp), action))
    combined, planned = Counter(), Counter()
    for key, codes in statuses.items():
        combined.update(codes)
        if key in keys:
            planned.update(codes)
    all_cost = math.fsum(usd * n for group in usage.values() for (_, _, usd), n in group.items())
    plan_cost = math.fsum(usd * n for key, group in usage.items() if key in keys for (_, _, usd), n in group.items())
    meta = dict(
        http_all=dict(combined),
        http_plan=dict(planned),
        billed_replies_all=sum(c.total() for c in usage.values()),
        billed_replies_plan=sum(c.total() for key, c in usage.items() if key in keys),
        logged_usd_all=round(all_cost, 9),
        logged_usd_plan=round(plan_cost, 9),
        lane_events_all=dict(Counter(act for log in events.values() for _, act in log)),
        lane_events_plan=dict(Counter(act for key, log in events.items() if key in keys for _, act in log)),
        pending_files=len(list(raw.glob("*.pending"))),
        starts_outside_plan=sum(act == "start" for key, log in events.items() if key not in keys for _, act in log),
    )
    return statuses, usage, events, meta


def slot_data(raw, key, row, previous, slot, statuses, usage, events, main):
    from chronoharness.harness.llm_client import estimate_cost
    from scripts.coverage import CONSOLES, MODELS, opponent, task_for

    model, task, harness, attempt = slot
    paired = task in (MAIN_PAIRED if main else CONSOLES)
    solo = task in CONSOLES or task == "freight_switch"
    arm = "lessons" if paired else "none"
    cap = 5 if main else (6 if paired else None)
    blue = opponent(model, task, harness)
    require(
        row["model_label"] == model
        and row["model"] == MODELS[model]
        and row["task_id"] == task
        and row["harness"] == harness
        and row.get("blue_harness") == blue
        and row["cell"] == [task, harness, arm, attempt]
        and row["attempt"] == attempt
        and row["repeat_idx"] == attempt - 1
        and row["memory_arm"] == arm
        and row["bots_per_team"] == (1 if solo else 3)
        and row["effort"] == "low"
        and row["max_tokens"] is None
        and row["study"]["isolated"]
        and (not main or row["study"]["max_requests"] == cap),
        "slot mismatch",
    )
    words = check_note(raw, key, row, previous)
    result, details = outcome(task, row["metrics"], CONSOLES)
    if main and task == "harvest_market":
        # Export sale times without player identifiers or free-form log text.
        sales = []
        for event in row["events"]:
            if " sold " not in event:
                continue
            m = re.fullmatch(r"([0-9.]+)s (\S+) sold (\d+) (wheat|beetroot) for (\d+)", event)
            require(m is not None, "unrecognized sale")
            when, who, count, item, coins = m.groups()
            sales.append(
                dict(
                    t=float(when),
                    team="blue" if who.startswith("Orchard_") else "red",
                    count=int(count),
                    item=item,
                    coins=int(coins),
                )
            )
        totals = {team: sum(s["coins"] for s in sales if s["team"] == team) for team in ("blue", "red")}
        details["sales_complete"] = totals == row["metrics"]["coins"]
        details["sales"] = sales
    require(result["score"] == row["score"] and result["passed"] is row["passed"], "outcome disagrees with metrics")
    measures, trace = diagnostics(row, cap)
    lesson = sum(number(u["cost_usd"]) for u in row["lesson_usage"])
    calls = [t for history in trace["turns"].values() for t in history if "out_tokens" in t]
    paid = Counter(
        (c["in_tokens"], c["out_tokens"], estimate_cost(row["model"], c["in_tokens"], c["out_tokens"]))
        for c in [*calls, *row["lesson_usage"]]
    )
    usd = math.fsum(amt * n for (_, _, amt), n in paid.items())
    require(
        abs(row["cost_usd"] + lesson - usd) < 0.000006 and abs(row["total_cost_usd"] - usd) < 0.000006, "cost mismatch"
    )
    flags = [
        k
        for k in (
            "bridge_errors",
            "worker_errors",
            "unfinished",
            "observation_errors",
            "interface_errors",
            "channel_errors",
            "trunc",
            "api_errors",
            "missing",
            "js_timeouts",
            "early_end",
            "background",
        )
        if measures[k]
    ]
    starts = [t for t, a in events[key] if a == "start"]
    ends = [t for t, a in events[key] if a == "end"]
    if attempt == 2:
        prior_ends = [t for t, a in events[key[:-1] + "1"] if a == "end"]
        if not starts or not prior_ends or max(prior_ends) > min(starts):
            flags.append("order")
    if not starts or not ends or max(starts) > max(ends):
        flags.append("log")
    if not paid <= usage[key] or statuses[key]["200"] < usage[key].total():
        flags.append("meter")
    if statuses[key]["429"]:
        flags.append("rate")
    if result["blue"] not in (None, 144):
        flags.append("opponent")
    if task == "prism_relay" and result["on_time"] is None:
        flags.append("missed_sample")
    if row["tps"] < 18:
        flags.append("lag")
    if measures["poll_gap"] > 3:
        flags.append("poll_gap")
    early = details.get("objective") or (task, result["value"]) in (("redstone_vault", 4), ("prism_relay", 30))
    if details.get("simultaneous"):
        flags.append("simultaneous")
    limit = task_for(task).time_limit_s
    if not 0 < row["duration_s"] <= limit or (not early and row["duration_s"] != limit):
        flags.append("duration")
    if "L5_guided" in (harness, blue) and measures["adopted"] == 0:
        flags.append("no_adoption")
    return dict(
        model=model,
        model_id=MODELS[model],
        task=task,
        harness=HARNESS[harness],
        blue_harness=HARNESS.get(blue),
        attempt=attempt,
        prior=int(words > 0),
        recipients=len(row["prior_hash"]),
        note_words=words,
        long_notes=sum(len(n.split()) > 150 for n in row["lessons"].values()),
        lesson_in_tokens=sum(number(u["in_tokens"]) for u in row["lesson_usage"]),
        lesson_out_tokens=sum(number(u["out_tokens"]) for u in row["lesson_usage"]),
        **result,
        fair_calls=bool(row.get("fair_calls",False)),
        lane=number(row["lane"]),
        tps=number(row["tps"]),
        duration_s=number(row["duration_s"]),
        **measures,
        usd=round(usd, 9),
        lesson_usd=round(lesson, 9),
        starts=len(starts),
        http_all=statuses[key].total(),
        http_429_all=statuses[key]["429"],
        flags=" ".join(flags),
        diagnostics=dict(**details, **trace, http_status_all=dict(statuses[key])),
    )


def audit(raw, extended=False, main=False):
    # No provider, Java, network or local .env is needed.
    os.environ.setdefault("CHRONO_SKIP_DOTENV", "1")
    from scripts.coverage import CONSOLES, blocks, challenge_blocks, main_blocks, name

    require(raw.is_dir(), "missing raw directory")
    require(not (extended and main), "choose either the original extension or the main study")
    plan = {}
    paired = MAIN_PAIRED if main else CONSOLES
    plan_blocks = list(main_blocks() if main else blocks())
    if extended:
        plan_blocks.extend(challenge_blocks())
    for model, task, h in plan_blocks:
        for a in (1, 2) if task in paired else (1,):
            key = name(model, task, h, a)
            require(key not in plan, "duplicate scheduled game")
            plan[key] = model, task, h, a
    files = {p.stem: p for p in raw.glob("*.json")}
    if main:
        ignored = {name(m, t, h, a) for m, t, h in blocks() if t in CONSOLES for a in (1, 2)}
        files = {k: p for k, p in files.items() if k not in ignored}
        require(len(plan) == 102, "wrong main study size")
    require(files.keys() <= plan.keys(), "unscheduled games in raw directory (check --extended)")
    statuses, usage, events, meta = account(raw, plan)
    rows = []
    for key, slot in plan.items():
        if key not in files:
            continue
        try:
            previous = json.loads(files[key[:-1] + "1"].read_text()) if slot[-1] == 2 else None
            row = slot_data(raw, key, json.loads(files[key].read_text()), previous, slot, statuses, usage, events, main)
        except AuditIssue as e:
            raise ValueError(f"Invalid coverage record {key} ({e})") from None
        except Exception as e:
            raise ValueError(f"Invalid coverage record {key} ({type(e).__name__})") from None
        rows.append(row)
    retained = round(math.fsum(r["usd"] for r in rows), 9)
    meta.update(
        scheduled=len(plan),
        retained=len(rows),
        missing=sorted(plan.keys() - files.keys()),
        retained_usd=retained,
        unassigned_usd=round(meta["logged_usd_all"] - retained, 9),
        notes_checked=sum(r["recipients"] for r in rows),
        study="main" if main else "extended" if extended else "original",
        unassigned_usd_plan=round(meta["logged_usd_plan"] - retained, 9),
        flags=dict(Counter(f for r in rows for f in r["flags"].split())),
    )
    return rows, meta


def csv_text(rows):
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(
            out, fieldnames=[k for k in rows[0] if k != "diagnostics"], extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)
    return out.getvalue()


def export(out, rows, meta):
    out.mkdir(parents=True, exist_ok=True)
    (out / "coverage.csv").write_text(csv_text(rows))
    data = "".join(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n" for row in rows)
    (out / "coverage.jsonl.gz").write_bytes(gzip.compress(data.encode(), mtime=0))
    (out / "coverage_audit.json").write_text(json.dumps(meta, indent=2, sort_keys=True, allow_nan=False) + "\n")


def read(out):
    with gzip.open(out / "coverage.jsonl.gz", "rt") as f:
        rows = [json.loads(line) for line in f]
    meta = json.loads((out / "coverage_audit.json").read_text())
    require(csv_text(rows) == (out / "coverage.csv").read_text(), "CSV and diagnostics disagree")
    require(len(rows) == meta["retained"] and len(rows) + len(meta["missing"]) == meta["scheduled"], "wrong game count")
    require(len({(r["model"], r["task"], r["harness"], r["attempt"]) for r in rows}) == len(rows), "duplicate game")
    require(sum(r["recipients"] for r in rows) == meta["notes_checked"], "wrong note count")
    require(round(math.fsum(r["usd"] for r in rows), 9) == meta["retained_usd"], "cost does not reconcile")
    if meta["study"] == "main":
        for r in rows:
            d = r["diagnostics"]
            if r["task"] == "prism_relay":
                metrics = dict(total=30, exact=r["value"], by_color=d["by_color"], rows=d["rows"], on_time=r["on_time"])
            elif r["task"] == "harvest_market":
                metrics = {"coins": {"blue": r["blue"], "red": r["value"]}}
            else:
                require(r["task"] in PVP, "unexpected main task")
                metrics = dict(**d, winner=r["winner"], score_red=r["score_red"], score_blue=r["score_blue"])
            expected, _ = outcome(r["task"], metrics, {})
            require(all(r[k] == v for k, v in expected.items()), "public score mismatch")
            turns = [t for h in d["turns"].values() for t in h]
            require(
                sum("out_tokens" in t for t in turns) == r["replies"]
                and sum(t["truncated"] for t in turns) == r["trunc"]
                and sum(t["kind"] == "deadline" for t in turns) == r["deadlines"],
                "public trace mismatch",
            )
    return rows, meta


def pvp_totals(rows):
    """Count both teams in each harness's record. The game remains the sampling unit."""
    totals = defaultdict(Counter)
    for r in rows:
        if r["task"] not in PVP:
            continue
        for team, harness in (("red", r["harness"]), ("blue", r["blue_harness"])):
            result = "draw" if r["winner"] == "draw" else "win" if r["winner"] == team else "loss"
            totals[(r["task"], harness)][result] += 1
    return totals


def report(rows, meta):
    print(json.dumps({k: v for k, v in meta.items() if k != "missing"}, sort_keys=True))
    groups = defaultdict(list)
    for r in rows:
        for col in ("model",) if r["task"] in PVP else ("model", "harness"):
            groups[(r["task"], col, r[col], r["attempt"])].append(r)
    print(
        "Task, group, attempt, passes/games (red wins in PvP), replies, median latency (s), deadline errors, other API errors, truncations, USD"
    )
    for (task, _, name, attempt), group in sorted(groups.items()):
        times = [
            t["latency_s"]
            for r in group
            for hist in r["diagnostics"]["turns"].values()
            for t in hist
            if "latency_s" in t
        ]
        print(
            task,
            name,
            attempt,
            f"{sum(r['passed'] for r in group)}/{len(group)}",
            len(times),
            round(median(times), 2) if times else "-",
            *(sum(r[k] for r in group) for k in ("deadlines", "api_errors", "trunc")),
            round(sum(r["usd"] for r in group), 4),
        )
    for (task, harness), counts in sorted(pvp_totals(rows).items()):
        print(task, harness, "W/D/L", counts["win"], counts["draw"], counts["loss"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--raw", type=Path, help="private logs to audit and export, omit to verify included diagnostics"
    )
    parser.add_argument("--out", type=Path, default=Path("results"))
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--extended", action="store_true", help="include both challenge tasks in the raw export")
    study.add_argument("--main", action="store_true", help="audit four-task study, retaining pilot costs separately")
    parser.add_argument("--complete", action="store_true", help="require the entire scheduled grid")
    args = parser.parse_args()
    if args.raw:
        games, metadata = audit(args.raw, args.extended, args.main)
        if args.complete:
            require(not metadata["missing"], "incomplete sweep")
        export(args.out, games, metadata)
    games, metadata = read(args.out)
    if args.main:
        require(metadata["study"] == "main", "expected four-task study")
    report(games, metadata)
    if args.complete:
        require(not metadata["missing"], "incomplete sweep")
