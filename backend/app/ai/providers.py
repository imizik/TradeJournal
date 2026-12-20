"""The owner preference is shared by the API, timers and workers via the persistent backend/data directory.

Only a provider id is stored. Each new job resolves it once and keeps that provider through the last round.
"""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
SOL = "gpt-6.2-sol"
LUNA = "gpt-6-luna"
OPENAI_PRICES = {SOL: (2., 10., .10, 2.50), LUNA: (.10, .50, .01, .125)}
PREFERENCE = Path(__file__).resolve().parents[2] / "data" / "ai-provider"


def configured(provider: str) -> bool:
    return bool(os.environ.get(KEYS[provider], "").strip())


def selected(*, available: set[str] | None = None) -> str:
    try:
        value = PREFERENCE.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        # Keep a Claude-only installation working until the owner chooses. Never fail over a saved choice.
        if os.environ.get("COPILOT_BACKEND", "").strip().lower() == "openai":
            return "openai"
        if available is None:
            available = {provider for provider in KEYS if configured(provider)}
        return "anthropic" if available == {"anthropic"} else "openai"
    if value not in KEYS:
        raise ValueError("Invalid AI provider preference. Choose a provider again.")
    return value


def save(provider: str) -> None:
    if provider not in KEYS or not configured(provider):
        raise ValueError("Set this provider’s API key on the private backend first.")
    PREFERENCE.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=PREFERENCE.parent, delete=False) as tmp:
        tmp.write(provider + "\n")
    try:
        os.replace(tmp.name, PREFERENCE)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def missing(provider: str) -> str:
    if not any(configured(p) for p in KEYS):
        return "No ANTHROPIC_API_KEY or OPENAI_API_KEY on the private backend."
    return f"No {KEYS[provider]} on the private backend."


def model_for(provider: str, model: str) -> str:
    """Translate the existing job-specific Claude defaults, including the inexpensive tagging/digest tier."""
    if provider == "openai":
        return LUNA if model.startswith("claude-haiku") or model == LUNA else SOL
    return model
