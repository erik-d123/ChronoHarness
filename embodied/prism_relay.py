"""Three builders weave one upright wool mosaic from a concrete blueprint."""

from __future__ import annotations

from .hard_tasks import HardBenchmarkTask, HardTaskOutcome
from .new_tasks import SCENE, _landscape, _team1_roster


class PrismRelay(HardBenchmarkTask):
    task_id = "prism_relay"
    title = "Prism Relay"
    time_limit_s = 90.0
    reveal_times = (0, 17, 34, 51, 68)
    sample_delay = 8
    camera_angle = (-1.0, 7.5, 13.5, 180.0, 20.0)

    # Bottom to top, increasing x. Each column needs a different color at
    # every step. One bot cannot complete even one column with its own kit.
    pattern = ("CYMMYC", "YMCCMY", "MCYYCM", "YMCCMY", "CYMMYC")
    colors = {"C": "cyan", "Y": "yellow", "M": "magenta"}
    # Each player can reach the entire work surface from their raised pad.
    spawns = [(2.6, 2.5, -0.38), (3.0, 2.5, -1.36), (3.4, 2.5, -0.38)]

    @classmethod
    def cells(cls):
        for y, row in enumerate(cls.pattern, start=1):
            for x, symbol in enumerate(row):
                yield x, y, cls.colors[symbol]

    def build_roster(self, llm_usernames):
        if len(llm_usernames) != 3:
            raise ValueError("Prism Relay requires exactly three builders")
        roster = _team1_roster(llm_usernames, self.spawns, [])
        for spec, color in zip(roster, self.colors.values(), strict=True):
            spec.items = [(f"{color}_wool", 16), ("shears", 1)]
        return roster, []

    def setup_world(self, rcon, arena):
        arena.clear_for_live_play()
        _landscape(rcon, *SCENE)
        for command in (
            "difficulty peaceful",
            "time set 6000",
            "setworldspawn -1 0 3",
            "gamerule doTileDrops false",
            "fill -10 -1 -4 7 -1 4 minecraft:gray_concrete",
            "fill -9 -1 -3 6 -1 3 minecraft:smooth_quartz",
            "fill 2 0 -2 3 1 -1 minecraft:glass",
            "fill 2 2 -2 3 2 -1 minecraft:quartz_slab",
        ):
            rcon.cmd(command)
        for base in (-8, 0):
            rcon.cmd(f"fill {base} 0 0 {base + 5} 0 0 minecraft:polished_blackstone")
            for x in (base - 1, base + 6):
                rcon.cmd(f"setblock {x} 0 0 minecraft:sea_lantern")
            for i, color in enumerate(self.colors.values()):
                rcon.cmd(f"fill {base + 2 * i} -1 3 {base + 2 * i + 1} -1 3 minecraft:{color}_concrete")
        rcon.cmd("fill -8 2 0 -3 5 0 minecraft:light_gray_concrete")
        rcon.cmd("fill 0 2 0 5 5 0 minecraft:barrier")
        self._show_row(rcon, 1)
        # Never serve an incomplete reference or a previous team's work.
        for x, y, color in self.cells():
            template = color if y == 1 else "light_gray"
            target = "air" if y == 1 else "barrier"
            if not arena.block_matches(x - 8, y, 0, f"minecraft:{template}_concrete") or not arena.block_matches(
                x, y, 0, f"minecraft:{target}"
            ):
                raise RuntimeError(f"Prism Relay reset failed at ({x}, {y})")

    def _show_row(self, rcon, row):
        for x, y, color in self.cells():
            if y == row:
                rcon.cmd(f"setblock {x - 8} {y} 0 minecraft:{color}_concrete")
        if row > 1:
            rcon.cmd(f"fill 0 {row} 0 5 {row} 0 minecraft:air replace minecraft:barrier")

    def setup_teams_and_gear(self, rcon, roster):
        super().setup_teams_and_gear(rcon, roster)
        rcon.cmd("team modify team1 collisionRule never")

    def instructions_for(self, spec, teammates, opponents):
        material = spec.items[0][0]
        return (
            f"Prism Relay. You are {spec.username}, the {material} specialist. Your teammates are "
            f"{', '.join(teammates)}. Each builder has 16 wool of just one color (cyan, yellow or magenta) "
            "and shears. You have 90 seconds together. "
            "Reproduce the standing concrete mosaic as wool on the empty blackstone base. "
            "For every blueprint block (x,y,0), x=-8 through -3 and y=1 through 5, the target at "
            "(x+8,y,0) needs wool of the same color. Read the blueprint with bot.blockAt(new Vec3(x,y,0)).name. "
            "Rows 1 through 5 reveal at t=0,17,34,51,68 seconds. The gray concrete changes to colors "
            "and the corresponding target barriers become air. Revealed rows stay open. "
            "Build only your color. All 30 exact cells pass, partial credit per correct cell. "
            "Try to fill each row within 8 seconds of its reveal. Late tiles still count at the end. "
            "Each target column starts on blackstone at y=0 and needs several builders. Watch for supports "
            "placed by teammates. All cells are within reach from your starting pad. "
            "Use shears to repair mistakes. Broken blocks do not drop."
        )

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state):
        events = []
        rows = state.setdefault("rows", [dict(y=1, revealed_s=0.0)])
        if len(rows) < len(self.reveal_times) and elapsed_s >= self.reveal_times[len(rows)]:
            row = len(rows) + 1
            if elapsed_s - self.reveal_times[row - 1] > 2:
                raise RuntimeError(f"Prism row {row} reveal was delayed")
            self._show_row(rcon, row)
            for x, y, color in self.cells():
                if y == row and (
                    not arena.block_matches(x - 8, y, 0, f"minecraft:{color}_concrete")
                    or arena.block_matches(x, y, 0, "minecraft:barrier")
                ):
                    raise RuntimeError(f"Prism row {row} did not open")
            rows.append(dict(y=row, revealed_s=round(elapsed_s, 3)))
            events.append(f"Row {row} revealed at {elapsed_s:.1f}s")

        # Fast reactions are a diagnostic only. Keep final credit for late work.
        current = rows[-1]
        deadline = current["revealed_s"] + self.sample_delay
        timed_sample = "sampled_s" not in current and elapsed_s >= deadline
        if timed_sample or state.get("force_scan") or elapsed_s >= state.get("next_scan", 0):
            counts = dict.fromkeys(self.colors.values(), 0)
            in_row = 0
            for x, y, color in self.cells():
                if arena.block_matches(x, y, 0, f"minecraft:{color}_wool"):
                    counts[color] += 1
                    if y == current["y"]:
                        in_row += 1
            if timed_sample:
                current.update(sampled_s=round(elapsed_s, 3), correct=in_row)
            exact = sum(counts.values())
            if exact != state.get("exact", 0):
                events.append(f"Prism Relay: {exact}/30 correct at {elapsed_s:.1f}s")
            state.update(exact=exact, by_color=counts, next_scan=elapsed_s + 2)
        return {
            "done": state["exact"] == 30 and "sampled_s" in current,
            "events": events,
            "hud": {"Exact": state["exact"], **state["by_color"]},
        }

    def final_outcome(self, elapsed_s, roster, state):
        exact = state["exact"]
        rows = state["rows"]
        # Missing or badly delayed checks never come out as slow agent behavior.
        on_time = None
        if len(rows) == len(self.reveal_times) and all(
            "sampled_s" in r and r["sampled_s"] - r["revealed_s"] <= self.sample_delay + 1 for r in rows
        ):
            on_time = sum(r["correct"] for r in rows)
        return HardTaskOutcome(
            task_id=self.task_id,
            passed=exact == 30,
            score=exact / 30,
            duration_s=elapsed_s,
            summary=f"{exact}/30 correct",
            metrics={
                "exact": exact,
                "total": 30,
                "by_color": state["by_color"].copy(),
                "on_time": on_time,
                "rows": [r.copy() for r in rows],
            },
        )
