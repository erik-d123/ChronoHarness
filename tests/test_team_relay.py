"""Cold-handoff input balance and complete published relay reproduction."""
from collections import Counter, defaultdict
import json

from embodied.team_relay_design import CHANNELS, design, transfer_design
from embodied.team_relay_audit import ROOT, results


def test_factorial_has_no_target_leak_from_stale_west_and_complete_east():
    schedule = list(transfer_design(59714))
    visible = defaultdict(Counter)
    for s in schedule:
        old_w, old_e = s["initial"]
        new_w, new_e = s["final"]
        visible[(old_w, old_e, new_e)][new_w == new_e] += 1
        assert s["backfill"] and s["handoff"] and set(s["channels"]) == set(CHANNELS)
    assert len(visible) == 8
    assert all(c == {True: 1, False: 1} for c in visible.values())
    assert len(list(design(59714))) == 32


def test_primary_transfer_and_oracle_reproduce_from_actual_levers_and_delivered_inputs():
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp14_team_summary.json").exists():
        pytest.skip("Requires private historical archive (exp14_team_summary.json)")

    saved = json.loads((ROOT / "exp14_team_summary.json").read_text())
    assert saved == results()
    assert [saved[k]["physical_choices"] for k in ("primary", "transfer", "mechanics")] == [960, 960, 160]
    for cell in saved["transfer"]["cells"]:
        if cell["channel"] in ("isolated", "live_chat", "json_plan"):
            assert cell["observable_maximum"] == 8
