"""Solo dispatch on a flat freight platform with two competing orders per train."""

from __future__ import annotations

from .hard_tasks import HardBenchmarkTask, HardTaskOutcome, _rcon_entity_count
from .new_tasks import SCENE, _landscape, _team1_roster


class FreightSwitch(HardBenchmarkTask):
    task_id = "freight_switch"
    title = "Freight Switch"
    camera_angle = (0.5, 24.0, -26.5, 0.0, 40.0)
    time_limit_s = 85.0
    pass_at = 32
    samples = tuple(range(20, 84, 7))
    bays = {-18: "orange", -6: "lime", 6: "cyan", 18: "magenta"}
    # (express bay x, local bay x). A late departure can make a full crossing
    # infeasible, while the regular order near the previous bay still pays.
    orders = (
        (-18, 6),
        (18, -6),
        (6, -18),
        (-18, 18),
        (-6, 6),
        (6, -18),
        (18, -6),
        (-18, 6),
        (-6, 18),
        (18, -18),
    )
    markers = {5: "diamond_block", 3: "gold_block", 0: "gray_concrete"}
    lever = "minecraft:lever[face=floor,facing=south,powered=false]"

    def build_roster(self, llm_usernames):
        if len(llm_usernames) != 1:
            raise ValueError("Freight Switch requires one courier")
        return _team1_roster(llm_usernames, [(0.5, 0, 0.5)], []), []

    def setup_teams_and_gear(self, rcon, roster):
        super().setup_teams_and_gear(rcon, roster)
        rcon.cmd(f"gamemode adventure {roster[0].username}")

    def instructions_for(self, spec, teammates, opponents):
        return (
            "Freight Switch. Solo courier, adventure mode, 85s. Earn at least 32 of 50 credits. "
            "At t=20,27,34,41,48,55,62,69,76,83 seconds the train departs. "
            "At each departure exactly ONE lever must be ON and your feet within 4 blocks of it. "
            "All levers reset OFF and new orders appear after each check. "
            "Four bays at x=-18,-6,6,18. Read live bot.blockAt(new Vec3(x,3,4)).name for current payout: "
            "diamond_block=5, gold_block=3, gray_concrete=0. (x,1,4) previews next payout. "
            "The track is flat. Travel along z=0 at y=0 to x, then turn the floor lever (x,0,2) ON "
            "with await bot.activateBlock(block) if block.getProperties().powered is false. "
            "Stay nearby until the orders change. A full crossing takes nearly seven seconds. "
            "Pick a reachable bay. Never rely only on the initial observation."
        )

    def payout(self, index, x):
        if index >= len(self.orders):
            return 0
        express, local = self.orders[index]
        return 5 if x == express else 3 if x == local else 0

    def displays(self, index):
        for x in self.bays:
            for y, order in ((3, index), (1, index + 1)):
                yield x, y, "minecraft:" + self.markers[self.payout(order, x)]

    def prepare(self, rcon, index):
        for x in self.bays:
            rcon.cmd(f"setblock {x} 0 2 {self.lever}")
        for x, y, marker in self.displays(index):
            rcon.cmd(f"setblock {x} {y} 4 {marker}")

    def setup_world(self, rcon, arena):
        arena.clear_for_live_play()
        _landscape(rcon, *SCENE)
        for cmd in (
            "difficulty peaceful",
            "time set 6000",
            "setworldspawn 0 0 0",
            "fill -23 -1 -4 23 -1 8 minecraft:polished_deepslate",
            "fill -22 -1 -3 22 -1 7 minecraft:smooth_quartz",
            "fill -22 -1 -1 22 -1 1 minecraft:light_gray_concrete",
            "fill -22 -1 -3 22 -1 -3 minecraft:black_concrete",
        ):
            rcon.cmd(cmd)
        for x in range(-22, 23, 2):
            rcon.cmd(f"setblock {x} -1 -3 minecraft:yellow_concrete")
        for x, color in self.bays.items():
            # Flush floor markings keep the sprint lane free of obstacles.
            rcon.cmd(f"fill {x - 2} -1 -1 {x + 2} -1 6 minecraft:{color}_concrete")
            rcon.cmd(f"fill {x - 2} 0 4 {x + 2} 4 6 minecraft:{color}_concrete")
            rcon.cmd(f"fill {x - 1} 0 4 {x + 1} 4 4 minecraft:black_concrete")
            for side in (-2, 2):
                rcon.cmd(f"setblock {x + side} 4 4 minecraft:sea_lantern")
                rcon.cmd(f"setblock {x + side} 0 3 minecraft:barrel[facing=up]")
            rcon.cmd(f"setblock {x} -1 2 minecraft:redstone_lamp")
        self.prepare(rcon, 0)

    def read(self, rcon, arena, username, index):
        active = []
        for x in self.bays:
            if arena.block_matches(x, 0, 2, "minecraft:lever[powered=true]"):
                active.append(x)
            elif not arena.block_matches(x, 0, 2, "minecraft:lever[powered=false]"):
                raise RuntimeError("Missing freight lever")
        nearby = False
        if len(active) == 1:
            selector = f"@a[name={username},x={active[0] + 0.5},y=0,z=2.5,distance=..4]"
            count = _rcon_entity_count(rcon, selector)
            if count not in (0, 1):
                raise RuntimeError("Invalid courier proximity check")
            nearby = count == 1
        for x, y, marker in self.displays(index):
            if not arena.block_matches(x, y, 4, marker):
                raise RuntimeError("Wrong freight display")
        credits = self.payout(index, active[0]) if nearby else 0
        return dict(active=active, nearby=nearby, credits=credits)

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state):
        checks = state.setdefault("checks", [])
        i, events = len(checks), []
        if i < len(self.samples) and elapsed_s >= self.samples[i]:
            if elapsed_s - self.samples[i] > 2:
                raise RuntimeError("Late freight check")
            result = self.read(rcon, arena, roster[0].username, i)
            checks.append(dict(t=round(elapsed_s, 3), **result))
            self.prepare(rcon, i + 1)
            events.append(f"Train {i + 1}: {result['credits']} credits")
        total = sum(c["credits"] for c in checks)
        return dict(done=False, events=events, hud={"Departed": len(checks), "Credits": total})

    def final_outcome(self, elapsed_s, roster, state):
        checks = state.get("checks", [])
        if len(checks) != len(self.samples):
            raise RuntimeError("Incomplete freight game")
        total = sum(c["credits"] for c in checks)
        return HardTaskOutcome(
            task_id=self.task_id,
            passed=total >= self.pass_at,
            score=total / (5 * len(checks)),
            duration_s=elapsed_s,
            summary=f"{total}/50 credits",
            metrics={"credits": total, "checks": checks},
        )
