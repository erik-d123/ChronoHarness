"""Freight referee invariants, including exact credit cutoffs and fail-closed checks."""

import pytest

from embodied.freight_switch import FreightSwitch


class World:
    def __init__(self, task, index=0, active=(), nearby=True):
        self.markers = {(x, y, 4): kind for x, y, kind in task.displays(index)}
        self.active = set(active)
        self.nearby = nearby

    def block_matches(self, x, y, z, expected):
        if (y, z) == (0, 2):
            return expected == f"minecraft:lever[powered={str(x in self.active).lower()}]"
        return self.markers[x, y, z] == expected

    def cmd(self, command):
        if command.startswith("execute if entity"):
            return "Test passed, count: 1" if self.nearby else "Test failed"
        op, x, y, z, block = command.split()
        assert op == "setblock"
        if block == FreightSwitch.lever:
            self.active.discard(int(x))
        else:
            self.markers[int(x), int(y), int(z)] = block


def test_freight_orders():
    task = FreightSwitch()
    assert len(task.orders) == len(task.samples) == 10
    assert task.samples == tuple(range(20, 84, 7))
    assert len(task.bays) == 4
    assert max(sum(task.payout(i, x) for i in range(10)) for x in task.bays) < task.pass_at
    for i, (express, local) in enumerate(task.orders):
        assert express in task.bays and local in task.bays and express != local
        assert sorted(task.payout(i, x) for x in task.bays) == [0, 0, 3, 5]
        if i > 0:
            assert task.orders[i - 1] != task.orders[i]
    with pytest.raises(ValueError, match="one courier"):
        task.build_roster(["A", "B"])


@pytest.mark.parametrize(
    "active,nearby,credits",
    [
        ([], True, 0),
        ([-18], True, 5),
        ([6], True, 3),
        ([-6], True, 0),
        ([-18, 6], True, 0),
        ([-18], False, 0),
    ],
)
def test_freight_payments(active, nearby, credits):
    task = FreightSwitch()
    world = World(task, active=active, nearby=nearby)
    assert task.read(world, world, "Courier", 0)["credits"] == credits


@pytest.mark.parametrize("express_count,expected,passed", [(0, 30, False), (1, 32, True), (10, 50, True)])
def test_freight_complete_route(express_count, expected, passed):
    task, state = FreightSwitch(), {}
    roster, _ = task.build_roster(["Courier"])
    world = World(task)
    for i, deadline in enumerate(task.samples):
        world.active.add(task.orders[i][0 if i < express_count else 1])
        task.on_poll(world, world, deadline - 0.01, {}, roster, state)
        assert len(state["checks"]) == i
        task.on_poll(world, world, deadline, {}, roster, state)
        assert not world.active
        task.on_poll(world, world, deadline, {}, roster, state)
        assert len(state["checks"]) == i + 1
        assert world.markers == World(task, i + 1).markers
    outcome = task.final_outcome(85, roster, state)
    assert outcome.passed is passed
    assert outcome.score == expected / 50
    assert outcome.duration_s == 85
    assert outcome.metrics["credits"] == expected


def test_freight_rejects_referee_failures():
    task, state = FreightSwitch(), {}
    roster, _ = task.build_roster(["Courier"])
    world = World(task)
    with pytest.raises(RuntimeError, match="Incomplete"):
        task.final_outcome(85, roster, state)
    with pytest.raises(RuntimeError, match="Late"):
        task.on_poll(world, world, 23, {}, roster, state)
    world.markers[-18, 1, 4] = "minecraft:air"
    with pytest.raises(RuntimeError, match="Wrong freight display"):
        task.on_poll(world, world, 20, {}, roster, state)
    assert not state["checks"]
