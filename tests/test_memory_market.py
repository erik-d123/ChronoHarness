"""Offline controls for the overnight pilot and the delivery referee."""

import json
from types import SimpleNamespace

import pytest

from chronoharness.harness.llm_client import IncompleteGeneration, UnifiedLLMClient
from embodied.market import HarvestMarketTask
from embodied.new_tasks import DemolitionOrderTask
from scripts.audit_matrix import compare
from scripts.run_memory import ARMS, HARNESSES, recollect, schedule, validate


def test_blocks_are_consecutive_and_reproducible():
    plan = schedule(["harvest_market"], HARNESSES, 597, False)
    assert len(plan) == len(HARNESSES) * len(ARMS) * 3
    assert plan == schedule(["harvest_market"], HARNESSES, 597, False)
    for i in range(0, len(plan), 3):
        block = plan[i : i + 3]
        assert len({x[:3] for x in block}) == 1
        assert [x[3] for x in block] == [1, 2, 3]
    assert len(schedule(["harvest_market"], HARNESSES, 597, True)) == 3


def test_prior_includes_only_previous_own_experience_and_final_score():
    row = {
        "transcripts": {"a": [{"observation": "own", "response": "x" * 7000}], "b": [{"observation": "other secret"}]},
        "lessons": {"a": "older attempt"},
        "summary": "zero",
        "harness": "L3_skills",
    }
    assert recollect(row, "none", None) == ({}, [])
    prior, usage = recollect(row, "transcript", None)
    assert not usage and "other secret" not in prior["a"] and "older attempt" not in prior["a"]
    assert "x" * 7000 in prior["a"] and json.loads(prior["a"])["team_result"] == "zero"

    class Writer:
        def chat(self, system, messages, timeout_s):
            value = json.loads(messages[0]["content"])["turns"][0]["observation"]
            return SimpleNamespace(text=value + "!", cost_usd=0.01, input_tokens=9, output_tokens=3, latency_s=1)

    notes, cost = recollect(row, "lessons", Writer)
    assert notes == {"a": "own!", "b": "other secret!"}
    assert sum(r["cost_usd"] for r in cost) == 0.02


def test_halt_on_setup_failure_even_with_high_score():
    row = {
        "score": 1,
        "worker_errors": [],
        "unfinished_workers": 0,
        "bot_logs": {"a": [{"code": "x"}], "b": [], "c": [{"code": "y"}]},
    }
    with pytest.raises(RuntimeError):
        validate(row)


def test_market_prices_win_and_inactivity():
    task = HarvestMarketTask()
    roster, rivals = task.build_roster(["A", "B", "C"])
    assert len(roster) == 6 and len(rivals) == 3
    assert task.prices(59.99) == {"wheat": 3, "beetroot": 1}
    assert task.prices(60) == {"wheat": 1, "beetroot": 3}
    for red, blue, passed in [(0, 0, False), (11, 0, False), (12, 12, False), (13, 12, True)]:
        result = task.final_outcome(120, roster, {"coins": {"red": red, "blue": blue}})
        assert result.passed == passed
        assert 0 <= result.score <= 1
        if not red:
            assert result.score == 0


def test_market_uses_actual_clear_not_reported_inventory():
    task = HarvestMarketTask()
    roster, _ = task.build_roster(["A", "B", "C"])
    state = {}
    player = {"pos": {"x": 19, "y": 0, "z": 5}, "inventory": {"wheat": 99}}
    replies = iter(["Removed 2 item(s) from player A", "No items were found on player A"])
    server = SimpleNamespace(cmd=lambda cmd: next(replies) if cmd.startswith("clear ") else "")
    for z in (5, -5, -5):
        player["pos"]["z"] = z
        task.on_poll(server, None, 1, {"bot_1": player}, roster, state)
    assert state["coins"] == {"red": 6, "blue": 0}


def test_no_credit_for_unobserved_wall_removal():
    result = DemolitionOrderTask().final_outcome(100, [], {"wall_destroyed": 130, "evac_t": 1})
    assert not result.passed and result.score == 0


@pytest.mark.parametrize("content", ["", "partial script"])
def test_provider_length_is_never_executed_as_an_action(content):
    client = UnifiedLLMClient("deepseek/deepseek-v4.1-flash-1017")
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="length")
    mock = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(choices=[choice])))
    )
    with pytest.raises(IncompleteGeneration, match="length"):
        client._openai_compatible_with_retries(mock, {}, 2)


def test_matrix_includes_both_repeats_without_score_selection():
    from embodied.matrix_runner import MATRIX_HARNESSES

    rows = [
        dict(
            task_id="test",
            harness=h,
            model="gemini-4-neon",
            score=0,
            passed=False,
            cost_usd=0,
            llm_calls=3,
            llm_errors=0,
            bridge_errors=0,
            llm_error_samples=[],
            telemetry={"adopted_continuous_rate": 0},
        )
        for h in MATRIX_HARNESSES
    ]
    rows.append(dict(rows[0], score=1))
    result = compare(rows)
    assert result["overall"]["L0_bare"]["score"] == 0.5


def test_missing_final_state_halts_memory_sequence():
    row = {
        "channel_errors": {"final_state": 1},
        "worker_errors": [],
        "unfinished_workers": 0,
        "bot_logs": {bot: [{"code": "x"}] for bot in "abc"},
    }
    with pytest.raises(RuntimeError, match="Missing bridge data"):
        validate(row)


def test_recording_requires_a_game_window(monkeypatch, tmp_path):
    from embodied import spectator

    monkeypatch.setattr(spectator, "_minecraft_window_id", lambda: None)
    with pytest.raises(RuntimeError, match="Minecraft client window"):
        spectator.Recording(tmp_path, "no_game")


