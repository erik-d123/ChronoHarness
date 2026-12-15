"""Render two slide-sized evidence clips from archived Minecraft observations."""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

from scripts.build_handoff_demo import ROOT, build_pairs
from scripts.render_opening_replay import BLUE, ISLANDS, MUTED, PAPER, RED, SIZE, encode, font, write

GREEN = "#086a59"


def rows(name):
    return [json.loads(line) for line in (ROOT / "results" / name).read_text().splitlines()]


def canvas(title, subtitle):
    im = Image.new("RGB", SIZE, PAPER)
    draw = ImageDraw.Draw(im)
    write(draw, (48, 29), title, 44, bold=True)
    write(draw, (50, 98), subtitle, 26, MUTED)
    return im, draw


def wrapped(draw, text, size, width, bold=True):
    lines = [""]
    for word in text.split():
        candidate = (lines[-1] + " " + word).strip()
        if lines[-1] and draw.textlength(candidate, font=font(size, bold)) > width:
            lines.append(word)
        else:
            lines[-1] = candidate
    return "\n".join(lines)


def handoff(pair, t):
    worlds = pair["worlds"]
    channel = "json_plan" if t < 7 else "map_clock"
    reveal = 3 <= t < 7 or t >= 9.5
    title = "Two worlds, one saved plan" if channel == "json_plan" else "Keep the newest report at each station"
    im, draw = canvas(title, "Scout handoff  /  Recorded physical levers in a matched pair")
    for i, world in enumerate(worlds):
        left = 52 + i * 612
        draw.rounded_rectangle((left, 174, left + 560, 492), 12, "#e6ede7")
        write(draw, (left + 24, 191), f"Recorded scene {world['scene']}", 25, MUTED)
        for j, (station, color) in enumerate(zip(("WEST", "EAST"), world["final"], strict=True)):
            x = left + 25 + j * 260
            write(draw, (x, 249), station, 21, bold=True)
            draw.rounded_rectangle((x, 293, x + 46, 339), 5, fill=RED if color == "RED" else BLUE)
            write(draw, (x + 60, 293), color.title(), 31, bold=True)
        write(draw, (left + 24, 379), "Required lever   " + world["target"], 27, bold=True)
        if reveal:
            action = world["choices"][channel]["lever"]
            correct = action == world["target"]
            write(draw, (left + 24, 433), "Pulled   " + action + ("   ✓" if correct else "   ×"), 28,
                  GREEN if correct else RED, True)
    if channel == "json_plan":
        line = "An old WEST report arrived last. Both new operators saw identical JSON."
    else:
        line = "With capture order retained, the two operators selected different levers."
    write(draw, (52, 546), wrapped(draw, line, 29, 1160), 29, bold=True)
    write(draw, (52, 662), f"Telemetry replay   ·   {pair['team']}   ·   Authored operator and physical world records", 19, MUTED)
    return im


def notebook(game, t):
    start = game["clock_origin_ms"]
    entries = [e for e in game["plan_traces"]["blue"] if e["kind"] == "write"]
    assert game["plan_side"] == "blue" and len(entries) == 2
    clock = min(96, 86 + t)
    im, draw = canvas("Two teammates proposed the same bridge", "Open BedWars  /  Optional notebook, game 3")
    draw.rounded_rectangle((49, 170, 732, 520), 12, "#e6ede7")
    write(draw, (71, 187), f"{clock:05.2f} s", 29, bold=True)
    scale = 16
    def screen(x, z):
        return (113 + x * scale, 370 + z * scale)
    for (x0, x1, z), fill in zip(ISLANDS, ("#dbb9ae", "#c8c6a4", "#aec9d6")):
        draw.rectangle((*screen(x0 - .5, -z - .5), *screen(x1 + .5, z + .5)), fill)
    draw.line((*screen(-1, 0), *screen(36, 0)), fill="#798a82", width=2)
    for label, x in [("Red", 2), ("Center", 15), ("Blue", 28)]:
        write(draw, screen(x, 5.8), label, 21, MUTED)
    sample = max((p for p in game["positions"] if p["elapsed_s"] <= clock), key=lambda p: p["elapsed_s"])
    for name, (pos, _) in sample["players"].items():
        if pos is None:
            continue
        x, y = screen(pos["x"], pos["z"])
        if 60 <= x <= 720 and 260 <= y <= 458:
            draw.ellipse((x - 9, y - 9, x + 9, y + 9), fill=BLUE if name.startswith("blue") else RED, outline=PAPER, width=2)
    write(draw, (765, 181), "Blue team notebook", 27, GREEN, True)
    for i, e in enumerate(entries):
        at = (e["ms"] - start) / 1000
        if at <= clock:
            write(draw, (766, 247 + i * 148), f"{at:.2f} s    {e['actor'].replace('_', ' ').title()}", 23, MUTED)
            write(draw, (766, 286 + i * 148), wrapped(draw, e["value"], 23, 465), 23, bold=True)
    caption = "Blue 1 and Blue 2 each published a route along z=0." if clock >= 93 else "The line marks z=0. Circles show the latest recorded player positions."
    if t >= 11:
        caption = "Neither entry reached another bot through the notebook before the deadline."
    write(draw, (52, 551), wrapped(draw, caption, 29, 1150), 29, bold=True)
    write(draw, (52, 662), "Telemetry replay   ·   Starting terrain and sampled X/Z positions   ·   Bridge edits omitted", 19, MUTED)
    return im


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    pair = build_pairs(rows("exp14_team_transfer.jsonl"))[0]
    game = next(r for r in rows("exp16_open_plan.jsonl") if r["study_index"] == 2)
    encode(args.out / "Scout handoff - telemetry.mp4", lambda t: handoff(pair, t), seconds=14, crf=20)
    encode(args.out / "BedWars notebook - telemetry.mp4", lambda t: notebook(game, t), seconds=14, crf=20)


if __name__ == "__main__":
    main()
