"""Draw the first archived policy-only matchup twice, with the head start reversed.

The palette, text and encoding helpers are shared by the rendered clips.
"""

from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
import subprocess

from PIL import Image, ImageDraw, ImageFont
from matplotlib import font_manager


RED, BLUE = "#b14531", "#356780"
INK, MUTED = "#1b302f", "#465d5b"
PAPER, MAP = "#fbfaf6", "#edf3ef"
PIXELS = 13
MAP_X = 87
PANEL_Y = (111, 292)
WIDTH, HEIGHT = 675, 492
OPENING = ["H2", "exp4_bedwars_2x2:1", "exp4_bedwars_2x2:3", 0]
# first x, last x and half-width in z of the red, center and blue BedWars islands
ISLANDS = ((0, 8, 4), (15, 19, 3), (26, 34, 4))
SIZE = (1280, 720)
FPS = 15


@lru_cache
def font(size: int, bold: bool = False):
    family = font_manager.FontProperties(family="DejaVu Sans", weight="bold" if bold else "normal")
    return ImageFont.truetype(font_manager.findfont(family), size=size)


def write(draw, xy, words, size, color=INK, bold=False):
    draw.multiline_text(xy, words, font=font(size, bold), fill=color, spacing=7)


def encode(path, render, seconds, crf):
    """Pipe render(t) frames into an H.264 file. ffmpeg will not overwrite an existing one."""
    cmd = ["ffmpeg", "-loglevel", "error", "-n", "-f", "rawvideo", "-pixel_format", "rgb24",
           "-video_size", f"{SIZE[0]}x{SIZE[1]}", "-framerate", str(FPS), "-i", "-", "-an", "-c:v", "libx264",
           "-threads", "2", "-preset", "fast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
        for frame in range(seconds * FPS):
            encoder.stdin.write(render(frame / FPS).tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError(f"Video encode failed for {path.name}")


TITLE, HEAD, LABEL, SMALL = font(27, True), font(18, True), font(15), font(13)
NUMBER = font(10, True)


def map_point(x, z, top):
    return (MAP_X + (x + 1.5) * PIXELS, top + (z + 4.9) * PIXELS)


def terrain(draw, top, hud):
    draw.rounded_rectangle((28, top - 7, WIDTH - 26, top + 134), 10, fill=MAP)
    for a, b, extent in ISLANDS:
        p0, p1 = map_point(a, -extent, top), map_point(b + 1, extent + 1, top)
        draw.rectangle((*p0, *p1), fill="#d7dfd7", outline="#a5b5ad", width=2)
    for x, color, bed in ((2, RED, "RedBed"), (32, BLUE, "BlueBed")):
        px, py = map_point(x + 0.5, 0.5, top)
        box = (px - 6, py - 6, px + 6, py + 6)
        draw.rectangle(box, fill="white", outline=color, width=2)
        if not hud[bed]:
            draw.line((px - 6, py - 6, px + 6, py + 6), fill=color, width=2)
            draw.line((px - 6, py + 6, px + 6, py - 6), fill=color, width=2)


def render_frame(rows, times, sec):
    im = Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    d = ImageDraw.Draw(im)
    d.text((28, 16), "Same programs, reversed head start", font=TITLE, fill=INK)
    d.text((29, 55), "BedWars    /    Recorded player positions", font=LABEL, fill=MUTED)
    d.text((WIDTH - 29, 54), f"{sec:04.1f} s", font=HEAD, fill=INK, anchor="ra")
    for y, lead in zip(PANEL_Y, ("red", "blue")):
        row = rows[lead]
        i = max(0, bisect_right(times[lead], sec) - 1)
        sample = row["positions"][i]
        color = RED if lead == "red" else BLUE
        lag_side = "blue" if lead == "red" else "red"
        release = min(v["requested_s"] for k, v in row["installs"].items() if k.startswith(lag_side))
        state = "Both teams released" if sec >= release else f"{lag_side.capitalize()} waiting"
        d.text((29, y - 33), f"{lead.capitalize()} released first", font=HEAD, fill=color)
        d.text((WIDTH - 29, y - 31), state, font=LABEL, fill=MUTED, anchor="ra")
        terrain(d, y, sample["hud"])
        for bid, (p, deaths) in sample["players"].items():
            if not p or not (6 <= p["y"] < 25 and -3 <= p["x"] <= 38 and abs(p["z"]) <= 5.1):
                continue
            side, n = bid.split("_")
            team_color = RED if side == "red" else BLUE
            trail = []
            for prev in row["positions"][max(0, i - 6) : i + 1]:
                old, old_deaths = prev["players"][bid]
                if (
                    not old
                    or old_deaths != deaths
                    or not (6 <= old["y"] < 25 and -3 <= old["x"] <= 38 and abs(old["z"]) <= 5.1)
                ):
                    trail = []
                    continue
                trail.append(map_point(old["x"], old["z"], y))
            if len(trail) > 1:
                d.line(trail, fill=team_color, width=3)
            px, py = map_point(p["x"], p["z"], y)
            d.ellipse((px - 8, py - 8, px + 8, py + 8), fill=team_color, outline="white", width=1)
            d.text((px, py), n, font=NUMBER, fill="white", anchor="mm")
    d.text((29, 454), "Circles = bots     Squares = beds     Paths show the last 3 seconds", fill=INK, font=SMALL)
    d.text((29, 475), "Opening terrain shown. Bots outside the playing area are hidden.", fill=MUTED, font=SMALL)
    return im

