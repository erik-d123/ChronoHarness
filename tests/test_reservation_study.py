import json
from pathlib import Path
import subprocess

from embodied.reservation_analysis import independent_outcome


def test_simultaneous_claim_receipts_and_physical_dispatch_are_independent():
    """An unhonored reservation can coexist with a crash; held carts occupy nothing."""
    script = """
    import {applyPlan,fixtures,travel} from './embodied/reservation_study.mjs';
    const board={chat:[],plans:{},claims:{},receipts:{A:null,B:null}};
    const cell={x:0,z:0,t:2};
    const a=applyPlan(board,'reserve','A',{claim:[cell]});
    const b=applyPlan(board,'reserve','B',{claim:[cell]});
    const before=JSON.stringify(board.claims);
    const invalid=applyPlan(board,'reserve','A',{claim:[cell,cell]});
    const f=fixtures()[0],crash=travel(f.agents,{A:{depart:0},B:{depart:0}});
    const held=travel(f.agents,{A:{depart:null},B:{depart:0}});
    console.log(JSON.stringify({a,b,before,invalid,after:JSON.stringify(board.claims),f,crash,held}));
    """
    root = Path(__file__).resolve().parents[1]
    r = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=root))
    assert r["a"]["receipt"]["ok"] and not r["b"]["receipt"]["ok"]
    assert r["before"] == r["after"] and r["invalid"]["receipt"]["reason"] == "invalid"
    for name, departures in [("crash", {"A": 0, "B": 0}), ("held", {"A": None, "B": 0})]:
        expected_trips, expected_crash = independent_outcome(r["f"]["agents"], departures)
        assert r[name] == {"trips": expected_trips, "crash": expected_crash}
    assert r["crash"]["crash"] == [2, 0, 0]
    assert r["held"]["trips"]["B"]["status"] == "delivered"


def test_all_published_dispatches_and_interlocks_match_the_saved_routes():
    from pathlib import Path as FixturePath
    import pytest

    if not (FixturePath(__file__).resolve().parents[1] / "results" / "exp15_reservation_policies.jsonl").exists():
        pytest.skip("Requires private historical archive (exp15_reservation_policies.jsonl)")

    import gzip

    from embodied.reservation_analysis import summarize
    from embodied.reservation_interlock import replay

    results = Path(__file__).resolve().parents[1] / "results"
    policies = [json.loads(s) for s in (results / "exp15_reservation_policies.jsonl").read_text().splitlines()]
    with gzip.open(results / "exp15_reservation_episodes.jsonl.gz", "rt") as f:
        rows = [json.loads(s) for s in f]
    assert summarize(rows, policies) == json.loads((results / "exp15_reservation_summary.json").read_text())
    with gzip.open(results / "exp15_reservation_interlock.jsonl.gz", "rt") as f:
        checked = [json.loads(s) for s in f]
    assert [replay(r) for r in rows if r["mode"] == "reserve"] == checked
