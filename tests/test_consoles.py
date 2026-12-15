import itertools
from types import SimpleNamespace
import pytest

from embodied.console_tasks import SignalSprint, CipherLock
from scripts.coverage import MODELS, HARNESSES, TEAM, CONSOLES, blocks, challenge_blocks


@pytest.mark.parametrize("task", [SignalSprint(), CipherLock()])
def test_console_scores(task):
    with pytest.raises(RuntimeError):
        task.final_outcome(67, [], {"checks": []})
    for count in range(11):
        outcome = task.final_outcome(67, [], {"checks": [{"matched": 5 if i < count else 4} for i in range(10)]})
        assert outcome.score == count / 10
        assert outcome.passed is (count >= task.pass_at)
        assert outcome.duration_s == 67
    with pytest.raises(RuntimeError, match="Delayed"):
        task.on_poll(None, None, 22.1, {}, [], {})
    with pytest.raises(RuntimeError, match="Missing"):
        task.read(SimpleNamespace(block_matches=lambda *args: False))
    with pytest.raises(ValueError):
        task.build_roster(["One", "Two"])
    state = {}
    rcon = SimpleNamespace(cmd=lambda *_: None)
    off = SimpleNamespace(block_matches=lambda *args: "false" in args[-1])
    for t in task.samples:
        for _ in range(2):
            task.on_poll(rcon, off, t, {}, [], state)
    assert len(state["checks"]) == 10
    assert task.final_outcome(67, [], state).score == 0


def test_complete_design():
    assert len(set(SignalSprint.patterns)) == 10
    assert len(set(blocks())) == len(list(blocks())) == 81
    assert set(blocks()) == set(itertools.product(MODELS, CONSOLES, HARNESSES)) | set(
        itertools.product(set(MODELS) - {"DeepSeek"}, TEAM, HARNESSES)
    )
    assert len(list(challenge_blocks())) == 36
    assert set(challenge_blocks()) == set(itertools.product(MODELS, ("prism_relay", "freight_switch"), HARNESSES))


def test_main_schedule_and_sides():
    from collections import Counter
    from scripts.coverage import main_blocks, opponent, PVP, COOP

    plan = list(main_blocks())
    assert len(plan) == len(set(plan)) == 69
    assert sum(2 if task in COOP else 1 for _, task, _ in plan) == 102
    for task in PVP:
        balance = Counter()
        for model in MODELS:
            games = [(h, opponent(m, t, h)) for m, t, h in plan if t == task and m == model]
            assert set(games) == {(h, opponent(model, task, h)) for h in HARNESSES}
            assert {frozenset(pair) for pair in games} == {
                frozenset(pair) for pair in itertools.combinations(HARNESSES, 2)
            }
            assert set(b for _, b in games) == set(HARNESSES)
            balance.update(games)
        assert len(balance) == 6 and set(balance.values()) == {3}
    for task in COOP:
        models = set(MODELS) - ({"DeepSeek"} if task == "harvest_market" else set())
        assert {(m, h) for m, t, h in plan if t == task} == set(itertools.product(models, HARNESSES))
