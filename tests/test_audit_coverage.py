"""Run-only local data must be checked before, and stripped from, the public export."""

import gzip
import hashlib
import json
from pathlib import Path

import pytest

from embodied.console_tasks import SignalSprint
from scripts.audit_coverage import audit, export, outcome, read

RESULTS = Path(__file__).resolve().parents[1] / "results"


def make_pair(raw):
    def append(name, line):
        with (raw / name).open("a") as f:
            f.write(line + "\n")

    for attempt in (1, 2):
        key = f"Opus-signal_sprint-L0_bare-{attempt}"
        note = "private text"
        notes, usage, hashes = {}, [], {}
        if attempt == 2:
            notes["bot_1"] = note
            hashes["bot_1"] = hashlib.sha256(note.encode()).hexdigest()
            usage.append(dict(bot="bot_1", in_tokens=100, out_tokens=10, cost_usd=0.0006))
            (raw / f"{key}.note").write_text(json.dumps([notes, usage]))
        turn = dict(
            turn=1,
            requested_at_s=0.02,
            t=6.0,
            latency_s=4.0,
            ok=True,
            code=note,
            logs=[note],
            in_tokens=100,
            out_tokens=10,
            finish_reason="stop",
            reasoning_tokens=None,
        )
        entries = [dict(observation='json\n{"self":{"team":"team1"}}\n```' + note, response=note)]
        metrics = dict(
            exact=10,
            checks=[
                dict(t=sample, actual=bits, matched=5)
                for sample, bits in zip(SignalSprint.samples, SignalSprint.patterns, strict=True)
            ],
        )
        row = dict(
            task_id="signal_sprint",
            model_label="Opus",
            model="anthropic/claude-opus-5.5",
            harness="L0_bare",
            attempt=attempt,
            repeat_idx=attempt - 1,
            memory_arm="lessons",
            cell=["signal_sprint", "L0_bare", "lessons", attempt],
            lessons=notes,
            lesson_usage=usage,
            prior_hash=hashes,
            bots_per_team=1,
            effort="low",
            max_tokens=None,
            study={"isolated": True},
            passed=True,
            score=1.0,
            metrics=metrics,
            lane=0,
            tps=20,
            duration_s=67,
            bot_logs={"bot_1": [turn]},
            transcripts={"bot_1": entries},
            llm_calls=1,
            llm_errors=0,
            js_ok=1,
            js_err=0,
            in_tokens=100,
            out_tokens=10,
            bridge_errors=0,
            observation_errors=0,
            channel_errors={},
            worker_errors=[],
            unfinished_workers=0,
            cost_usd=0.0006,
            total_cost_usd=0.0006 * attempt,
            telemetry=dict(
                referee_poll_start_s=list(range(68)),
                adopted_continuous_bots=0,
                inference_windows=1,
                inference_active_windows=0,
                inference_actions=0,
            ),
        )
        (raw / f"{key}.json").write_text(json.dumps(row))
        append("lane0.tsv", f"{100 * attempt}\t{key}\tstart\t0")
        append("lane0.tsv", f"{100 * attempt + 67}\t{key}\tend\t1")
        if attempt == 2:
            append("http.tsv", f"201\t{key}\t429")
        for _ in range(attempt):
            append("http.tsv", f"{100 * attempt + 2}\t{key}\t200")
            append("usage.tsv", f"{100 * attempt + 2}\t{key}\t100\t10\t0.0006")
    append("http.tsv", "0\texcluded\t200")
    append("usage.tsv", "0\texcluded\t200\t10\t0.001")


def test_partial_export_separates_meter_and_omits_text(tmp_path):
    make_pair(tmp_path)
    rows, meta = audit(tmp_path, extended=True)
    assert meta["scheduled"] == 153 and len(meta["missing"]) == 151
    assert meta["retained_usd"] == 0.0018 and meta["unassigned_usd"] == 0.001
    assert meta["notes_checked"] == 1 and rows[1]["note_words"] == 2
    assert meta["http_all"] == {"200": 4, "429": 1} and rows[1]["flags"] == "rate"
    assert "private text" not in json.dumps([rows, meta])
    export(tmp_path / "public", rows, meta)
    assert read(tmp_path / "public") == (rows, meta)


@pytest.mark.parametrize("damage", ["digest", "blank", "slot", "checkpoint", "outcome", "token", "numeric"])
def test_unsafe_or_inconsistent_records_fail_closed(tmp_path, damage):
    make_pair(tmp_path)
    path = tmp_path / f"Opus-signal_sprint-L0_bare-{1 if damage == 'blank' else 2}.json"
    row = json.loads(path.read_text())
    if damage == "digest":
        row["lessons"]["bot_1"] = "tamper"
    elif damage == "blank":
        row["prior_hash"]["bot_1"] = "tamper"
    elif damage == "slot":
        row["harness"] = "L3_skills"
    elif damage == "checkpoint":
        row["metrics"]["checks"][0]["actual"] = "00000"
    elif damage == "outcome":
        row["passed"] = 67.0
    elif damage == "token":
        row["out_tokens"] += 1
    else:
        row["bot_logs"]["bot_1"][0]["reasoning_tokens"] = "private text"
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="Invalid coverage record"):
        audit(tmp_path)


