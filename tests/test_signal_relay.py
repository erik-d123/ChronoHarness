import json
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

from embodied.signal_design import COLORS, CONDITIONS, RULES, design, expected_answer, sampling_design, schedule


def test_matched_design_is_exhaustive_and_rotates_lanes():
    trials = list(design(seed=91, blocks=2))
    assert trials == list(design(seed=91, blocks=2))
    assert len(trials) == 16
    for block in range(2):
        rows = [t for t in trials if t.block == block]
        assert len({(t.rule, t.cues) for t in rows}) == 8
        for rule in RULES:
            assert {t.cues for t in rows if t.rule == rule} == set(
                product(COLORS, repeat=2 if rule == "pair" else 1)
            )
        for lane in range(4):
            assert Counter(t.conditions[lane] for t in rows) == dict.fromkeys(CONDITIONS, 2)


def test_information_ceiling_and_exhaustive_answers():
    for rule, ceilings in {
        "sticky": [1.0, 1.0, 1.0],
        "flash": [0.5, 1.0, 1.0],
        "pair": [0.5, 0.5, 1.0],
    }.items():
        for depth, ceiling in zip((0, 2, 4), ceilings, strict=True):
            by_obs = defaultdict(Counter)
            for trial in design(1, 1, [rule]):
                events = schedule(trial.rule, trial.cues)
                colors = tuple(col for _, col in events)
                history = colors[-depth:] if depth else ()
                by_obs[(colors[-1], history)][expected_answer(rule, trial.cues)] += 1
            best = sum(max(counts.values()) for counts in by_obs.values())
            assert best / sum(sum(counts.values()) for counts in by_obs.values()) == ceiling


def test_visible_buffer_contains_raw_color_changes_including_resets():
    assert schedule("pair", ("RED", "RED")) == [
        (0.15, "RED"), (0.33, "GRAY"), (0.52, "RED"), (0.70, "GRAY")
    ]
    assert expected_answer("pair", ("RED", "RED")) == "LEFT"
    assert expected_answer("pair", ("RED", "BLUE")) == "RIGHT"


def test_sampling_crosses_width_phase_and_color_and_rotates_all_four_lanes():
    rows = list(sampling_design(59726))
    expected = set(product((50, 100, 200), (12.5 + 25*i for i in range(8)), COLORS))
    assert {(row.width_ms, row.offset_ms, row.cues[0]) for row in rows} == expected
    assert len(rows) == len(expected)
    for start in range(0, len(rows), 4):
        for lane in range(4):
            assert {row.conditions[lane] for row in rows[start:start+4]} == {"live", "poll5", "poll10", "poll20"}


def test_published_relay_rows_follow_the_seeded_design():
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp11_signal_relay.jsonl").exists():
        pytest.skip("Requires private historical archive (exp11_signal_relay.jsonl)")

    plan = {(t.block, t.index): t for t in design(seed=11, blocks=2)}
    rows = (Path(__file__).resolve().parents[1] / "results/exp11_signal_relay.jsonl").read_text().splitlines()
    assert len(rows) == 384
    for row in map(json.loads, rows):
        trial = plan[(row["block"], row["stimulus_index"])]
        assert (trial.rule, list(trial.cues), trial.conditions[row["lane"]]) == (row["rule"], row["cues"], row["condition"])
