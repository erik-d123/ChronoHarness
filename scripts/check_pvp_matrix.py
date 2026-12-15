"""Run brief, no-API PvP integration checks on a disposable Minecraft server."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from chronoharness.harness.llm_client import LLMResponse
from chronoharness.mc import ArenaManager
from embodied.bridge import BotServerClient
from embodied.matrix_runner import run_matrix_match
from embodied.pvp_arenas import MiniBedWarsArena, TntCannonDuelArena
from embodied.signal_relay import minecraft


class IdleModel:
    def __init__(self, **kwargs):
        pass

    def chat(self, system, messages, timeout_s):
        code = "log('idle')"
        if "board.snapshot" in system:
            code += "; board.setRole('idle','control')"
        if "runtime.setTick" in system:
            code += "; runtime.setTick(() => { memory.live = true })"
        return LLMResponse(f"```js\n{code}\n```", 0, 0, 0, 0, "stop")


def check(jar, java):
    port = 25940
    with minecraft(port, 25941, jar, java, grass_world=True) as rcon:
        rcon.setup_world_rules()
        arena = ArenaManager(rcon)
        bridge = BotServerClient(port=3490)
        try:
            bridge.start()
            with patch("embodied.matrix_runner.UnifiedLLMClient", IdleModel):
                for task, red, blue in [
                    (MiniBedWarsArena(), "L0_bare", "L5_guided"),
                    (TntCannonDuelArena(), "L3_skills", "L0_bare"),
                ]:
                    task.time_limit_s = 3.5
                    record = run_matrix_match(
                        task,
                        "IdleModel",
                        red,
                        rcon,
                        arena,
                        bridge,
                        game_port=port,
                        max_requests=2,
                        replan_interval_s=0.3,
                        blue_harness=blue,
                        record_transcript=True,
                    )
                    print(
                        json.dumps(
                            {
                                k: record[k]
                                for k in (
                                    "task_id",
                                    "metrics",
                                    "telemetry",
                                    "llm_calls",
                                    "js_ok",
                                    "js_err",
                                    "channel_errors",
                                    "worker_errors",
                                )
                            }
                        )
                    )
                    assert record["llm_calls"] == record["js_ok"] == 12
                    assert record["score"] == 0.5 and not record["passed"]
                    assert not any(
                        record[k]
                        for k in (
                            "bridge_errors",
                            "observation_errors",
                            "channel_errors",
                            "worker_errors",
                            "unfinished_workers",
                        )
                    )
                    assert (
                        record["metrics"]["winner"] == "draw"
                        and record["metrics"]["score_red"] == record["metrics"]["score_blue"] == 0
                    )
                    if isinstance(task, MiniBedWarsArena):
                        assert record["metrics"]["red_bed_intact"] and record["metrics"]["blue_bed_intact"]
                    for team, harness in (("red", red), ("blue", blue)):
                        t = record["telemetry"]["by_team"][team]
                        assert t["inference_windows"] == 6
                        assert t["board_roles_set"] == (0 if harness == "L0_bare" else 3)
                        assert t["used_set_tick_bots"] == (3 if harness == "L5_guided" else 0)
                        for i in range(1, 4):
                            turns = record["transcripts"][f"{team}_{i}"]
                            assert all(f"on TEAM {team.upper()}" in turn["observation"] for turn in turns)
                            assert ("team_board" in turns[0]["observation"]) == (harness != "L0_bare")
                            assert ("execution_digest" in turns[1]["observation"]) == (harness == "L5_guided")
        finally:
            bridge.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", default="java")
    parser.add_argument("--jar", type=Path, default=Path("mc_data/minecraft_server.1.21.4.jar"))
    args = parser.parse_args()
    check(args.jar, args.java)