def test_challenge_fraction_and_ineligible_points():
    metrics = json.loads((RESULTS / "prism_controls.json").read_text())
    result, _ = outcome("prism_relay", metrics, {})
    assert result["passed"] and result["score"] == 1.0 and result["on_time"] == 30
    metrics["rows"][-1]["sampled_s"] += 3
    with pytest.raises(ValueError):
        outcome("prism_relay", metrics, {})
    metrics["on_time"] = None
    assert outcome("prism_relay", metrics, {})[0]["on_time"] is None
    metrics = json.loads((RESULTS / "freight_controls.json").read_text())
    result, _ = outcome("freight_switch", metrics, {})
    assert result["passed"] and result["value"] == 50
    metrics["checks"][-1]["nearby"] = False
    with pytest.raises(ValueError):
        outcome("freight_switch", metrics, {})


def test_prior_team_results_recompute_from_observations():
    with gzip.open(RESULTS / "study108.jsonl.gz") as file:
        for line in file:
            row = json.loads(line)
            result, _ = outcome(row["task_id"], row["metrics"], {})
            assert (result["passed"], result["score"]) == (row["passed"], row["score"])


def test_team_outcomes_verify_both_criteria():
    metrics = dict(doors_open=[0, 2], best_rows={"0": 4, "1": 2, "2": 4, "3": 3})
    assert outcome("redstone_vault", metrics, {})[0]["passed"]
    assert not outcome("harvest_market", {"coins": {"red": 144, "blue": 144}}, {})[0]["passed"]
    metrics = dict(
        wall_destroyed=65,
        villager_harmed=False,
        safety_violated=False,
        unsafe_ignition_polls=0,
        min_villager_hp=20,
        evac_t=1,
        first_prime_t=2,
    )
    assert outcome("demolition_order", metrics, {})[0]["passed"]
    metrics.update(safety_violated=True, unsafe_ignition_polls=1)
    assert not outcome("demolition_order", metrics, {})[0]["passed"]


def test_pvp_both_sides_threshold_and_tiebreak():
    from scripts.audit_coverage import pvp_totals

    same = dict(
        red_bed_intact=True,
        blue_bed_intact=True,
        red_alive=3,
        blue_alive=3,
        red_deaths=1,
        blue_deaths=1,
        winner="draw",
        score_red=0,
        score_blue=0,
    )
    assert outcome("mini_bedwars", same, {})[0]["score"] == 0.5
    same.update(red_deaths=2, winner="blue", score_blue=0.75)
    assert outcome("mini_bedwars", same, {})[0]["score"] == 0
    same.update(
        red_bed_intact=False, blue_bed_intact=False, red_alive=0, blue_alive=0, winner="draw", score_red=1, score_blue=1
    )
    result, details = outcome("mini_bedwars", same, {})
    assert result["score"] == 0.5 and details["simultaneous"]
    p = dict(red_hits=12, blue_hits=12, win_threshold=12, winner="draw", score_red=1, score_blue=1)
    result, details = outcome("tnt_cannon_duel", p, {})
    assert details["simultaneous"] and result["score"] == 0.5
    p.update(winner="red")
    with pytest.raises(ValueError, match="winner"):
        outcome("tnt_cannon_duel", p, {})
    records = pvp_totals([dict(task="mini_bedwars", harness="Bare", blue_harness="Skills", winner="blue")])
    assert records[("mini_bedwars", "Skills")]["win"] == records[("mini_bedwars", "Bare")]["loss"] == 1


def test_main_separates_pilots_and_cross_checks_blue_harness(tmp_path):
    make_pair(tmp_path)
    rows, meta = audit(tmp_path, main=True)
    assert not rows and meta["scheduled"] == 102 and meta["logged_usd_plan"] == 0
    assert meta["http_plan"] == {} and meta["http_all"]["429"] == 1
    path = tmp_path / "Opus-mini_bedwars-L0_bare-1.json"
    row = json.loads((tmp_path / "Opus-signal_sprint-L0_bare-1.json").read_text())
    bots = [f"{color}_{i}" for color in ("red", "blue") for i in (1, 2, 3)]
    for k in ("bot_logs", "transcripts"):
        row[k] = {bot: row[k]["bot_1"] for bot in bots}
    counts = dict(adopted_continuous_bots=0, inference_windows=3, inference_active_windows=0, inference_actions=0)
    row["telemetry"].update(inference_windows=6, by_team={"red": counts, "blue": counts})
    row.update(
        task_id="mini_bedwars",
        blue_harness="L3_skills",
        memory_arm="none",
        cell=["mini_bedwars", "L0_bare", "none", 1],
        study={"isolated": True, "max_requests": 5},
        bots_per_team=3,
        js_ok=6,
        llm_calls=6,
        in_tokens=600,
        out_tokens=60,
        cost_usd=0.0036,
        total_cost_usd=0.0036,
        passed=False,
        score=0.5,
        duration_s=120,
        metrics=dict(
            red_bed_intact=True,
            blue_bed_intact=True,
            red_alive=3,
            blue_alive=3,
            red_deaths=0,
            blue_deaths=0,
            winner="draw",
            score_red=0,
            score_blue=0,
        ),
    )
    path.write_text(json.dumps(row))
    rows, meta = audit(tmp_path, main=True)
    assert len(rows) == 1 and rows[0]["winner"] == "draw" and rows[0]["blue_harness"] == "Skills"
    assert rows[0]["interface_errors"] == 6  # Deliberately reused solo observations.
    assert {"meter", "log"} <= set(rows[0]["flags"].split())
    row["blue_harness"] = "L5_guided"
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="slot"):
        audit(tmp_path, main=True)
