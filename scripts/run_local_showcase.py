#!/usr/bin/env python3
"""Run live ChronoHarness matches on a local Minecraft 1.21.4 server for Spectator recording / timelapse."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from chronoharness.mc import ArenaManager, MinecraftRcon, RconConfig  # noqa: E402
from embodied.hard_tasks import get_hard_tasks  # noqa: E402
from embodied.bridge import BotServerClient  # noqa: E402
from embodied.matrix_design import MATRIX_HARNESSES  # noqa: E402
from embodied.matrix_runner import run_matrix_match  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run live local Minecraft showcase match for recording/timelapse.")
    parser.add_argument("--task", required=True, choices=sorted(get_hard_tasks().keys()))
    parser.add_argument("--model", required=True, help="Model ID (e.g. gemini-3.8-flash, openai/gpt-6.2-sol)")
    parser.add_argument("--harness", required=True, choices=list(MATRIX_HARNESSES))
    parser.add_argument("--spectator", default="", help="Your Minecraft username to auto-TP into cinematic spectator view")
    parser.add_argument("--countdown", type=int, default=5, help="Seconds to wait after arena setup before bots start")
    parser.add_argument(
        "--effort", default="low", help="Reasoning effort, same for every model (as in the v2 matrix); 'auto' = model default"
    )
    parser.add_argument(
        "--max-tokens", type=int, default=None, help="Optional per-call output cap; default none (v2 matrix used 8192)"
    )
    parser.add_argument("--port", type=int, default=25565)
    parser.add_argument("--rcon-port", type=int, default=25575)
    parser.add_argument("--record-wid", type=int, default=0, help="macOS CGWindowID to timelapse-capture via screencapture -x -l")
    parser.add_argument("--record-out", default="", help="Output .mp4 path for compiled timelapse (also writes .gif)")
    parser.add_argument("--capture-fps", type=float, default=3.0, help="Capture frames per second during match")
    parser.add_argument("--target-duration", type=float, default=15.0, help="Target timelapse playback duration in seconds")
    parser.add_argument("--out", default="results/local_showcase.jsonl")
    args = parser.parse_args()

    task = get_hard_tasks()[args.task]
    rcon = MinecraftRcon(RconConfig(port=args.rcon_port))
    rcon.connect()
    rcon.setup_world_rules()
    arena_mgr = ArenaManager(rcon)
    stop_cap = threading.Event()
    frames_dir: Path | None = None
    cap_thread: threading.Thread | None = None
    frame_count = [0]

    if args.record_wid and args.record_out:
        frames_dir = Path(tempfile.mkdtemp(prefix="mc_tl_"))
        interval = 1.0 / max(1.0, args.capture_fps)

        def _capture_loop() -> None:
            idx = 0
            while not stop_cap.is_set():
                t_start = time.monotonic()
                out_png = frames_dir / f"f_{idx:05d}.png"
                try:
                    subprocess.run(
                        ["screencapture", "-x", "-l", str(args.record_wid), str(out_png)],
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    idx += 1
                    frame_count[0] = idx
                except Exception:
                    time.sleep(0.2)
                rem = interval - (time.monotonic() - t_start)
                if rem > 0:
                    stop_cap.wait(rem)

        cap_thread = threading.Thread(target=_capture_loop, daemon=True)
        cap_thread.start()

    bot_client = BotServerClient(port=3099)
    try:
        bot_client.start()
        rec = run_matrix_match(
            task=task,
            model=args.model,
            harness=args.harness,
            rcon=rcon,
            arena_mgr=arena_mgr,
            bot_client=bot_client,
            bots_per_team=3,
            effort=args.effort,
            game_port=args.port,
            max_tokens=args.max_tokens,
            spectator=args.spectator,
            countdown=args.countdown,
            record_transcript=True,
        )
        out_path = PROJECT_DIR / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"\nDONE: {rec['summary']} | cost=${rec['cost_usd']:.3f} | saved -> {out_path}", flush=True)
    finally:
        if cap_thread is not None:
            time.sleep(0.8)
            stop_cap.set()
            cap_thread.join(timeout=5.0)
        bot_client.stop()
        rcon.close()

    if frames_dir is not None and frame_count[0] >= 10:
        mp4_path = Path(args.record_out)
        mp4_path.parent.mkdir(parents=True, exist_ok=True)
        gif_path = mp4_path.with_suffix(".gif")
        n_frames = frame_count[0]
        play_fps = max(8.0, min(30.0, n_frames / max(5.0, args.target_duration)))
        # Crop macOS window shadow & titlebar (top 6.5%, left/right 2.2%, bottom 4.2%) -> crisp 1280x720 full-bleed!
        vf_crop = "crop=iw*0.956:ih*0.892:iw*0.022:ih*0.066,scale=1280:720:flags=lanczos"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-y", "-framerate", f"{play_fps:.2f}",
                "-i", str(frames_dir / "f_%05d.png"),
                "-vf", vf_crop,
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart",
                str(mp4_path),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Also build a lightweight 10-fps 720p looping GIF preview for instant Google Slides playback!
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-y", "-i", str(mp4_path),
                "-vf", "fps=10,scale=760:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer",
                str(gif_path),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        print(
            f"TIMELAPSE SAVED: {mp4_path.name} ({mp4_path.stat().st_size // 1024} KB) + {gif_path.name} ({gif_path.stat().st_size // 1024} KB) from {n_frames} frames @ {play_fps:.1f} fps",
            flush=True,
        )
        shutil.rmtree(frames_dir, ignore_errors=True)
    elif frames_dir is not None:
        shutil.rmtree(frames_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
