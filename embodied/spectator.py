"""What a human watching the match sees: camera placement, sidebar HUD and macOS screen recording."""

from __future__ import annotations

import signal
import subprocess
import time
from pathlib import Path

from chronoharness.mc import MinecraftRcon

Camera = tuple[float, float, float, float, float]  # x, y, z, yaw, pitch


def place_camera(rcon: MinecraftRcon, player: str, camera: Camera) -> None:
    x, y, z, yaw, pitch = camera
    rcon.cmd(f"gamemode spectator {player}")
    rcon.cmd(f"tp {player} {x} {y} {z} {yaw} {pitch}")


def update_hud(rcon: MinecraftRcon, title: str, elapsed_s: float, limit_s: float, values: dict[str, int | float]) -> None:
    rcon.cmd("scoreboard objectives remove hud")
    rcon.cmd(f'scoreboard objectives add hud dummy "{title[:32]}"')
    rcon.cmd("scoreboard objectives setdisplay sidebar hud")
    rcon.cmd(f"scoreboard players set TimeLeft_s hud {max(0, int(round(limit_s - elapsed_s)))}")
    for k, v in values.items():
        if k not in ("TimeLeft", "TimeLeft_s") and isinstance(v, (int, float)) and not isinstance(v, bool):
            rcon.cmd(f"scoreboard players set {k[:16]} hud {int(round(v))}")


def _minecraft_window_id() -> str | None:
    swift_code = (
        'import CoreGraphics\n'
        'let info = CGWindowListCopyWindowInfo(.optionAll, kCGNullWindowID) as? [[String: Any]] ?? []\n'
        'for w in info {\n'
        '  let name = (w["kCGWindowName"] as? String) ?? ""\n'
        '  let b = w["kCGWindowBounds"] as? [String: Any] ?? [:]\n'
        '  let width = (b["Width"] as? Double) ?? 0\n'
        '  if name.lowercased().contains("minecraft") && !name.lowercased().contains("launcher") && width > 400 {\n'
        '    print(w["kCGWindowNumber"] ?? 0)\n'
        '    break\n'
        '  }\n'
        '}\n'
    )
    res = subprocess.run(["swift", "-e", swift_code], capture_output=True, text=True, check=False)
    wid = res.stdout.strip().splitlines()[0] if res.stdout.strip() else None
    return wid if (wid and wid.isdigit()) else None


class Recording:
    """Capture only the Minecraft client window until `stop`."""

    def __init__(self, record_dir: Path, stem: str) -> None:
        record_dir.mkdir(parents=True, exist_ok=True)
        self._mov = record_dir / f"{stem}.mov"
        self._mp4 = record_dir / f"{stem}.mp4"
        wid = _minecraft_window_id()
        if not wid:
            raise RuntimeError("No Minecraft client window found. Open the game before recording.")
        cmd = ["screencapture", "-v", "-x", "-l", wid, str(self._mov)]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)

    def stop(self) -> Path | None:
        """End the capture and return the mp4 path, or None when no video was produced."""
        time.sleep(1.5)
        # screencapture finalizes the file on SIGINT
        self._proc.send_signal(signal.SIGINT)
        try:
            self._proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self._proc.terminate()
        if not self._mov.exists() or self._mov.stat().st_size <= 1000:
            return None
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(self._mov), "-vcodec", "libx264", "-crf", "23", "-pix_fmt", "yuv420p", str(self._mp4)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if not self._mp4.exists() or self._mp4.stat().st_size <= 1000:
            return None
        self._mov.unlink(missing_ok=True)
        return self._mp4