def test_credentials_are_not_in_child_environment(monkeypatch):
    from chronoharness.harness.llm_client import env_without_api_keys

    for key in ["SAIL_FRIEND_API_KEY", "PRIME_FRIEND_API_KEY", "PRIME_API_KEY", "SAIL_API_KEY"]:
        monkeypatch.setenv(key, "test-value")
        assert key not in env_without_api_keys()


def test_ember_respawn_disables_interaction_until_rekit():
    from embodied.hard_tasks import get_hard_tasks

    task = get_hard_tasks()["hardcore_cannon_siege"]
    roster, _ = task.build_roster(["Test"])
    commands = []
    rcon = SimpleNamespace(cmd=lambda cmd: commands.append(cmd) or "No entity was found")
    arena = SimpleNamespace(count_intact=lambda blocks: (len(blocks), len(blocks), []))
    state = {"prev_deaths": {"bot_1": 0}, "water_placed": True, "slab_placed": True}
    obs = {"bot_1": {"deaths": 1}}
    task.on_poll(rcon, arena, 3, obs, roster, state)
    assert "gamemode spectator Test" in commands
    task.on_poll(rcon, arena, 6.9, obs, roster, state)
    assert "gamemode survival Test" not in commands
    task.on_poll(rcon, arena, 7, obs, roster, state)
    assert "gamemode survival Test" in commands
    assert not state["pending_respawn"]


def test_local_rcon_exclusive_per_port(tmp_path, monkeypatch):
    import os
    import tempfile
    from chronoharness.mc.rcon_client import MinecraftRcon, RconConfig, RconError

    if os.name != "posix":
        pytest.skip("local advisory lock on Mac and Linux")
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(MinecraftRcon, "_connect", lambda self: None)
    first = MinecraftRcon(RconConfig(host="localhost", port=25575))
    second = MinecraftRcon(RconConfig(host="127.0.0.1", port=25575))
    with first, MinecraftRcon(RconConfig(host="localhost", port=25675)):
        with pytest.raises(RconError, match="already in use"):
            second.connect()
    with second:
        assert second._lease is not None
    assert second._lease is None


def test_published_memory_sequences_and_usage():
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "results" / "pilot_diagnostics.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    study = [r for r in rows if r["cohort"] == "memory"]
    assert len(study) == 9
    for arm, inputs, wins in [("none", 204466, 1), ("transcript", 1936947, 0), ("lessons", 263001, 1)]:
        cells = [r for r in study if r["memory_arm"] == arm]
        assert [r["attempt"] for r in cells] == [1, 2, 3]
        assert sum(r["passed"] for r in cells) == wins
        assert sum(r["in_tokens"] for r in cells[1:]) == inputs
        assert [r["memory_recipients"] for r in cells] == ([0, 0, 0] if arm == "none" else [0, 3, 3])
    assert all(sum(r["finish"].values()) == r["llm_calls"] for r in rows)
    assert all(not {"bot_logs", "transcripts", "lessons", "llm_error_samples"}.intersection(r) for r in rows)


def test_early_provider_error_halts_but_match_deadline_is_expected():
    row = {
        "worker_errors": [],
        "unfinished_workers": 0,
        "bot_logs": {bot: [{"code": "x"}] for bot in "abc"},
    }
    row["bot_logs"]["a"].append({"llm_error": "deadline: APITimeoutError"})
    validate(row)
    row["bot_logs"]["b"].append({"llm_error": "IncompleteGeneration (status=None, reason=length)"})
    with pytest.raises(RuntimeError, match="before the deadline"):
        validate(row)


@pytest.mark.parametrize(
    "flags,total,minutes",
    [
        (["--featured", "--pilot"], 12, "29.5"),
        (["--featured", "--arms", "none", "lessons", "--reverse-blocks"], 72, "177.0"),
        (["--featured"], 108, "265.5"),
        ([], 9, "15.0"),
    ],
)
def test_dry_run_only_counts_matches(flags, total, minutes, tmp_path, monkeypatch, capsys):
    from scripts import run_memory

    def unexpected(*args, **kwargs):
        pytest.fail("dry run should not open a server or use inference")

    monkeypatch.setattr(run_memory, "MinecraftRcon", unexpected)
    monkeypatch.setattr(run_memory, "UnifiedLLMClient", unexpected)
    out = tmp_path / "missing" / "run.jsonl"
    run_memory.main([*flags, "--dry-run", "--out", str(out)])
    assert f"{total} matches, {minutes} min" in capsys.readouterr().out
    assert not out.parent.exists()


def test_backdrop_keeps_farm_clear_and_within_reset():
    from embodied.scenery import ridge

    commands = []
    for side in (-1, 1):
        ridge(SimpleNamespace(cmd=commands.append), 24, 50, 21, side=side, clearance=22)
    for cmd in commands:
        x, y, z, u, v, w = map(int, cmd.split()[1:7])
        assert 22 <= min(abs(z), abs(w)) <= max(abs(z), abs(w)) <= 28
        assert z * w > 0 and 0 <= y <= v <= 30 and 21 <= x <= u <= 53


def test_lesson_study_counterbalances_blocks_without_reversing_attempts():
    tasks = ["redstone_vault", "harvest_market", "demolition_order"]
    args = (tasks, HARNESSES, 597, False, ("none", "lessons"))
    plan = schedule(*args)
    reverse = schedule(*args, reverse=True)
    assert len(plan) == len(set(plan)) == 54
    assert {r[2] for r in plan} == {"none", "lessons"}
    assert reverse == [r for i in range(51, -1, -3) for r in plan[i:i + 3]]
    with pytest.raises(ValueError):
        schedule(tasks, HARNESSES, 597, False, ("none", "none"))
