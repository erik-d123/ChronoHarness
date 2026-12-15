"""Harness isolation, team identity and native PvP outcome integration."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from embodied import matrix_runner
from embodied.hard_tasks import BedWarsGauntletTask
from embodied.pvp_arenas import MiniBedWarsArena, PrepAndSurviveArena, TntCannonDuelArena
from scripts.check_pvp_matrix import IdleModel


class FakeBridge:
    def __init__(self):
        self.bots = {}
        self.executions = {}
        self.scripted = set()
        self.all_called = threading.Event()

    def req(self, path, payload=None, timeout=None):
        endpoint, _, who = path.lstrip("/").partition("/")
        if endpoint == "spawn":
            self.bots = {s["id"]: s for s in payload["bots"]}
        if endpoint == "scripted_defender":
            self.scripted.add(who)
        if endpoint in {"policy", "exec_js"}:
            self.executions[who] = (endpoint, payload)
            if len(self.executions) + len(self.scripted) == len(self.bots):
                self.all_called.set()
        if endpoint == "state":
            return {"team": self.bots[who]["team"], "alive": True, "recent_chat": ["hi"]}
        if endpoint == "team":
            return {"team": who.split("/")[0]}
        if endpoint == "policy_stats":
            persistent = self.executions[who][0] == "policy"
            return {"adopted_continuous": persistent, "used_set_tick": persistent}
        if endpoint == "inference" and payload is None:
            # An unequal number of requests per team. One window on Red
            # and two on Blue, with only Blue reporting actions.
            if self.bots[who]["team"] == "blue":
                return {"windows": [{"events": [[1, "block_place"]]}] * 2}
            return {"windows": [{"events": []}]}
        return {"ok": True}


def run_fixture(monkeypatch, task, harness, blue=None):
    bridge = FakeBridge()
    monkeypatch.setattr(matrix_runner, "UnifiedLLMClient", IdleModel)
    monkeypatch.setattr(
        matrix_runner, "time", SimpleNamespace(monotonic=matrix_runner.time.monotonic, sleep=lambda _: None)
    )
    monkeypatch.setattr(task, "setup_world", lambda *a: None)
    monkeypatch.setattr(task, "setup_teams_and_gear", lambda *a: None)

    def poll(rcon, arena, elapsed, bot_states, roster, state):
        assert bridge.all_called.wait(3)
        if isinstance(task, TntCannonDuelArena):
            # Feed a terminal state to the native scorer. Scans after an
            # instant win could reverse its decision during teardown.
            assert "winner" not in state
            state.update(winner="blue", red_hits=2, blue_hits=12)
        else:
            state.update(red_bed=True, blue_bed=True, max_red_x=6.0)
        return {"done": True}

    monkeypatch.setattr(task, "on_poll", poll)
    record = matrix_runner.run_matrix_match(
        task,
        "IdleModel",
        harness,
        Mock(),
        Mock(),
        bridge,
        max_requests=1,
        blue_harness=blue,
        record_transcript=True,
    )
    assert not record["worker_errors"] and not record["channel_errors"]
    return record, bridge


@pytest.mark.parametrize("red,blue", [("L0_bare", "L5_guided"), ("L3_skills", "L0_bare"), ("L5_guided", None)])
def test_match_isolates_opponents_and_harnesses(monkeypatch, red, blue):
    row, bridge = run_fixture(monkeypatch, TntCannonDuelArena(), red, blue)
    assert row["blue_harness"] == (blue or red) and row["harness"] == red
    assert row["metrics"]["winner"] == "blue" and row["score"] == 0 and not row["passed"]
    assert row["metrics"]["score_red"] == 0.167 and row["metrics"]["score_blue"] == 1
    assert row["js_ok"] == 6 and len({b["username"] for b in bridge.bots.values()}) == 6
    assert row["telemetry"]["inference_active_rate"] == 0.667
    for team, harness in (("red", red), ("blue", blue or red)):
        side = row["telemetry"]["by_team"][team]
        assert side["inference_active_rate"] == int(team == "blue")
        assert side["adopted_continuous_bots"] == (3 if harness == "L5_guided" else 0)
        for i in range(1, 4):
            bot_id = f"{team}_{i}"
            spec = bridge.bots[bot_id]
            teammates = [s["username"] for s in bridge.bots.values() if s["team"] == team and s != spec]
            opponents = [s["username"] for s in bridge.bots.values() if s["team"] != team]
            assert len(teammates) == 2 and len(opponents) == 3
            obs = row["transcripts"][bot_id][0]["observation"]
            assert f"Teammates: {', '.join(teammates)}. Enemies: {', '.join(opponents)}." in obs
            payload = json.loads(obs.split("```json\n")[1].split("\n```")[0])
            assert spec["disable_chat"] == (harness == "L0_bare")
            assert ("recent_chat" in payload["self"]) != spec["disable_chat"]
            endpoint, params = bridge.executions[bot_id]
            if harness == "L0_bare":
                assert "team_board" not in payload and not params["enable_board"]
                assert endpoint == "exec_js" and params["mode"] == "raw"
            else:
                assert payload["team_board"]["team"] == team and params["enable_board"]
                if harness == "L3_skills":
                    assert endpoint == "exec_js" and params["mode"] == "skills"
                else:
                    assert endpoint == "policy" and params["enable_skills"]


@pytest.mark.parametrize("winner,points", [("red", 1), ("blue", 0), ("draw", 0.5)])
def test_bedwars_preserves_native_score(winner, points):
    task = MiniBedWarsArena()
    roster = task.build_roster(["r1", "r2", "r3"], ["b1", "b2", "b3"])
    # A time-limit tiebreak winner can have a native progress score of 0.75.
    state = dict(red_bed=winner != "blue", blue_bed=winner != "red", red_alive=3, blue_alive=3, winner=None)
    native = task.final_outcome(120, roster, state)
    record = matrix_runner._pvp_outcome(native)
    assert record.score == points and record.passed == (winner == "red")
    assert record.metrics["winner"] == winner
    assert record.metrics["score_red"] == (0.75 if winner == "red" else 0)
    assert record.metrics["score_blue"] == (0.75 if winner == "blue" else 0)


def test_scripted_defenders_stay_outside_the_model_and_team_board(monkeypatch):
    row, bridge = run_fixture(monkeypatch, BedWarsGauntletTask(), "L3_skills")
    assert len(bridge.scripted) == 4 and row["llm_calls"] == 3
    assert "blue_harness" not in row and "by_team" not in row["telemetry"]
    assert row["score"] == 0 and not row["passed"]
    for bid in bridge.scripted:
        assert bridge.bots[bid]["disable_chat"] and bid not in row["bot_logs"]


def test_pvp_configuration_is_checked_before_world_reset():
    run = matrix_runner.run_matrix_match
    args = ("m", "L0_bare", None, None, None)
    with pytest.raises(ValueError, match="3v3"):
        run(MiniBedWarsArena(), *args, bots_per_team=2)
    with pytest.raises(ValueError, match="3v3"):
        run(PrepAndSurviveArena(), *args)
    with pytest.raises(ValueError, match="blue_harness"):
        run(BedWarsGauntletTask(), *args, blue_harness="L0_bare")
    with pytest.raises(ValueError, match="Unknown matrix harness"):
        run(TntCannonDuelArena(), *args, blue_harness="bogus")


@pytest.mark.parametrize("arena_cls", [MiniBedWarsArena, TntCannonDuelArena])
@pytest.mark.parametrize("symmetric,expected", [(True, "draw"), (False, "red")])
def test_same_poll_ties(arena_cls, symmetric, expected):
    task = arena_cls()
    task.symmetric_ties = symmetric
    roster = task.build_roster(["R1", "R2", "R3"], ["B1", "B2", "B3"])
    state = {"eliminated": {s.bot_id for s in roster}}
    arena = Mock()
    arena.count_intact.return_value = (36, 48, list(range(12)))
    task.bed_intact = lambda *args: False
    poll = task.on_poll(Mock(), arena, 20, {}, roster, state)
    assert poll["done"]
    assert task.final_outcome(20, roster, state).winner == expected


@pytest.mark.parametrize("arena_cls", [MiniBedWarsArena, TntCannonDuelArena])
def test_waiting_players_are_spectators(arena_cls):
    task = arena_cls()
    task.spectate_until_respawn = True
    roster = task.build_roster(["R1", "R2", "R3"], ["B1", "B2", "B3"])
    player = roster[0]
    rcon, arena = Mock(), Mock()
    arena.count_intact.return_value = (48, 48, [])
    task.bed_intact = lambda *args: True
    state = {}
    for t, d in [(0, 0), (1, 1), (4, 1), (5, 1)]:
        task.on_poll(rcon, arena, t, {player.bot_id: {"deaths": d}}, roster, state)
        if t in (1, 4):
            rcon.cmd.assert_any_call(f"gamemode spectator {player.username}")
            assert player.bot_id in state["pending_respawn"]
    assert not state["pending_respawn"]
    rcon.cmd.assert_any_call(f"gamemode survival {player.username}")
