"""Client for the Mineflayer bridge in embodied/bot_server.mjs."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from chronoharness.harness.llm_client import env_without_api_keys


class BotServerClient:
    """Thin HTTP client for embodied/bot_server.mjs."""

    def __init__(self, port: int = 3099) -> None:
        self.base_url = f"http://127.0.0.1:{port}"
        self.port = port
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        env = env_without_api_keys()
        env["BOT_SERVER_PORT"] = str(self.port)
        self._proc = subprocess.Popen(["node", str(Path(__file__).with_name("bot_server.mjs"))], env=env)
        for _ in range(40):
            try:
                if self.req("/health").get("ok"):
                    return
            except OSError:
                pass
            time.sleep(0.2)
        self.stop()
        raise RuntimeError("bot_server.mjs failed to start")

    def stop(self) -> None:
        try:
            self.req("/disconnect", {})
        except Exception:
            pass
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None

    def req(self, path: str, payload: dict[str, Any] | None = None, timeout: float = 35.0) -> dict[str, Any]:
        """GET without a payload, POST with one (pass `{}` for a body-less POST)."""
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"} if data else {},
            method="POST" if data is not None else "GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())


def format_bot_username(model: str, idx: int, team_prefix: str = "") -> str:
    """Create a valid <=16-char Minecraft username named after the model (e.g. Haiku55_1, R_Opus55_1)."""
    low = model.lower()
    mapping = [
        ("gpt-6.2-astra", "GPT62Astra"),
        ("gpt-6.2-sol", "GPT62Sol"),
        ("gpt-6.1-terra", "GPT61Terra"),
        ("gpt-6.1-sol", "GPT61Sol"),
        ("gpt-6-luna", "GPT6Luna"),
        ("gpt-6-astra", "GPT6Astra"),
        ("gpt-5.4-mini", "GPT54mini"),
        ("gpt-5-mini", "GPT5mini"),
        ("gpt-5-nano", "GPT5nano"),
        ("gpt-5.2", "GPT5_2"),
        ("gpt-5.1", "GPT5_1"),
        ("gpt-5", "GPT5"),
        ("gpt-4.1-mini", "GPT41mini"),
        ("gpt-4.1", "GPT41"),
        ("gpt-4o-mini", "GPT4omini"),
        ("gpt-4o", "GPT4o"),
        ("claude-sonnet-5.5", "Sonnet55"),
        ("claude-sonnet-5-5", "Sonnet55"),
        ("claude-sonnet-4-6", "Sonnet46"),
        ("claude-haiku-5-5", "Haiku55"),
        ("claude-haiku-4.5", "Haiku45"),
        ("claude-opus-5.5", "Opus55"),
        ("claude-opus-5-5", "Opus55"),
        ("claude-fable-5-2", "Fable52"),
        ("deepseek-v4.1-flash", "DSV41Flsh"),
        ("deepseek-v4-pro", "DSV4Pro"),
        ("deepseek-v4-flash", "DSV4Flsh"),
        ("qwen3.6-35b", "Qwen36_35B"),
        ("qwen3.8-27b", "Qwen38_27B"),
        ("gemma-4-31b", "Gemma4_31B"),
        ("gemma-4-26b", "Gemma4_26B"),
        ("gemini-4-neon", "Gem4Neon"),
        ("gemini-3.8-flash", "Gem38Flsh"),
        ("gemini-3.5-flash-lite", "Gem35Lite"),
        ("gemini-2.5-pro", "Gem25Pro"),
        ("gemini-2.5-flash", "Gem25Flsh"),
    ]
    base = None
    for prefix, tag in mapping:
        if prefix in low:
            base = tag
            break
    if base is None:
        base = "".join(ch for ch in model if ch.isalnum())[:12] or "Bot"
    suffix = f"_{idx}"
    head = f"{team_prefix}{base}"
    return f"{head[: 16 - len(suffix)]}{suffix}"
