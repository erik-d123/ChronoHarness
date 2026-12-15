"""Regression checks for inference-window accounting and the blocked randomization test."""

from collections import Counter
from copy import deepcopy
from unittest.mock import Mock

import pytest

from chronoharness.mc.arena import ArenaManager
from chronoharness.mc.rcon_client import RconError
from embodied.analyze_callbacks import paired_summary, verify_endpoint, window_counts
from embodied.timing_design import pause_plan, replay_plan


def test_truncated_windows_count_only_in_match_events():
    windows = {f"{s}_{i}": [] for s in ("red", "blue") for i in range(1, 4)}
    row = {"clock_origin_ms": 1000, "endpoint_ms": 2200, "inference_windows": windows}
    windows["red_1"] = [
        {
            "turn": 1,
            "start_ms": 1100,
            "end_ms": None,
            "pause": False,
            "events": [[1099, "attack"], [1550, "tick_started"], [2200, "attack"], [2201, "attack"]],
        }
    ]
    windows["blue_1"] = [
        {
            "turn": 1,
            "start_ms": 1100,
            "end_ms": 2300,
            "pause": True,
            "events": [[1550, "tick_skipped"], [1600, "attack"]],
        }
    ]
    totals = window_counts(row, "red")
    assert totals["live"]["attack"] == totals["wait"]["attack"] == 1
    assert totals["live"]["window_bot_ms"] == totals["wait"]["window_bot_ms"] == 1100
    assert totals["wait"]["eligible_windows"] == totals["live"]["eligible_windows"] == 1
    windows["blue_1"][0]["events"].append([2000, "tick_started"])
    with pytest.raises(ValueError, match="violates assignment"):
        window_counts(row, "red")


def test_exact_randomization_uses_pairs_and_retains_draws():
    scores = {0: [1, 1], 1: [1, 1], 2: [1, 1], 3: [1, 1]}
    assert paired_summary(scores)["randomization_p"] == 2 / 16
    assert paired_summary({0: [0.5, 0.5], 1: [0, 1]})["randomization_p"] == 1
    assert paired_summary({0: [1, 0.5], 1: [0]})["mean_points"] == 0.75


def test_replays_cover_every_release_order_and_same_source_programs():
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp4_bedwars_2x2.jsonl").exists():
        pytest.skip("Requires private historical archive (exp4_bedwars_2x2.jsonl)")

    timed, fixed = replay_plan(), pause_plan()

    def cells(plan):
        return Counter((h, red[0], blue[0], cond) for h, red, blue, _, cond in plan)

    assert len(timed) == 24 and len(fixed) == 16
    assert set(cells(timed).values()) == set(cells(fixed).values()) == {2}
    assert set(cells(fixed)) == {k for k in cells(timed) if k[-1] != "simultaneous"}
    for _, red, blue, _, _ in fixed:
        assert all(len(programs) == 3 for _, programs in (red, blue))


def test_endpoint_rejects_post_deadline_and_score_inconsistency():
    row = {
        "task_id": "mini_bedwars",
        "winner": "red",
        "duration_s": 120.0,
        "endpoint_ms": 121000,
        "clock_origin_ms": 1000,
        "endpoint": {"last_poll_s": 119.8, "poll_start_s": 119.79, "reason": "deadline",
                     "hud": {"RedBed": 1, "BlueBed": 1, "RedAlive": 3, "BlueAlive": 3}},
        "metrics": {
            "red_bed_intact": True,
            "blue_bed_intact": True,
            "red_alive": 3,
            "blue_alive": 3,
            "red_deaths": 2,
            "blue_deaths": 3,
        },
    }
    verify_endpoint(row)
    bad_score = dict(row, winner="blue")
    with pytest.raises(ValueError, match="disagrees with snapshot"):
        verify_endpoint(bad_score)
    late = deepcopy(row)
    late["endpoint"]["last_poll_s"] = 120.1
    with pytest.raises(ValueError, match="beyond wall-clock"):
        verify_endpoint(late)
    different_hud = deepcopy(row)
    different_hud["endpoint"]["hud"]["RedBed"] = 0
    with pytest.raises(ValueError, match="HUD disagrees"):
        verify_endpoint(different_hud)


def test_referee_retries_a_malformed_read_without_scoring_it_as_a_block():
    link = Mock()
    arena = ArenaManager(link)
    link.cmd.side_effect = ["The time is 41257Test failed", "Test passed"]
    assert arena.is_air(1, 2, 3)
    link.cmd.side_effect = ["Test failed, count: 0"]
    assert not arena.is_air(1, 2, 3)
    link.cmd.side_effect = ["", "unavailable"]
    with pytest.raises(RconError, match="Unrecognized block-test"):
        arena.is_air(1, 2, 3)
