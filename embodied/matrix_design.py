"""Models and harness ladder of the Model x Harness matrix."""

from __future__ import annotations

from typing import Any

MATRIX_HARNESSES = (
    "L0_bare",
    "L1_chat",
    "L2_board",
    "L3_skills",
    "L4_unprompted",
    "L5_guided",
)

MATRIX_HARNESS_LABELS = {
    "L0_bare": "Bare (No Chat)",
    "L1_chat": "+Chat",
    "L2_board": "+Board",
    "L3_skills": "+Skills",
    "L4_unprompted": "+Unprompted Policy",
    "L5_guided": "+Guided Policy",
}

MATRIX_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-neon",
    "openai/gpt-6-luna",
    "openai/gpt-6.2-sol",
    "anthropic/claude-haiku-4.5",
    "anthropic/claude-sonnet-5.5",
    "deepseek/deepseek-v4.1-flash-1017",
    "qwen/qwen3.8-27b",
    "qwen/qwen3.6-35b-a3b",
    "google/gemma-4-31b-it",
)

MATRIX_MODEL_LABELS = {
    "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
    "gemini-4-neon": "Gemini 4 Neon",
    "google/gemini-4-neon": "Gemini 4 Neon",
    "google/gemini-3.8-flash": "Gemini 3.8 Flash",
    "openai/gpt-6-luna": "GPT-6 Luna",
    "openai/gpt-6.2-sol": "GPT-6.2 Sol",
    "anthropic/claude-haiku-4.5": "Claude Haiku 4.5",
    "anthropic/claude-sonnet-5.5": "Claude Sonnet 5.5",
    "deepseek/deepseek-v4.1-flash-1017": "DeepSeek V4.1 Flash",
    "qwen/qwen3.8-27b": "Qwen 3.8 27B",
    "qwen/qwen3.6-35b-a3b": "Qwen 3.6 35B-A3B",
    "google/gemma-4-31b-it": "Gemma 4 31B",
    "gpt-6-luna": "GPT-6 Luna",
    "gpt-6.1-terra": "GPT-6.1 Terra",
    "gpt-6.2-sol": "GPT-6.2 Sol",
}


def is_healthy_record(rec: dict[str, Any]) -> bool:
    """A run counts as complete when the remote job, the bridge and most model calls worked."""
    if rec.get("remote_error"):
        return False
    calls = int(rec.get("llm_calls", 0))
    errs = int(rec.get("llm_errors", 0))
    br = int(rec.get("bridge_errors", 0))
    return calls >= 2 and br <= 1 and errs <= max(3, int(0.35 * calls))
