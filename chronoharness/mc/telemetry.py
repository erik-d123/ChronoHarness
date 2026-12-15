"""Tick-by-tick entity & block telemetry recorder for Causal Tick-Diff traces."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .arena import ArenaManager
from .rcon_client import MinecraftRcon


_POS_RE = re.compile(r"\[([-\d.eE+]+)d?,\s*([-\d.eE+]+)d?,\s*([-\d.eE+]+)d?\]")
_INT_RE = re.compile(r"(-?\d+)[bslBSL]?\s*$")


@dataclass
class EntitySnapshot:
    tick: int
    pos: tuple[float, float, float]
    motion: tuple[float, float, float]
    fuse: int | None = None


@dataclass
class CausalEvent:
    tick: int
    kind: str  # "action", "entity_spawn", "detonation", "entity_despawn" or "block_change"
    detail: str


@dataclass
class SimulationTrace:
    events: list[CausalEvent] = field(default_factory=list)
    entity_tracks: dict[str, list[EntitySnapshot]] = field(default_factory=dict)
    probe_history: dict[str, list[tuple[int, bool]]] = field(default_factory=dict)
    max_tnt_x: float = 0.0
    detonations: list[dict[str, Any]] = field(default_factory=list)


class TickTelemetryRecorder:
    """Steps vanilla Minecraft deterministically and records entity + block events."""

    def __init__(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        self.rcon = rcon
        self.arena = arena

    def _parse_vec3(self, resp: str) -> tuple[float, float, float] | None:
        m = _POS_RE.search(resp)
        if not m:
            return None
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)))

    def _parse_int(self, resp: str) -> int | None:
        if "no entity was found" in resp.lower():
            return None
        m = _INT_RE.search(resp.strip())
        return int(m.group(1)) if m else None

    def _tag_new_entities(self, entity_type: str, prefix: str, next_idx: int) -> tuple[list[str], int]:
        """Assign unique tags (e.g. tnt_0, tnt_1) to any newly spawned entities of entity_type."""
        new_tags: list[str] = []
        while True:
            tag = f"{prefix}_{next_idx}"
            resp = self.rcon.cmd(
                f"tag @e[type={entity_type},tag=!tracked,limit=1,sort=nearest] add {tag}"
            )
            if "added tag" not in resp.lower():
                break
            self.rcon.cmd(f"tag @e[tag={tag}] add tracked")
            new_tags.append(tag)
            next_idx += 1
        return new_tags, next_idx

    def _read_entity(self, tag: str, entity_type: str, tick: int) -> EntitySnapshot | None:
        pos_resp = self.rcon.cmd(f"data get entity @e[tag={tag},limit=1] Pos")
        pos = self._parse_vec3(pos_resp)
        if pos is None:
            return None
        mot_resp = self.rcon.cmd(f"data get entity @e[tag={tag},limit=1] Motion")
        motion = self._parse_vec3(mot_resp) or (0.0, 0.0, 0.0)
        fuse = None
        if entity_type == "minecraft:tnt":
            fuse_resp = self.rcon.cmd(f"data get entity @e[tag={tag},limit=1] fuse")
            fuse = self._parse_int(fuse_resp)
        return EntitySnapshot(tick=tick, pos=pos, motion=motion, fuse=fuse)

    def run_and_record(
        self,
        total_ticks: int,
        step_size: int = 2,
        scheduled_commands: dict[int, list[str]] | None = None,
        track_entity_types: list[str] | None = None,
        block_probes: dict[str, tuple[int, int, int, str]] | None = None,
    ) -> SimulationTrace:
        """
        Execute `total_ticks` deterministically with /tick step, firing any
        `scheduled_commands[tick]` at exact tick offsets, while recording
        entity tracks and block probe transitions.
        """
        sched = scheduled_commands or {}
        entity_types = track_entity_types or ["minecraft:tnt"]
        probes = block_probes or {}

        trace = SimulationTrace()
        active_tags: dict[str, str] = {}  # tag -> entity_type
        next_idx: dict[str, int] = {et: 0 for et in entity_types}
        last_probe_state: dict[str, bool | None] = {name: None for name in probes}

        self.rcon.tick_freeze()

        for tick in range(0, total_ticks + 1, step_size):
            # Execute any commands scheduled for ticks in (tick - step_size, tick]
            window_start = 0 if tick == 0 else tick - step_size + 1
            for t_cmd in range(window_start, tick + 1):
                for cmd in sched.get(t_cmd, []):
                    resp = self.rcon.cmd(cmd)
                    trace.events.append(
                        CausalEvent(tick=t_cmd, kind="action", detail=f"Executed `{cmd}` -> {resp.strip()}")
                    )

            # Tag newly spawned entities
            for et in entity_types:
                prefix = et.split(":")[-1]
                new_tags, next_idx[et] = self._tag_new_entities(et, prefix, next_idx[et])
                for tag in new_tags:
                    active_tags[tag] = et
                    snap = self._read_entity(tag, et, tick)
                    if snap:
                        trace.entity_tracks.setdefault(tag, []).append(snap)
                        trace.events.append(
                            CausalEvent(
                                tick=tick,
                                kind="entity_spawn",
                                detail=f"{tag} ({prefix}) spawned at ({snap.pos[0]:.1f}, {snap.pos[1]:.1f}, {snap.pos[2]:.1f}) fuse={snap.fuse}",
                            )
                        )

            # Poll existing tracked entities
            gone_tags: list[str] = []
            for tag, et in list(active_tags.items()):
                # Avoid duplicate sample on spawn tick
                if trace.entity_tracks.get(tag) and trace.entity_tracks[tag][-1].tick == tick:
                    continue
                snap = self._read_entity(tag, et, tick)
                if snap is None:
                    last = trace.entity_tracks[tag][-1]
                    gone_tags.append(tag)
                    ev_kind = "detonation" if et == "minecraft:tnt" else "entity_despawn"
                    detail = (
                        f"{tag} detonated/disappeared near "
                        f"({last.pos[0]:.1f}, {last.pos[1]:.1f}, {last.pos[2]:.1f}) "
                        f"last_v=({last.motion[0]:.2f}, {last.motion[1]:.2f}, {last.motion[2]:.2f}) "
                        f"last_fuse={last.fuse}"
                    )
                    trace.events.append(CausalEvent(tick=tick, kind=ev_kind, detail=detail))
                    if et == "minecraft:tnt":
                        trace.detonations.append({"tick": tick, "tag": tag, "pos": last.pos, "motion": last.motion})
                else:
                    trace.entity_tracks[tag].append(snap)
                    if et == "minecraft:tnt" and snap.pos[0] > trace.max_tnt_x:
                        trace.max_tnt_x = snap.pos[0]
            for tag in gone_tags:
                active_tags.pop(tag, None)

            # Poll block probes and emit events only on state transitions
            for pname, (px, py, pz, pred) in probes.items():
                val = self.arena.block_matches(px, py, pz, pred)
                if last_probe_state[pname] is None or val != last_probe_state[pname]:
                    trace.probe_history.setdefault(pname, []).append((tick, val))
                    if last_probe_state[pname] is not None or val:
                        trace.events.append(
                            CausalEvent(
                                tick=tick,
                                kind="block_change",
                                detail=f"Probe `{pname}` at ({px},{py},{pz}) -> {val} ({pred})",
                            )
                        )
                    last_probe_state[pname] = val

            # Step the simulation forward unless we've reached total_ticks
            if tick < total_ticks:
                step_now = min(step_size, total_ticks - tick)
                self.rcon.tick_step(step_now)

        return trace
