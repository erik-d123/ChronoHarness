"""Intervention 1: Causal Tick-Diff Debugger (compressed spatio-temporal telemetry)."""

from __future__ import annotations

import math
from chronoharness.mc.circuit_probes import REPEATER_PROBE, WIRE_PROBE
from chronoharness.tasks.base import TaskEvalResult


def format_causal_trace(result: TaskEvalResult) -> str:
    """
    Compress a raw tick-by-tick SimulationTrace into a high-signal causal timeline:
    - Probe transitions (exact rising/falling ticks)
    - Per-entity lifecycle (spawn -> impulse velocity jump -> apex -> detonation/final pos)
    - Exact miss vector & damaged structural coordinates
    """
    lines: list[str] = [f"=== CAUSAL TICK-DIFF TRACE ({result.task_id}) ==="]
    lines.append(f"Outcome: {result.summary}")

    trace = result.trace
    if trace is None:
        return "\n".join(lines)

    # 1. Key discrete events (actions, spawns, probe toggles, detonations)
    if trace.events:
        lines.append("\n[Chronological Events]")
        for ev in trace.events[:35]:
            lines.append(f"  t={ev.tick:3d} | {ev.kind:13s} | {ev.detail}")
        if len(trace.events) > 35:
            lines.append(f"  ... ({len(trace.events) - 35} additional events truncated)")

    # 2. Per-entity trajectory & impulse diagnostics
    if trace.entity_tracks:
        lines.append("\n[Entity Kinematics Summary]")
        for tag, snaps in trace.entity_tracks.items():
            if not snaps:
                continue
            first = snaps[0]
            last = snaps[-1]
            apex = max(snaps, key=lambda s: s.pos[1])
            # Detect largest velocity jump (e.g. propellant blast launching payload!)
            max_dv = 0.0
            jump_snap = None
            for prev, cur in zip(snaps, snaps[1:]):
                dv = math.sqrt(
                    (cur.motion[0] - prev.motion[0]) ** 2
                    + (cur.motion[1] - prev.motion[1]) ** 2
                    + (cur.motion[2] - prev.motion[2]) ** 2
                )
                if dv > max_dv:
                    max_dv = dv
                    jump_snap = cur

            parts = [
                f"{tag}: spawn t={first.tick} at ({first.pos[0]:.1f},{first.pos[1]:.1f},{first.pos[2]:.1f})",
                f"apex t={apex.tick} at ({apex.pos[0]:.1f},{apex.pos[1]:.1f},{apex.pos[2]:.1f})",
                f"end t={last.tick} at ({last.pos[0]:.1f},{last.pos[1]:.1f},{last.pos[2]:.1f})",
            ]
            if jump_snap is not None and max_dv > 0.35:
                parts.append(
                    f"impulse_jump at t={jump_snap.tick}: v=({jump_snap.motion[0]:+.2f},{jump_snap.motion[1]:+.2f},{jump_snap.motion[2]:+.2f}) (|dv|={max_dv:.2f})"
                )
            lines.append("  - " + " | ".join(parts))

    # 3. Probe summary (logic analyzer: output lamps + agent's own repeaters/wires!)
    if trace.probe_history:
        lines.append("\n[Circuit & Probe Signal Trace]")
        never_powered: list[str] = []
        for pname, hist in trace.probe_history.items():
            ever_on = any(v for _, v in hist)
            if not ever_on and pname.startswith((REPEATER_PROBE, WIRE_PROBE)):
                never_powered.append(pname)
            else:
                transitions = ", ".join(f"t={t}:{'ON' if v else 'OFF'}" for t, v in hist)
                lines.append(f"  - {pname}: {transitions}")
        if never_powered:
            lines.append("  - NEVER POWERED (check connectivity / repeater facing): " + ", ".join(never_powered))

    # 4. Pre-trigger settle washout, spatial miss vector & structural damage pinpointing
    m = result.metrics
    diag_lines: list[str] = []
    if m.get("vanished_before_trigger"):
        v_str = ", ".join(f"({x},{y},{z}) {name}" for x, y, z, name in m["vanished_before_trigger"])
        diag_lines.append(
            f"PRE-TRIGGER SETTLE WASHOUT (vanished BEFORE t=0 due to water flow or missing support, NOT an explosion!): {v_str}"
        )
    if m.get("unignited_tnt_coords"):
        u_str = ", ".join(f"({x},{y},{z})" for x, y, z in m["unignited_tnt_coords"])
        diag_lines.append(f"UNIGNITED TNT BLOCKS still unlit after simulation: {u_str} (never received power!)")
    if m.get("miss_vector") is not None:
        dx, dy, dz = m["miss_vector"]
        diag_lines.append(
            f"Miss vector from target center: dx={dx:+.2f} ({'overshot' if dx > 0 else 'undershot'}), dy={dy:+.2f}, dz={dz:+.2f}"
        )
    if m.get("destroyed_coords"):
        vanished_set = {(x, y, z) for x, y, z, _ in m.get("vanished_before_trigger", [])}
        blast_only = [(x, y, z, name) for x, y, z, name in m["destroyed_coords"] if (x, y, z) not in vanished_set]
        if blast_only:
            coords_str = ", ".join(f"({x},{y},{z}) {name}" for x, y, z, name in blast_only)
            diag_lines.append(f"Blast-damaged structure blocks (destroyed AFTER t=0): {coords_str}")
    if m.get("timing_error_ticks") is not None:
        te = m["timing_error_ticks"]
        label = "on target" if te == 0 else ("too late" if te > 0 else "too early")
        diag_lines.append(f"Timing error vs target center: {te:+d} ticks ({label})")
    if diag_lines:
        lines.append("\n[Spatial/Temporal Diagnostics]")
        for dl in diag_lines:
            lines.append(f"  - {dl}")

    return "\n".join(lines)
