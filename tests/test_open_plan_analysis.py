import pytest
from embodied.open_plan_analysis import trace_metrics


def test_a_peer_read_requires_a_current_version_by_another_bot_and_stops_at_endpoint():
    rows = [
        {"id": 1, "actor": "red_1", "kind": "write", "key": "role", "value": "defend", "ms": 10},
        {"id": 2, "actor": "red_1", "kind": "read", "versions": [1], "ms": 11},
        {"id": 3, "actor": "red_2", "kind": "read", "versions": [1], "ms": 12},
        {"id": 4, "actor": "red_2", "kind": "read", "versions": [1], "ms": 13},
        {"id": 5, "actor": "red_3", "kind": "read", "versions": [1], "ms": 15},
    ]
    metrics = trace_metrics(rows, "red", 0, 14, True)
    assert (metrics["reads"], metrics["peer_reads"], metrics["writer_reader_pairs"], metrics["writes_seen_by_peer"]) == (3, 2, 1, 1)
    with pytest.raises(ValueError):
        trace_metrics([*rows, {"id": 6, "actor": "red_3", "kind": "read", "versions": [], "ms": 16}], "red", 0, 20, True)


def test_published_optional_and_guided_numbers_come_from_the_correct_fixture_sets():
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp16_open_plan.jsonl").exists():
        pytest.skip("Requires private historical archive (exp16_open_plan.jsonl)")

    import json
    from pathlib import Path
    from embodied.open_plan_analysis import summarize

    results = Path(__file__).resolve().parents[1] / "results"
    for file, cohort in [("exp16_open_plan", "optional"), ("exp16_onboarding", "onboarding")]:
        rows = [json.loads(s) for s in (results / (file + ".jsonl")).read_text().splitlines()]
        expected = json.loads((results / (file + "_summary.json")).read_text())
        assert summarize(rows, cohort) == expected
