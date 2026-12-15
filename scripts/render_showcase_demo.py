"""Create the short narrated-in-class video from recorded positions and cue observations."""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

from embodied.signal_design import SAMPLING_CONDITIONS
from scripts.render_opening_replay import BLUE, INK, MUTED, OPENING, PAPER, RED, SIZE, encode, render_frame, write

LABELS = ("Block events", "5 Hz", "10 Hz", "20 Hz")


def opening(rows, times, t):
    im = Image.new("RGB", SIZE, PAPER)
    d = ImageDraw.Draw(im)
    write(d, (40, 30), "Can a head start change who wins?", 46, bold=True)
    write(d, (42, 100), "The same six Minecraft programs face each other twice.", 25, MUTED)
    clock = min(22, max(0, (t - 1.4) * 2))
    board = render_frame(rows, times, clock).crop((18, 76, 657, 441)).resize((825, 480), Image.Resampling.LANCZOS)
    im.paste(board, (24, 178))
    d.line((873, 190, 873, 627), fill="#c3d2c7", width=2)
    write(d, (910, 200), f"{clock:04.1f} s", 40, bold=True)
    write(d, (910, 271), "Game clock\nPositions at 2× speed", 20, MUTED)
    if clock < 12:
        write(d, (910, 390), "One team starts\n12 seconds earlier.", 24, bold=True)
    elif clock < 15.1:
        write(d, (910, 390), "Both teams now\nhave their programs.", 24, bold=True)
    elif clock < 21.9:
        write(d, (910, 390), "The early team broke\nthe other bed in\nboth games.", 23, bold=True)
    else:
        write(d, (910, 370), "Red won at 21.9 s.\n\nBlue won its game\nat the 120 s deadline.", 21, bold=True)
    write(d, (43, 669), "Recorded positions   ·   Policy-only match 1 vs. 3, first repeat   ·   Each circle is one bot", 18, MUTED)
    return im


def flashes(rows, t):
    im = Image.new("RGB", SIZE, PAPER)
    d = ImageDraw.Draw(im)
    write(d, (40, 30), "Can a 10 Hz controller see a 50 ms flash?", 42, bold=True)
    write(d, (42, 99), "One recorded trial. Four copies of the same Terra program.", 25, MUTED)
    clock = min(1050, max(0, (t - 1) * 100))
    color = rows[0]["cues"][0]
    color_ink = BLUE if color == "BLUE" else RED
    x0, x1 = 229, 1003

    def x(ms):
        return x0 + (x1 - x0) * ms / 1050

    for i, r in enumerate(rows):
        y = 202 + i * 80
        write(d, (42, y - 4), LABELS[i], 24, bold=True)
        d.rounded_rectangle((x0, y - 8, x1, y + 37), radius=3, fill="#e4ece5")
        on, off = [a[0] for a in r["client_transitions_ms"]]
        if clock >= on:
            d.rectangle((x(on), y-8, x(min(clock, off)), y+37), fill="#adcbdc" if color == "BLUE" else "#e6c0b5")
        trace = r["client_transitions_ms"] if r["condition"] == "live" else r["client_samples_ms"]
        for at, val in trace:
            if at <= clock:
                pos = x(at)
                d.ellipse((pos-5, y+9, pos+5, y+19), fill=color_ink if val == color else "#697b72")
        d.line((x(clock), y-8, x(clock), y+37), fill=INK, width=2)
        if clock >= 1050:
            write(d, (1021, y - 2), ("Correct" if r["correct"] else "Wrong") + " lever",
                  21, "#166b58" if r["correct"] else RED, True)
    write(d, (42, 535), "Time since arming    " + str(round(clock)) + " ms    /    10× slow motion", 19, MUTED)
    caption = "The flash lands between two 10 Hz reads." if clock < 1050 else "Across all 96 short flashes, 10 Hz saw 48 and pulled the right lever 69 times."
    write(d, (42, 589), caption, 26, bold=True)
    write(d, (42, 670), f"Recorded block events, sample times and server-confirmed lever state   ·   {rows[0]['trial_id']}", 17, MUTED)
    return im


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    if args.out.exists():
        cli.error("Choose a new output path")
    def read(name):
        return [json.loads(s) for s in Path("results", name).read_text().splitlines()]
    rows = {r["replay_assignment"][-1]: r for r in read("exp8_opening_replay.jsonl")
            if r["replay_assignment"][:4] == OPENING}
    times = {arm: [p["elapsed_s"] for p in r["positions"]] for arm, r in rows.items()}
    samples = read("exp12_signal_sampling.jsonl")
    # Use the same reproducible opening example as the interactive flash replay.
    selected = next(r for r in samples if r["condition"] == "poll10" and r["target_width_ms"] == 50
                    and not r["correct"] and all(o["signal"] != r["cues"][0] for o in r["policy_inputs"]))
    group = sorted([r for r in samples if r["trial_id"] == selected["trial_id"]], key=lambda r: SAMPLING_CONDITIONS.index(r["condition"]))
    if not group[0]["correct"]:
        raise ValueError("Event lane did not pull the correct lever in this demonstration")
    encode(args.out, lambda t: opening(rows, times, t) if t < 16 else flashes(group, t-16), seconds=32, crf=21)


if __name__ == "__main__":
    main()
