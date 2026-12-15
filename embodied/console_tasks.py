"""Single-player Minecraft controls for changing targets and sparse feedback."""

from __future__ import annotations

from .hard_tasks import HardBenchmarkTask, HardTaskOutcome
from .new_tasks import _landscape, _team1_roster, SCENE


class ConsoleTask(HardBenchmarkTask):
    pass_at = 6
    time_limit_s = 67.0
    camera_angle = (-6.5, 8.0, 0.5, -90.0, 35.0)
    samples = tuple(range(20, 66, 5))
    lanes = tuple(range(-2, 3))
    colors = ("red", "orange", "yellow", "lime", "cyan")

    def build_roster(self, llm_usernames):
        if len(llm_usernames) != 1:
            raise ValueError("Console tasks require one player")
        return _team1_roster(llm_usernames, [(0.5, 0, 0.5)], []), []

    def setup_teams_and_gear(self, rcon, roster):
        super().setup_teams_and_gear(rcon, roster)
        rcon.cmd(f"gamemode adventure {roster[0].username}")

    def setup_world(self, rcon, arena):
        arena.clear_for_live_play()
        _landscape(rcon, *SCENE)
        for cmd in (
            "difficulty peaceful",
            "time set 6000",
            "setworldspawn 0 0 0",
            "fill -3 -1 -6 8 -1 6 minecraft:gray_concrete",
            "fill -2 -1 -5 7 -1 5 minecraft:smooth_quartz",
            "fill 5 0 -3 5 4 3 minecraft:black_concrete",
            "fill 4 0 -3 4 0 3 minecraft:polished_deepslate",
        ):
            rcon.cmd(cmd)
        for z, color in zip(self.lanes, self.colors, strict=True):
            rcon.cmd(f"fill 1 -1 {z} 4 -1 {z} minecraft:{color}_concrete")
            rcon.cmd(f"setblock 2 0 {z} minecraft:lever[face=floor,facing=east,powered=false]")
            rcon.cmd(f"setblock 5 1 {z} minecraft:{color}_concrete")
        for z in (-4, 4):
            rcon.cmd(f"fill 5 0 {z} 5 4 {z} minecraft:polished_deepslate")
            rcon.cmd(f"setblock 5 5 {z} minecraft:sea_lantern")
            rcon.cmd(f"fill -1 -1 {z} 3 -1 {z} minecraft:black_concrete")
        self.display(rcon, self.initial)

    def display(self, rcon, bits):
        for z, bit in zip(self.lanes, bits, strict=True):
            block = "sea_lantern" if bit == "1" else "gray_concrete"
            rcon.cmd(f"setblock 5 2 {z} minecraft:{block}")

    def instructions_for(self, spec, teammates, opponents):
        return (
            f"{self.title}. Solo. You stand at (0.5,0,0.5) in adventure mode. Stay there. "
            "All five floor levers (2,0,z) are in reach, ordered by z=-2,-1,0,1,2. "
            "Read bot.blockAt(new Vec3(2,0,z)).getProperties().powered (true is 1). "
            "Toggle with await bot.activateBlock(block). Allow 150ms for updates. "
            "Read the five display blocks (5,2,z) with bot.blockAt(...).name. "
            "sea_lantern is 1, gray_concrete is 0. Read live blocks during execution. "
            "The server checks all five levers together at t=20,25,...,65s (10 checks). "
            "You have 67s. Use short scripts. Log your observations. " + self.rule
        )

    def read(self, arena):
        bits = ""
        for z in self.lanes:
            if arena.block_matches(2, 0, z, "minecraft:lever[powered=true]"):
                bits += "1"
            elif arena.block_matches(2, 0, z, "minecraft:lever[powered=false]"):
                bits += "0"
            else:
                raise RuntimeError("Missing lever at checkpoint")
        return bits

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state):
        history = state.setdefault("checks", [])
        events = []
        i = len(history)
        if i < len(self.samples) and elapsed_s >= self.samples[i]:
            if elapsed_s - self.samples[i] > 2:
                raise RuntimeError("Delayed console check")
            expected = self.target(i)
            actual = self.read(arena)
            count = sum(a == b for a, b in zip(actual, expected, strict=True))
            history.append(dict(t=round(elapsed_s, 2), actual=actual, matched=count))
            events.append(f"Check {i + 1} at {elapsed_s:.1f}s: {actual} matched {count}/5")
            z = -4 if i < 5 else 4
            block = "emerald_block" if count == 5 else "red_terracotta"
            rcon.cmd(f"setblock {i % 5 - 1} -1 {z} minecraft:{block}")
            self.after_check(rcon, history)
        return dict(
            done=False, events=events, hud={"Checks": len(history), "Exact": sum(x["matched"] == 5 for x in history)}
        )

    def final_outcome(self, elapsed_s, roster, state):
        history = state["checks"]
        if len(history) != len(self.samples):
            raise RuntimeError("Incomplete console game")
        exact = sum(c["matched"] == 5 for c in history)
        passed = exact >= self.pass_at
        return HardTaskOutcome(
            task_id=self.task_id,
            passed=passed,
            score=exact / len(history),
            duration_s=elapsed_s,
            summary=f"{exact}/10 exact",
            metrics={"exact": exact, "checks": history},
        )


class SignalSprint(ConsoleTask):
    task_id = "signal_sprint"
    title = "Signal Sprint"
    patterns = ("10010", "01101", "11000", "00111", "10101", "01010", "11010", "00101", "01110", "10001")
    initial = patterns[0]
    rule = (
        "Copy the display exactly to the five levers. It changes immediately after each check. "
        "Match at least six checks to pass. Keep watching for changes."
    )

    def target(self, index):
        return self.patterns[index]

    def after_check(self, rcon, history):
        if len(history) < len(self.patterns):
            self.display(rcon, self.target(len(history)))


class CipherLock(ConsoleTask):
    task_id = "cipher_lock"
    pass_at = 5
    title = "Cipher Lock"
    initial = "00000"
    rule = (
        "Find a fixed secret five-bit code. The number of sea_lanterns after each check tells you "
        "how many positions were correct, never which. The row at (5,3,z) shows your last checked "
        "lever pattern, using the same encoding. No feedback before 20s. The secret stays unchanged. "
        "Earn a point each check your entire setting is correct. Keep the solution. Five points pass."
    )

    def setup_world(self, rcon, arena):
        super().setup_world(rcon, arena)
        rcon.cmd("fill 5 3 -2 5 3 2 minecraft:gray_concrete")

    def target(self, index):
        return "10110"

    def after_check(self, rcon, history):
        last = history[-1]
        for z, bit in zip(self.lanes, last["actual"], strict=True):
            block = "sea_lantern" if bit == "1" else "gray_concrete"
            rcon.cmd(f"setblock 5 3 {z} minecraft:{block}")
        self.display(rcon, "1" * last["matched"] + "0" * (5 - last["matched"]))
