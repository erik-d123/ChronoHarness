"""Run known-answer controls in an isolated temporary Java server, without model calls."""

import argparse
import time
from pathlib import Path

from chronoharness.mc import ArenaManager
from embodied.hard_tasks import get_hard_tasks
from embodied.bridge import BotServerClient
from embodied.signal_relay import minecraft


def check_vault(rcon, arena, vault):
    vault.setup_world(rcon, arena)
    state = {}
    vault._run_exam(rcon, arena, state)
    assert not state["doors_open"], state

    def place(x, z, block="redstone_wire"):
        rcon.cmd(f"setblock {x} 0 {z} minecraft:{block}")

    for z in (-12, -4):
        place(5, z - 1)
        if z == -4:
            place(5, z + 1)
        for x in range(5, 10):
            place(x, z)
    for z in (3, 11, 13):
        place(6, z, "smooth_stone")
        place(5, z)
        if z == 3:
            place(7, z, "redstone_wall_torch[facing=east]")
        else:
            rcon.cmd(f"setblock 6 1 {z} minecraft:redstone_torch")
    for x in range(7, 10):
        place(x, 4)
    place(6, 12, "smooth_stone")
    rcon.cmd("setblock 6 1 12 minecraft:redstone_wire")
    place(7, 12, "redstone_wall_torch[facing=east]")
    place(8, 12)
    place(9, 12)
    time.sleep(0.8)
    print(vault._run_exam(rcon, arena, state), flush=True)
    return state["doors_open"] == [0, 1, 2, 3]


def check_market(args, rcon, arena, market):
    market.setup_world(rcon, arena)
    assert arena.block_matches(4, 0, -5, "minecraft:wheat[age=7]")
    assert arena.block_matches(11, 0, 5, "minecraft:beetroots[age=3]")
    bridge = BotServerClient(port=args.bridge_port)
    roster, scripts = market.build_roster(["Test1", "Test2", "Test3"])
    try:
        bridge.start()
        bridge.req(
            "/spawn",
            {
                "reset_teams": True,
                "port": args.mc_port,
                "bots": [{"id": s.bot_id, "username": s.username, "team": s.team} for s in roster],
            },
            timeout=45,
        )
        market.setup_teams_and_gear(rcon, roster)
        state = {}

        def poll(t):
            obs = {s.bot_id: bridge.req(f"/state/{s.bot_id}") for s in roster}
            result = market.on_poll(rcon, arena, t, obs, roster, state)
            if result["events"]:
                print(result["events"], flush=True)
            return obs

        rcon.cmd("give Test1 minecraft:wheat 4")
        time.sleep(0.5)
        poll(0)
        assert not state["coins"]["red"]
        rcon.cmd("tp Test1 19.5 0 -5.5")
        time.sleep(0.5)
        poll(1)
        poll(2)
        assert state["coins"]["red"] == 12, state
        for config in scripts:
            bridge.req("/scripted_defender/" + config["id"], config)
        start = time.monotonic()
        while time.monotonic() - start < 113:
            time.sleep(1)
            obs = poll(time.monotonic() - start)
            if state["coins"]["blue"] >= 144:
                break
        print(
            "Blue deliveries",
            state,
            [(k, o["pos"], o["inventory"], o["last_error"]) for k, o in obs.items() if k.startswith("farm")],
            flush=True,
        )
        assert state["coins"]["blue"] == 144
    finally:
        bridge.stop()


def check_respawn(args, rcon, arena, siege):
    """Observe a real client through a controlled referee death-count transition."""
    bridge = BotServerClient(port=args.bridge_port)
    roster, _ = siege.build_roster(["TestRespawn"])
    player = roster[0]
    try:
        bridge.start()
        bridge.req(
            "/spawn",
            {"port": args.mc_port, "bots": [{"id": player.bot_id, "username": player.username, "team": player.team}]},
        )
        siege.setup_teams_and_gear(rcon, roster)
        state = {"prev_deaths": {player.bot_id: 0}}
        for t, expected in [(1, 3), (4.9, 3), (5.1, 0)]:
            siege.on_poll(rcon, arena, t, {player.bot_id: {"deaths": 1}}, roster, state)
            time.sleep(0.45)
            obs = bridge.req(f"/state/{player.bot_id}")
            assert obs["gamemode"] == expected, (t, obs["gamemode"])
        assert obs["pos"]["y"] < 2 and not state["pending_respawn"]
        assert arena.block_matches(3, 18, 0, "minecraft:air")
        print("Respawn control passed. Spectator during hold, then survival on deck.")
    finally:
        bridge.stop()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--java", default="java")
    p.add_argument("--server-jar", type=Path, required=True)
    p.add_argument("--mc-port", type=int, default=25665)
    p.add_argument("--rcon-port", type=int, default=25675)
    p.add_argument("--bridge-port", type=int, default=3199)
    args = p.parse_args()
    tasks = get_hard_tasks()
    with minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java, grass_world=True) as rcon:
        rcon.setup_world_rules()
        arena = ArenaManager(rcon)
        wired = check_vault(rcon, arena, tasks["redstone_vault"])
        check_market(args, rcon, arena, tasks["harvest_market"])
        demolition = tasks["demolition_order"]
        demolition.setup_world(rcon, arena)
        state = {}
        demolition.on_poll(rcon, arena, 0, {}, [], state)
        assert not state["wall_destroyed"] and state["villagers_alive"] == 4
        rcon.cmd("fill 20 0 -6 21 4 6 air")
        state["force_scan"] = True
        demolition.on_poll(rcon, arena, 1, {}, [], state)
        assert demolition.final_outcome(1, [], state).score == 0
        siege = tasks["hardcore_cannon_siege"]
        siege.setup_world(rcon, arena)
        assert arena.count_intact(siege._core)[0] == 108
        assert arena.count_intact(siege._deck_floor)[0] == 30
        check_respawn(args, rcon, arena, siege)
        assert wired
        print("All four arena controls passed.")


if __name__ == "__main__":
    main()
