"""Trial plans of the signal-relay and fast-flash studies, shared by the live runner and the analyses."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import count, product
import random

CONDITIONS = ("live", "latest", "buffer2", "buffer4")
SAMPLING_CONDITIONS = ("live", "poll5", "poll10", "poll20")
WIDTHS_MS = (50, 100, 200)
COLORS = ("RED", "BLUE")
RULES = ("sticky", "flash", "pair")
MODELS = ("gpt-6.1-terra", "gpt-6.2-sol")
# the published fast-flash run
SAMPLING_SEED = 59726


@dataclass(frozen=True)
class Trial:
    block: int
    index: int
    rule: str
    cues: tuple[str, ...]
    conditions: tuple[str, ...]
    width_ms: int = 0
    offset_ms: float = 0.0


def lane_orders(rng, arms, shuffled_shifts=False):
    """Yield one lane assignment per trial.

    Every len(arms) trials draw a fresh arm order, and each trial in the batch rotates it by a different shift,
    so each arm visits each lane once per batch.
    """
    n = len(arms)
    for i in count():
        if i % n == 0:
            order = rng.sample(arms, k=n)
            shifts = rng.sample(range(n), k=n) if shuffled_shifts else range(n)
        shift = shifts[i % n]
        yield order[shift:] + order[:shift]


def cases(rules=RULES):
    return [(r, c) for r in rules for c in product(COLORS, repeat=2 if r == "pair" else 1)]


def design(seed: int, blocks: int, rules=RULES):
    rng = random.Random(seed)
    for block in range(blocks):
        order = cases(rules)
        rng.shuffle(order)
        for i, ((rule, cues), lanes) in enumerate(zip(order, lane_orders(rng, CONDITIONS, True))):
            yield Trial(block, i, rule, cues, tuple(lanes))


def sampling_design(seed):
    rng = random.Random(seed)
    trials = list(product(WIDTHS_MS, range(8), COLORS))
    rng.shuffle(trials)
    for i, ((width, phase, color), lanes) in enumerate(zip(trials, lane_orders(rng, SAMPLING_CONDITIONS, True))):
        yield Trial(0, i, "flash", (color,), tuple(lanes), width, 12.5 + 25 * phase)


def expected_answer(rule, cues):
    if rule == "pair":
        return "LEFT" if cues[0] == cues[1] else "RIGHT"
    return "LEFT" if cues[0] == "RED" else "RIGHT"


def schedule(rule, cues):
    # Fractions of an externally imposed fixed wait. Every trial has the same GO time.
    events = [(0.15, cues[0])]
    if rule in ("flash", "pair"):
        events.append((0.33, "GRAY"))
    if rule == "pair":
        events.extend([(0.52, cues[1]), (0.70, "GRAY")])
    return events


def lever_side(code, both="BOTH"):
    """Side named by a lane's scoreboard code: 1 is the left lever powered, 2 the right, 3 both."""
    return {0: None, 1: "LEFT", 2: "RIGHT", 3: both}[code]
