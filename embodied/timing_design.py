"""Trial plans and timing of the callback, opening-replay and crossover studies."""

from __future__ import annotations

import hashlib
import itertools
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gpt-6.1-terra"
SOURCES = {"H2": "exp4_bedwars_2x2", "H3": "exp2_pvp_mirror"}
CALLBACK_CALLS_PER_BOT = 5
# bot_server.mjs archives at most this much of each policy, so longer programs cannot be replayed
ARCHIVED_CODE_CHARS = 4000
HEAD_START_S = 12
LIVE_S = 7
PAUSE_S = 12


def pause_start_s(turn: int, head_start: bool = False) -> int:
    """Seconds into the match at which pause `turn` (from 1) begins."""
    return (HEAD_START_S if head_start else 0) + LIVE_S + (LIVE_S + PAUSE_S) * (turn - 1)


def callback_schedule(seed: int = 5972026) -> list[tuple[str, int, str]]:
    rng = random.Random(seed)
    blocks = [("mini_bedwars", i) for i in range(8)] + [("tnt_cannon_duel", i) for i in range(4)]
    rng.shuffle(blocks)
    trials = []
    for task, pair in blocks:
        sides = ["red", "blue"]
        rng.shuffle(sides)
        trials.extend((task, pair, side) for side in sides)
    return trials


def opening_teams():
    groups = {}
    for harness, filename in SOURCES.items():
        teams = {"red": [], "blue": []}
        path = ROOT / "results" / (filename + ".jsonl")
        for number, line in enumerate(path.read_text().splitlines(), 1):
            rec = json.loads(line)
            if rec["task_id"] != "mini_bedwars" or {rec["red_model"], rec["blue_model"]} != {MODEL}:
                continue
            for side in teams:
                if rec[side + "_harness"] != harness:
                    continue
                programs = {}
                for i in range(1, 4):
                    bid = f"{side}_{i}"
                    versions = rec["policy_histories"].get(bid, [])
                    if versions and versions[0]["version"] == 1 and len(versions[0]["code"]) < ARCHIVED_CODE_CHARS:
                        programs[bid] = versions[0]["code"]
                if len(programs) == 3:
                    teams[side].append((f"{filename}:{number}", programs))
        groups[harness] = list(itertools.product(teams["red"], teams["blue"]))
    return groups


def replay_plan():
    trials = []
    rng = random.Random(59712)
    for harness, matchups in opening_teams().items():
        for red, blue in matchups:
            for rep in range(2):
                for lead in ("red", "blue", "simultaneous"):
                    trials.append((harness, red, blue, rep, lead))
    rng.shuffle(trials)
    return trials


def pause_plan():
    trials = [
        (harness, red, blue, rep, live_side)
        for harness, matchups in opening_teams().items()
        for red, blue in matchups
        for rep in range(2)
        for live_side in ("red", "blue")
    ]
    random.Random(59719).shuffle(trials)
    return trials


def crossover_matchups(path):
    """Rank complete opening rosters by source ID without using their results."""
    teams = {"red": [], "blue": []}
    records = [json.loads(line) for line in path.read_text().splitlines()]
    if {r["study_index"] for r in records} != set(range(24)) or len(records) != 24:
        raise ValueError("The crossover requires all 24 source fixtures")
    for r in records:
        if r["task_id"] != "mini_bedwars" or r["red_model"] != MODEL or r["blue_model"] != MODEL:
            continue
        for side, candidates in teams.items():
            programs = {}
            for i in range(1, 4):
                bot = f"{side}_{i}"
                versions = r["policy_histories"].get(bot) or []
                first = next(iter(r["bot_logs"].get(bot) or []), {})
                if (versions and versions[0]["version"] == 1 and 0 < len(versions[0]["code"]) < ARCHIVED_CODE_CHARS
                        and first.get("turn") == 1 and first.get("ok") and first.get("policy_version") == 1):
                    programs[bot] = versions[0]["code"]
            if len(programs) == 3:
                source = f"exp7:{r['study_index']}:{side}"
                rank = hashlib.sha256(f"chronoharness-cross-597-{source}".encode()).hexdigest()
                candidates.append((rank, source, programs))
    red = sorted(teams["red"])[:4]
    blue = sorted(teams["blue"])
    pairs = []
    for _, a, rp in red:
        # Prefer a new opponent from a different original match.
        idx = next((j for j, (_, b, _) in enumerate(blue) if a.split(":")[1] != b.split(":")[1]), None)
        if idx is None:
            break
        _, b, bp = blue.pop(idx)
        pairs.append(((a, rp), (b, bp)))
    if not pairs:
        raise ValueError("No complete unseen matchups")
    return pairs


def crossover_plan(path):
    trials = [
        ("H2", red, blue, 0, early, live)
        for red, blue in crossover_matchups(path)
        for early in ("red", "blue") for live in ("red", "blue")
    ]
    random.Random(59727).shuffle(trials)
    return trials
