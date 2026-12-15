"""Offline regression tests for embodied tasks, PvP arenas, B0-H3 harnesses, JS runner, and LLM client."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

from chronoharness.harness.llm_client import UnifiedLLMClient, estimate_cost, extract_js_code
from chronoharness.mc.rcon_client import RconConfig
from embodied.arena_harness import build_system_prompt, harness_flags
from embodied.combat_tasks import get_combat_tasks
from embodied.bridge import format_bot_username
from embodied.js_arena_runner import js_system_prompt
from embodied.pvp_arenas import get_showcase_arenas
from embodied.tasks import get_embodied_tasks


def test_embodied_task_registry_and_spawns() -> None:
    tasks = get_embodied_tasks()
    assert set(tasks.keys()) == {"skybase_lava", "bridge_dual_switch", "cannon_siege"}
    for task in tasks.values():
        spawns = task.bot_spawns(2)
        assert len(spawns) == 2
        assert all(len(s.items) > 0 for s in spawns)
        brief = task.task_instructions("BotA", ["BotA", "BotB"])
        assert "BotA" in brief


def test_combat_arena_registry() -> None:
    arenas = get_combat_tasks()
    assert set(arenas.keys()) == {"nightfall_siege", "fortress_tnt_raid", "scratch_cannon_siege"}
    for arena in arenas.values():
        spawns = arena.bot_spawns(3)
        assert len(spawns) == 3
        brief = arena.task_instructions("GPT61Terra_1", ["GPT61Terra_1", "GPT61Terra_2", "GPT61Terra_3"])
        assert "GPT61Terra_1" in brief


def test_showcase_pvp_and_coop_arenas() -> None:
    arenas = get_showcase_arenas()
    assert set(arenas.keys()) == {"mini_bedwars", "tnt_cannon_duel", "prep_and_survive"}

    bedwars = arenas["mini_bedwars"]
    assert bedwars.is_pvp is True
    roster = bedwars.build_roster(["R_Haiku55_1", "R_Haiku55_2"], ["B_Haiku55_1", "B_Haiku55_2"])
    assert len(roster) == 4
    assert sum(1 for s in roster if s.team == "red") == 2
    assert sum(1 for s in roster if s.team == "blue") == 2
    brief = bedwars.instructions_for(roster[0], ["R_Haiku55_2"], ["B_Haiku55_1", "B_Haiku55_2"])
    assert "Mini BedWars" in brief and "RED" in brief

    duel = arenas["tnt_cannon_duel"]
    assert duel.is_pvp is True
    duel_roster = duel.build_roster(["R_Opus55_1"], ["B_Opus55_1"])
    assert len(duel_roster) == 2
    assert "EAST (+X)" in duel.instructions_for(duel_roster[0], [], ["B_Opus55_1"])
    assert "WEST (-X)" in duel.instructions_for(duel_roster[1], [], ["R_Opus55_1"])

    prep = arenas["prep_and_survive"]
    assert prep.is_pvp is False
    prep_roster = prep.build_roster(["Sonnet55_1", "Sonnet55_2", "Sonnet55_3"])
    assert len(prep_roster) == 3
    assert all(s.armor_color is None for s in prep_roster)


def test_b0_through_h3_harness_flags_and_prompts() -> None:
    for level in ("OPEN_CHAT", "OPEN_PLAN", "OPEN_PLAN_GUIDED"):
        assert harness_flags(level) == harness_flags("TICK_LIVE")
    assert harness_flags("B0") == {"dual_clock": False, "enable_board": False, "hybrid_sync": False}
    assert harness_flags("H1") == {"dual_clock": False, "enable_board": True, "hybrid_sync": False}
    assert harness_flags("H2") == {"dual_clock": True, "enable_board": False, "hybrid_sync": False}
    assert harness_flags("H3") == {"dual_clock": True, "enable_board": True, "hybrid_sync": False}
    assert harness_flags("HYBRID") == {"dual_clock": True, "enable_board": True, "hybrid_sync": True}

    assert "runtime.setTick" not in build_system_prompt("B0")
    assert "board.snapshot()" in build_system_prompt("H1")
    assert "runtime.setTick" in build_system_prompt("H2")
    p3 = build_system_prompt("H3")
    assert "runtime.setTick" in p3 and "board.snapshot()" in p3
    phyb = build_system_prompt("HYBRID")
    assert "Hybrid Sync + Dual-Clock" in phyb and "runtime.setTick" in phyb and "board.snapshot()" in phyb


def test_bot_username_formatting_within_minecraft_limit() -> None:
    cases = [
        ("gpt-6.1-terra", 1, "", "GPT61Terra_1"),
        ("gpt-6.2-sol", 2, "", "GPT62Sol_2"),
        ("claude-haiku-5-5", 3, "", "Haiku55_3"),
        ("claude-sonnet-5-5", 1, "R_", "R_Sonnet55_1"),
        ("claude-opus-5-5", 2, "B_", "B_Opus55_2"),
        ("some-extremely-long-custom-model-name-v99", 4, "R_", None),
    ]
    for model, idx, prefix, expected in cases:
        name = format_bot_username(model, idx, team_prefix=prefix)
        assert len(name) <= 16
        assert name.endswith(f"_{idx}")
        if expected is not None:
            assert name == expected


def test_js_code_extraction_and_prompts() -> None:
    raw_reply = (
        "Checking blocks first:\n"
        "```js\nlog('first');\n```\n"
        "Final script:\n"
        "```javascript\nawait sleep(100);\nbot.chat('ready');\n```"
    )
    assert extract_js_code(raw_reply) == "await sleep(100);\nbot.chat('ready');"
    assert "NO pre-built skills" in js_system_prompt("raw")
    assert "skills.attackNearest" in js_system_prompt("skills")


def test_llm_provider_detection_effort_and_pricing() -> None:
    assert UnifiedLLMClient.detect_provider("gpt-6.1-terra") == "openai"
    assert UnifiedLLMClient.detect_provider("claude-haiku-5-5") == "anthropic"
    assert UnifiedLLMClient.detect_provider("claude-sonnet-5-5") == "anthropic"
    assert UnifiedLLMClient.detect_provider("claude-opus-5-5") == "anthropic"
    assert UnifiedLLMClient.detect_provider("gemini-2.5-flash") == "google"
    c = UnifiedLLMClient("claude-sonnet-5-5", effort="medium")
    assert c.effort == "medium"
    assert estimate_cost("gpt-6.1-terra", 1_000_000, 1_000_000) == 2.00
    assert estimate_cost("claude-haiku-5-5", 1_000_000, 0) == 1.00
    assert estimate_cost("claude-opus-5-5", 1_000_000, 0) == 15.00


def test_rcon_config_env_overrides() -> None:
    env = {"MC_RCON_HOST": "10.0.0.5", "MC_RCON_PORT": "25599", "MC_RCON_PASSWORD": "secret"}
    with patch.dict(os.environ, env, clear=False):
        cfg = RconConfig()
    assert cfg.host == "10.0.0.5"
    assert cfg.port == 25599
    assert cfg.password == "secret"


def test_terminal_scoring_uses_only_the_saved_poll() -> None:
    arenas = get_showcase_arenas()
    duel = arenas["tnt_cannon_duel"]
    roster = duel.build_roster(["Red"], ["Blue"])
    frozen = {"red_hits": 27, "blue_hits": 4, "winner": "red"}
    result = duel.final_outcome(51.3, roster, frozen)
    frozen.update(red_hits=48, blue_hits=31)
    assert result.metrics == {"red_hits": 27, "blue_hits": 4, "win_threshold": 12}
    assert result.winner == "red"

    prep = arenas["prep_and_survive"]
    snapshot = {"spawned": 6, "kills": 2, "alive_bots": 0}
    result = prep.final_outcome(49.8, prep.build_roster(["Solo"]), snapshot)
    assert result.metrics["spawned"] == 6 and result.duration_s == 49.8
    assert not result.passed


def test_callback_schedule_balances_both_sides_in_every_block() -> None:
    from collections import Counter
    from embodied.timing_design import callback_schedule as schedule

    plan = schedule()
    assert plan == schedule() and len(set(plan)) == 24
    assert Counter(task for task, _, _ in plan) == {"mini_bedwars": 16, "tnt_cannon_duel": 8}
    for a, b in zip(plan[::2], plan[1::2]):
        assert a[:2] == b[:2] and {a[2], b[2]} == {"red", "blue"}


def test_arena_prompts_match_the_hashes_recorded_with_published_matches() -> None:
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp7_callback_study.jsonl").exists():
        pytest.skip("Requires private historical archive (exp7_callback_study.jsonl)")

    results = Path(__file__).resolve().parents[1] / "results"
    checked = 0
    for name in ("exp7_callback_study", "exp10_sol_callbacks", "exp16_open_plan", "exp16_onboarding"):
        for line in (results / f"{name}.jsonl").read_text().splitlines():
            row = json.loads(line)
            for side, digest in row["prompt_sha256"].items():
                prompt = build_system_prompt(row[f"{side}_harness"])
                assert hashlib.sha256(prompt.encode()).hexdigest() == digest
                checked += 1
    assert checked == 116
