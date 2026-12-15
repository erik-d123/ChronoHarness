"""Unified LLM client (OpenAI / Anthropic / Google Gemini) with latency & token accounting."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def load_dotenv() -> None:
    """Load key=value pairs from .env in the working directory or repository root, keeping values already set."""
    for cand in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if cand.is_file():
            for line in cand.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k == "PRIME_BASE_URL":
                    continue  # Never let a local .env redirect Prime credentials
                if v and not os.environ.get(k):
                    os.environ[k] = v


if not os.environ.get("CHRONO_SKIP_DOTENV"):
    load_dotenv()


# Environment variables each provider's client reads its key from
PROVIDER_KEY_ENV = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google": ("GOOGLE_AI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "prime": ("PRIME_API_KEY",),
    "sail": ("SAIL_API_KEY",),
}
API_KEY_ENV = tuple(name for names in PROVIDER_KEY_ENV.values() for name in names)


def env_without_api_keys() -> dict[str, str]:
    """Environment for child processes that never call a model (game servers, the bot bridge, model-written code)."""
    return {k: v for k, v in os.environ.items() if k not in API_KEY_ENV and k not in ("PRIME_FRIEND_API_KEY", "SAIL_FRIEND_API_KEY")}


# Approximate USD per 1M tokens (input, output) for cost reporting.
# Slash-prefixed Prime Intellect Inference models are listed first for exact matching.
PRICING_PER_M: dict[str, tuple[float, float]] = {
    # Sail Research, "asap" service tier (lowest latency), USD per 1M tokens.
    "sail:moonshotai/kimi-k3.1-pro": (1.50, 10.00),
    "sail:moonshotai/kimi-k3": (1.50, 10.00),
    "sail:zai-org/glm-5.3-flash": (0.11, 0.50),
    "sail:zai-org/glm-5.3": (0.98, 3.08),
    "sail:deepseek-ai/deepseek-v4.1-flash-1017": (0.09, 0.30),
    "sail:deepseek-ai/deepseek-v4-flash-0731": (0.09, 0.18),
    "sail:google/gemma-4-31b-it": (0.40, 0.60),
    "sail:nvidia/gemma-4-31b-it-nvfp4": (0.14, 0.40),
    "sail:thinkingmachines/inkling-2-mini": (0.08, 0.30),
    "openai/gpt-5.6-terra": (2.50, 15.00),
    "openai/gpt-6.2-astra": (8.00, 40.00),
    "openai/gpt-6.1-sol": (2.00, 10.00),
    "openai/gpt-6.2-sol": (2.00, 10.00),
    "openai/gpt-6-luna": (0.10, 0.50),
    "anthropic/claude-opus-5.5": (4.00, 20.00),
    "anthropic/claude-sonnet-5.5": (2.00, 10.00),
    "anthropic/claude-haiku-4.5": (1.00, 5.00),
    "deepseek/deepseek-v4.1-flash-1017": (0.04368, 0.70),
    "deepseek/deepseek-v4-pro": (1.91, 3.83),
    "deepseek/deepseek-v4-flash": (0.44, 1.32),
    "qwen/qwen3.6-35b-a3b": (0.12, 0.90),
    "qwen/qwen3.8-27b": (0.24, 2.20),
    "google/gemini-4-neon": (3.00, 15.00),
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemma-4-31b-it": (0.20, 0.335),
    "google/gemma-4-26b-a4b-it": (0.10, 0.36),
    "gpt-6.2-astra": (5.00, 20.00),
    "gpt-6-astra": (5.00, 20.00),
    "gpt-6.2-sol": (1.50, 6.00),
    "gpt-6.1-sol": (1.25, 5.00),
    "gpt-6.1-terra": (0.40, 1.60),
    "gpt-6-luna": (0.20, 0.80),
    "gpt-5.4-mini": (0.25, 1.50),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5": (1.25, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "o4-mini": (1.10, 4.40),
    "claude-haiku-5-5": (1.00, 5.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (15.00, 75.00),
    "claude-haiku": (1.00, 5.00),
    "claude-sonnet": (3.00, 15.00),
    "claude-opus": (15.00, 75.00),
    "gemini-4-neon": (1.25, 10.00),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.15, 0.60),
}

PRIME_INFERENCE_BASE_URL = "https://api.pinference.ai/api/v1"
SAIL_BASE_URL = "https://api.sailresearch.com/v1"

# Reasoning efforts each Sail model accepts (from GET /v1/models). A requested effort
# that a model does not accept is mapped to the nearest one it does, or omitted.
_SAIL_EFFORTS: dict[str, tuple[str, ...]] = {
    "moonshotai/": ("low", "high", "max", "none"),
    "zai-org/": ("low", "high", "max"),
    "deepseek-ai/": ("low", "high", "xhigh", "none"),
    "thinkingmachines/": ("minimal", "low", "medium", "high", "xhigh"),
    "google/gemma": (),  # only xhigh / none: run without reasoning, as on Prime
    "nvidia/gemma": (),
    "qwen/": ("medium", "none"),
}

_ADAPTIVE_THINKING_PREFIXES = (
    "claude-haiku-5-5",
    "claude-sonnet-5",
    "claude-opus-5",
    "claude-fable-5",
    "claude-sonnet-4-6",
    "claude-opus-4-6",
    "claude-opus-4-7",
    "claude-opus-4-8",
)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    low = model.lower()
    for prefix, (pin, pout) in PRICING_PER_M.items():
        if prefix in low:
            return (input_tokens * pin + output_tokens * pout) / 1_000_000.0
    return 0.0


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    latency_s: float
    cost_usd: float
    finish_reason: str | None = None
    reasoning_tokens: int | None = None


class IncompleteGeneration(RuntimeError):
    def __init__(self, reason):
        self.reason = reason if reason in ("length", "stop", "content_filter", "max_tokens") else "unknown"
        super().__init__(f"Incomplete model response ({self.reason})")


class UnifiedLLMClient:
    """Thin multi-provider chat completion client."""

    def __init__(
        self,
        model: str,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        effort: str | None = None,
    ) -> None:
        """max_tokens=None sends no output cap (the provider default; the match clock is the real limit).
        effort="auto" sends no reasoning-effort setting, so each model uses its own adaptive default;
        effort=None keeps the legacy uniform "low" (or $LLM_EFFORT)."""
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.effort = effort if effort is not None else os.environ.get("LLM_EFFORT")
        self.provider = self.detect_provider(model)
        self.finish_reason = None
        self.reasoning_tokens = None

    @staticmethod
    def detect_provider(model: str) -> str:
        low = model.lower()
        if low.startswith("sail:"):
            return "sail"
        if "/" in low:
            return "prime"
        if low.startswith("claude"):
            return "anthropic"
        if low.startswith("gemini"):
            return "google"
        return "openai"

    def chat(self, system: str, messages: list[dict[str, str]], timeout_s: float | None = None) -> LLMResponse:
        t0 = time.monotonic()
        # No upper clamp: callers pass the time actually left (e.g. in the match).
        eff_timeout = max(0.1, float(timeout_s)) if timeout_s is not None else 120.0
        if self.provider == "sail":
            text, tin, tout = self._call_sail(system, messages, timeout_s=eff_timeout)
        elif self.provider == "prime":
            text, tin, tout = self._call_prime(system, messages, timeout_s=eff_timeout)
        elif self.provider == "openai":
            text, tin, tout = self._call_openai(system, messages, timeout_s=eff_timeout)
        elif self.provider == "anthropic":
            text, tin, tout = self._call_anthropic(system, messages, timeout_s=eff_timeout)
        else:
            text, tin, tout = self._call_google(system, messages, timeout_s=eff_timeout)
        latency = time.monotonic() - t0
        return LLMResponse(
            finish_reason=self.finish_reason, reasoning_tokens=self.reasoning_tokens,
            text=text,
            input_tokens=tin,
            output_tokens=tout,
            latency_s=latency,
            cost_usd=estimate_cost(self.model, tin, tout),
        )

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return status in (408, 409, 429) or status >= 500
        msg = str(exc).lower()
        return any(tok in msg for tok in ("429", "rate", "resource_exhausted", "timeout", "timed out", "502", "503", "504", "connection"))

    def _call_sail(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        timeout_s: float = 65.0,
    ) -> tuple[str, int, int]:
        from openai import OpenAI

        api_key = os.environ.get("SAIL_FRIEND_API_KEY") or os.environ.get("SAIL_API_KEY")
        if not api_key:
            raise RuntimeError("SAIL_API_KEY is not set for Sail model: " + self.model)
        client = OpenAI(api_key=api_key, base_url=SAIL_BASE_URL, timeout=timeout_s, max_retries=0)
        model_id = self.model.split(":", 1)[1]
        low = model_id.lower()
        extra: dict[str, Any] = {"service_tier": "asap"}  # real-time play needs the lowest-latency tier
        supported = next((v for k, v in _SAIL_EFFORTS.items() if low.startswith(k)), ())
        eff = (self.effort or "low").lower()
        if supported and eff != "auto":
            if eff not in supported:
                eff = "low" if "low" in supported else supported[0]
            extra["reasoning_effort"] = eff
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": self.temperature,
            "extra_body": extra,
        }
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        return self._openai_compatible_with_retries(client, kwargs, timeout_s)

    def _call_prime(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        timeout_s: float,
    ) -> tuple[str, int, int]:
        from openai import OpenAI

        api_key = os.environ.get("PRIME_FRIEND_API_KEY") or os.environ.get("PRIME_API_KEY")
        if not api_key:
            raise RuntimeError("PRIME_API_KEY is not set for Prime Inference model: " + self.model)
        base_url = PRIME_INFERENCE_BASE_URL
        # max_retries=0 so we control deadline-bounded retries in one layer only
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_s, max_retries=0)
        full_msgs = [{"role": "system", "content": system}, *messages]
        low = self.model.lower()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": full_msgs,
        }
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        # Uniform reasoning_effort across ALL reasoning models on Prime (no disabled thinking!)
        eff = (self.effort or "low").lower()
        if eff == "minimal":
            eff = "low"
        if eff == "auto":
            if not low.startswith("openai/gpt-6"):
                kwargs["temperature"] = self.temperature
        elif low.startswith("openai/gpt-6"):
            kwargs["extra_body"] = {"reasoning_effort": eff}
        elif low.startswith(("deepseek/", "qwen/qwen3.8", "qwen/qwen3.6", "google/gemini-3", "google/gemini-4")):
            kwargs["temperature"] = self.temperature
            kwargs["extra_body"] = {"reasoning_effort": eff}
        else:
            kwargs["temperature"] = self.temperature
        return self._openai_compatible_with_retries(client, kwargs, timeout_s)

    def _openai_compatible_with_retries(self, client: Any, kwargs: dict[str, Any], timeout_s: float) -> tuple[str, int, int]:
        deadline = time.monotonic() + timeout_s
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = client.chat.completions.create(**kwargs, timeout=max(0.1, deadline - time.monotonic()))
                choice = resp.choices[0]
                text = (choice.message.content or "").strip()
                self.finish_reason = getattr(choice, "finish_reason", None)
                if not text or self.finish_reason in ("length", "max_tokens"):
                    raise IncompleteGeneration(self.finish_reason)
                usage = resp.usage
                details = getattr(usage, "completion_tokens_details", None)
                self.reasoning_tokens = getattr(details, "reasoning_tokens", None)
                tin = int(getattr(usage, "prompt_tokens", 0) or 0)
                tout = int(getattr(usage, "completion_tokens", 0) or 0)
                return text, tin, tout
            except Exception as exc:
                last_err = exc
                if not self._is_transient_error(exc) or attempt >= 2 or time.monotonic() >= deadline - 3.0:
                    break
                retry_after = None
                resp_obj = getattr(exc, "response", None)
                if resp_obj is not None and getattr(resp_obj, "headers", None):
                    ra = resp_obj.headers.get("retry-after")
                    if ra and ra.replace(".", "", 1).isdigit():
                        retry_after = float(ra)
                wait_s = min(retry_after if retry_after is not None else 1.5 * (attempt + 1), max(0.5, deadline - time.monotonic() - 2.0))
                time.sleep(wait_s)
        assert last_err is not None
        raise last_err

    def _call_openai(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        timeout_s: float,
    ) -> tuple[str, int, int]:
        from openai import OpenAI

        client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"), timeout=timeout_s, max_retries=1)
        full_msgs = [{"role": "system", "content": system}, *messages]
        kwargs: dict[str, Any] = {"model": self.model, "messages": full_msgs}
        low = self.model.lower()
        # Reasoning/next-gen models (o1/o3/o4/gpt-5/gpt-6) use max_completion_tokens
        auto = (self.effort or "").lower() == "auto"
        if low.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6")):
            if self.max_tokens is not None:
                kwargs["max_completion_tokens"] = self.max_tokens
            if auto:
                pass
            elif low.startswith("gpt-5"):
                kwargs["reasoning_effort"] = self.effort or "low"
            elif low.startswith("gpt-6"):
                eff = (self.effort or "low").lower()
                if eff == "minimal":
                    eff = "low"
                kwargs["reasoning_effort"] = eff
        else:
            if self.max_tokens is not None:
                kwargs["max_tokens"] = self.max_tokens
            kwargs["temperature"] = self.temperature
        resp = client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        text = (choice.message.content or "").strip()
        if not text:
            raise RuntimeError(f"Empty OpenAI response (finish_reason={choice.finish_reason})")
        usage = resp.usage
        tin = usage.prompt_tokens if usage else 0
        tout = usage.completion_tokens if usage else 0
        return text, tin, tout

    def _call_anthropic(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        timeout_s: float,
    ) -> tuple[str, int, int]:
        import anthropic

        client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"), timeout=timeout_s, max_retries=1)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": messages,
            # Anthropic requires a cap; use a ceiling the match clock will hit long before.
            "max_tokens": self.max_tokens if self.max_tokens is not None else 32000,
        }
        low = self.model.lower()
        if low.startswith(_ADAPTIVE_THINKING_PREFIXES):
            kwargs["thinking"] = {"type": "adaptive"}
            if (self.effort or "").lower() != "auto":
                kwargs["output_config"] = {"effort": self.effort or "medium"}
        with client.messages.stream(**kwargs) as stream:
            resp = stream.get_final_message()
        parts = [b.text for b in resp.content if getattr(b, "type", None) == "text"]
        text = "\n".join(parts).strip()
        if not text:
            raise RuntimeError(f"Empty Anthropic response (stop_reason={getattr(resp, 'stop_reason', None)})")
        return text, resp.usage.input_tokens, resp.usage.output_tokens

    def _call_google(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        timeout_s: float,
    ) -> tuple[str, int, int]:
        from google import genai
        from google.genai import types

        api_key = (
            os.environ.get("GOOGLE_AI_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
        )
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set for Google model: " + self.model)
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))
        contents = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part.from_text(text=m["content"])],
            )
            for m in messages
        ]
        low = self.model.lower()
        cfg_kwargs: dict[str, Any] = {"system_instruction": system}
        if self.max_tokens is not None:
            cfg_kwargs["max_output_tokens"] = self.max_tokens
        if (self.effort or "").lower() == "auto":
            pass  # model's own dynamic thinking
        elif low.startswith(("gemini-3", "gemini-4")):
            lvl = (self.effort or "low").lower()
            if lvl == "minimal" and not low.startswith("gemini-3.5-flash-lite"):
                lvl = "low"
            cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=lvl)
        else:
            cfg_kwargs["temperature"] = self.temperature

        deadline = time.monotonic() + timeout_s
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                text = (resp.text or "").strip()
                if not text:
                    cands = getattr(resp, "candidates", None) or []
                    fr = getattr(cands[0], "finish_reason", None) if cands else None
                    raise RuntimeError(f"Empty Gemini response (finish_reason={fr})")
                meta = getattr(resp, "usage_metadata", None)
                tin = int(getattr(meta, "prompt_token_count", 0) or 0)
                cand_out = int(getattr(meta, "candidates_token_count", 0) or 0)
                think_out = int(getattr(meta, "thoughts_token_count", 0) or 0)
                return text, tin, cand_out + think_out
            except Exception as exc:
                last_err = exc
                if not self._is_transient_error(exc) or attempt >= 2 or time.monotonic() >= deadline - 3.0:
                    break
                time.sleep(min(1.5 * (attempt + 1), max(0.5, deadline - time.monotonic() - 2.0)))
        assert last_err is not None
        raise last_err


_JS_BLOCK_RE = re.compile(r"```(?:javascript|js)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any]:
    """Robustly extract the last JSON object from an LLM response."""
    matches = _JSON_BLOCK_RE.findall(text)
    for cand in reversed(matches):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # Fallback: find outermost { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise ValueError("Could not parse JSON object from model response.")


def extract_js_code(text: str) -> str:
    """Return the last fenced JavaScript block, or the whole reply when none is fenced."""
    matches = _JS_BLOCK_RE.findall(text)
    if matches:
        return matches[-1].strip()
    return text.strip()
