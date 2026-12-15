"""Zero-dependency Minecraft RCON client + deterministic /tick control."""

from __future__ import annotations

import os
import socket
import struct
import tempfile
import time
from dataclasses import dataclass, field
from typing import BinaryIO, Iterable


SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0


class RconError(RuntimeError):
    """Raised when RCON authentication or transport fails."""


@dataclass
class RconConfig:
    host: str = field(default_factory=lambda: os.environ.get("MC_RCON_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("MC_RCON_PORT", "25575")))
    password: str = field(default_factory=lambda: os.environ.get("MC_RCON_PASSWORD", "chronoharness"))
    timeout: float = 10.0


class MinecraftRcon:
    """Minimal, reliable Source RCON client (zero external deps)."""

    def __init__(self, config: RconConfig | None = None) -> None:
        self.config = config or RconConfig()
        self._sock: socket.socket | None = None
        self._req_id = 0
        self._lease: BinaryIO | None = None

    def __enter__(self) -> "MinecraftRcon":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _claim_local_server(self) -> None:
        # Concurrent vanilla RCON connections can return concatenated command replies.
        # On local macOS/Linux servers reserve the whole session, including world setup.
        if os.name != "posix" or self.config.host not in ("localhost", "127.0.0.1", "::1"):
            return
        import fcntl

        name = f"chronoharness-{os.getuid()}-{self.config.port}.lock"
        path = os.path.join(tempfile.gettempdir(), name)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        lease = os.fdopen(fd, "r+b")
        try:
            fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lease.close()
            raise RconError(f"Local RCON port {self.config.port} is already in use by ChronoHarness") from None
        except OSError:
            lease.close()
            raise
        self._lease = lease

    def connect(self) -> None:
        self.close()
        self._claim_local_server()
        try:
            self._connect()
        except BaseException:
            self.close()
            raise

    def _connect(self) -> None:
        sock = socket.create_connection(
            (self.config.host, self.config.port),
            timeout=self.config.timeout,
        )
        sock.settimeout(self.config.timeout)
        self._sock = sock
        req_id = self._next_id()
        self._send_packet(req_id, SERVERDATA_AUTH, self.config.password)
        resp_id, resp_type, _ = self._recv_packet()
        # Some servers send an empty RESPONSE_VALUE before AUTH_RESPONSE
        if resp_type == SERVERDATA_RESPONSE_VALUE:
            resp_id, resp_type, _ = self._recv_packet()
        if resp_id == -1 or resp_id != req_id:
            self.close()
            raise RconError("RCON authentication failed (bad password)")

    def close(self) -> None:
        try:
            if self._sock is not None:
                self._sock.close()
        finally:
            self._sock = None
            if self._lease is not None:
                self._lease.close()
                self._lease = None

    def _next_id(self) -> int:
        self._req_id = (self._req_id + 1) % 2_000_000_000 or 1
        return self._req_id

    def _send_packet(self, req_id: int, pkt_type: int, payload: str) -> None:
        assert self._sock is not None
        body = payload.encode("utf-8") + b"\x00\x00"
        header = struct.pack("<iii", len(body) + 8, req_id, pkt_type)
        self._sock.sendall(header + body)

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        chunks = bytearray()
        while len(chunks) < n:
            chunk = self._sock.recv(n - len(chunks))
            if not chunk:
                raise RconError("RCON connection closed unexpectedly")
            chunks.extend(chunk)
        return bytes(chunks)

    def _recv_packet(self) -> tuple[int, int, str]:
        raw_len = self._recv_exact(4)
        (pkt_len,) = struct.unpack("<i", raw_len)
        data = self._recv_exact(pkt_len)
        req_id, pkt_type = struct.unpack("<ii", data[:8])
        payload = data[8:-2].decode("utf-8", errors="replace")
        return req_id, pkt_type, payload

    def cmd(self, command: str) -> str:
        """Send a single Minecraft command (leading slash optional)."""
        if self._sock is None:
            self.connect()
        clean = command.lstrip("/")
        req_id = self._next_id()
        self._send_packet(req_id, SERVERDATA_EXECCOMMAND, clean)
        resp_id, _, payload = self._recv_packet()
        if resp_id != req_id:
            raise RconError(f"RCON response id mismatch: expected {req_id}, got {resp_id}")
        return payload

    def batch(self, commands: Iterable[str]) -> list[str]:
        return [self.cmd(c) for c in commands]

    # --- Deterministic tick helpers (Minecraft 1.20.3+) ---

    def setup_world_rules(self) -> None:
        """Freeze day/weather, disable mob spawning, and force-load the test arena."""
        self.batch([
            "gamerule doDaylightCycle false",
            "gamerule doWeatherCycle false",
            "gamerule doMobSpawning false",
            "gamerule doTileDrops false",
            "gamerule doEntityDrops false",
            "gamerule doFireTick false",
            "gamerule tntExplosionDropDecay false",
            "gamerule commandBlockOutput false",
            "gamerule sendCommandFeedback true",
            "time set 6000",
            "weather clear",
            "forceload add -32 -32 128 32",
        ])

    def set_tick_rate(self, rate: int = 200) -> str:
        """Speed up tick execution during headless stepping (vanilla max: 10000)."""
        return self.cmd(f"tick rate {rate}")

    def tick_freeze(self) -> str:
        return self.cmd("tick freeze")

    def tick_unfreeze(self) -> str:
        return self.cmd("tick unfreeze")

    def gametime(self) -> int:
        """Return exact server world age in game ticks (advances on every tick, unaffected by doDaylightCycle)."""
        resp = self.cmd("time query gametime")
        for tok in reversed(resp.split()):
            if tok.isdigit():
                return int(tok)
        return 0

    def tick_step(self, ticks: int) -> str:
        """Advance exactly `ticks` game ticks and block until gametime has moved that far."""
        target = self.gametime() + ticks
        resp = self.cmd(f"tick step {ticks}")
        deadline = time.monotonic() + max(5.0, ticks * 0.08)
        while time.monotonic() < deadline:
            if self.gametime() >= target:
                break
            time.sleep(0.004)
        return resp
