"""Prism Relay's blueprint, row timing and snapshot scoring."""

from collections import Counter
from math import dist

import pytest

from embodied.prism_relay import PrismRelay


class Board:
    """Simulate only the two world changes performed when a row opens."""

    def __init__(self):
        self.blocks = {}
        for x, y, color in PrismRelay.cells():
            self.blocks[x - 8, y, 0] = f"minecraft:{color}_concrete" if y == 1 else "minecraft:light_gray_concrete"
            if y > 1:
                self.blocks[x, y, 0] = "minecraft:barrier"

    def block_matches(self, x, y, z, material):
        return self.blocks.get((x, y, z), "minecraft:air") == material

    def cmd(self, line):
        parts = line.split()
        if parts[0] == "setblock":
            self.blocks[tuple(map(int, parts[1:4]))] = parts[4]
        else:
            row = int(parts[2])
            assert line == f"fill 0 {row} 0 5 {row} 0 minecraft:air replace minecraft:barrier"
            for x in range(6):
                del self.blocks[x, row, 0]

    def complete(self, row):
        for x, y, color in PrismRelay.cells():
            if y == row:
                self.blocks[x, y, 0] = f"minecraft:{color}_wool"


def test_three_unique_kits_and_balanced_interlocking_columns():
    task = PrismRelay()
    with pytest.raises(ValueError):
        task.build_roster(["Solo"])
    roster, defenders = task.build_roster(["Player1", "Player2", "Player3"])
    assert defenders == []
    counts = Counter(color for x, y, color in task.cells())
    assert counts == {"cyan": 10, "magenta": 10, "yellow": 10}
    kits = {s.items[0][0] for s in roster}
    assert kits == {f"{c}_wool" for c in counts}
    for spec in roster:
        brief = task.instructions_for(spec, [s.username for s in roster if s != spec], [])
        assert spec.items[0][0] in brief
        for x, y, _ in task.cells():
            # The generic placeBlock skill tries pathfinding beyond 4.4 blocks.
            assert dist(spec.spawn_pos, (x + 0.5, y + 0.5, 0.5)) < 4.4
    for col in zip(*task.pattern, strict=True):
        assert set(col) == set("CYM")
        assert all(a != b for a, b in zip(col, col[1:]))


def test_reveals_persist_and_late_repairs_only_earn_final_credit():
    task = PrismRelay()
    board, state = Board(), {}

    def poll(t):
        return task.on_poll(board, board, t, {}, [], state)

    assert poll(0)["hud"]["Exact"] == 0
    for y, reveal in enumerate(task.reveal_times, start=1):
        if y > 1:
            poll(reveal - 0.1)
            assert board.block_matches(0, y, 0, "minecraft:barrier")
            assert board.block_matches(-8, y, 0, "minecraft:light_gray_concrete")
            poll(reveal)
        assert board.block_matches(0, y, 0, "minecraft:air")
        assert board.block_matches(-8, 1, 0, "minecraft:cyan_concrete")
        board.complete(y)
        if y == 2:
            board.blocks[1, y, 0] = "minecraft:blue_wool"
        result = poll(reveal + 8.2)
        assert result["done"] is (y == 5)
        assert result["hud"]["Exact"] == 6 * y - (y == 2)
        board.complete(y)
    win = task.final_outcome(76.2, [], state)
    assert win.passed is True and win.score == 1 and win.duration_s == 76.2
    assert win.metrics["on_time"] == 29
    assert [r["correct"] for r in win.metrics["rows"]] == [6, 5, 6, 6, 6]

    # Frozen-state scan must override previous credit even inside the throttle.
    del board.blocks[5, 5, 0]
    state["force_scan"] = True
    assert not poll(76.3)["done"]
    loss = task.final_outcome(76.3, [], state)
    assert loss.passed is False and loss.score == 29 / 30
    assert win.metrics["by_color"]["cyan"] == 10


def test_idle_games_and_repeated_resets():
    task = PrismRelay()
    for _ in range(2):
        board, state = Board(), {}
        for t in task.reveal_times:
            for check in (t, t + 8):
                assert not task.on_poll(board, board, check, {}, [], state)["done"]
        end = task.final_outcome(90, [], state)
        assert end.passed is False and end.score == 0
        assert end.metrics["on_time"] == 0
        assert [r["revealed_s"] for r in end.metrics["rows"]] == list(task.reveal_times)


def test_lost_or_delayed_checks_are_distinct_from_agent_failures():
    task, board, state = PrismRelay(), Board(), {}
    task.on_poll(board, board, 10, {}, [], state)
    for t in task.reveal_times[1:]:
        for check in (t, t + 8):
            task.on_poll(board, board, check, {}, [], state)
    assert task.final_outcome(90, [], state).metrics["on_time"] is None
    with pytest.raises(RuntimeError, match="delayed"):
        task.on_poll(board, board, 21, {}, [], {})
