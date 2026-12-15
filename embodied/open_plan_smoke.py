"""Exercise production bridge notebook publication, peer delivery and the chat-only condition."""

import argparse
import json
from pathlib import Path

from embodied.bridge import BotServerClient


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game-port", type=int, default=25565)
    p.add_argument("--bridge-port", type=int, default=32642)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    bridge = BotServerClient(port=args.bridge_port)
    actors = [("red_1", "PlanScout", "red", True), ("red_2", "PlanReader", "red", True),
              ("blue_1", "ChatOnly", "blue", False)]
    try:
        bridge.start()
        bridge.req("/spawn", {"port": args.game_port, "bots": [
            {"id": name, "username": user, "team": side, "enable_plan": flag, "track_plan": True}
            for name, user, side, flag in actors]}, timeout=40)
        tests = [
            ("red_1", 'return teamPlan.put("rendezvous", {x:17, z:0});', "true"),
            ("red_2", "return teamPlan.read();", '{"rendezvous":{"x":17,"z":0}}'),
            ("red_2", "const local=teamPlan.read(); local.rendezvous.x=99; return teamPlan.read().rendezvous.x;", "17"),
            ("blue_1", "return typeof teamPlan;", "undefined"),
            ("blue_1", 'bot.chat("Ready for the match"); return "sent";', "sent"),
        ]
        observed = []
        for actor, source, expected in tests:
            reply = bridge.req(f"/policy/{actor}", {"code": source, "tick_hz": 10})
            if reply.get("ok") is not True or reply["result"] != expected:
                raise ValueError(f"Bridge check failed for {actor} with {reply}")
            observed.append({"actor": actor, "program": source, "result": reply["result"]})
        traces = {side: bridge.req(f"/team/{side}/plan_trace")["events"] for side in ("red", "blue")}
        if [e["kind"] for e in traces["red"]] != ["write", "read", "read", "read"]:
            raise ValueError("Incorrect peer history")
        if any(e.get("versions") != [1] for e in traces["red"][1:]) or [e["kind"] for e in traces["blue"]] != ["chat"]:
            raise ValueError("Recorded publications or chat disagree with the known actions")
        args.out.write_text(json.dumps({"probes": observed, "events": traces}, indent=2) + "\n")
    finally:
        bridge.stop()


if __name__ == "__main__":
    main()
