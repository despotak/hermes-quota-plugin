"""ElevenLabs character allowance as a monthly quota window.

GET https://api.elevenlabs.io/v1/user/subscription with an ``xi-api-key``
header. Fields used: ``character_count`` (used), ``character_limit`` (cap),
``next_character_count_reset_unix`` (reset, epoch seconds) and ``tier``.

ElevenLabs is not a Hermes core provider, so the key is read from the
environment (``ELEVENLABS_API_KEY``) inside the resolver only.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from .api_keys import get_json
from .base import QuotaResult, QuotaWindow, build_unavailable
from .registry import register

PROVIDER_ID = "elevenlabs"
_URL = "https://api.elevenlabs.io/v1/user/subscription"
_ENV_KEYS = ("ELEVENLABS_API_KEY",)


def resolve_api_key() -> Optional[str]:
    """Return the ElevenLabs key from the process environment, or None."""
    for name in _ENV_KEYS:
        value = os.environ.get(name)
        if value and value.strip().strip("\"'"):
            return value.strip().strip("\"'")
    return None


def _count(value) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value < 0 or value > 1e15:
        return None
    return int(value)


def _iso(unix) -> Optional[str]:
    if isinstance(unix, bool) or not isinstance(unix, (int, float)) or unix <= 0:
        return None
    try:
        return datetime.fromtimestamp(unix, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


@register(PROVIDER_ID)
def fetch_elevenlabs_quota() -> QuotaResult:
    try:
        secret = resolve_api_key()
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
    if not secret:
        return build_unavailable(PROVIDER_ID, "no-credentials")
    try:
        payload, error = get_json(_URL, secret, key_header="xi-api-key")
        if error:
            return build_unavailable(PROVIDER_ID, error)
        if not isinstance(payload, dict):
            return build_unavailable(PROVIDER_ID, "parse-pending")
        used = _count(payload.get("character_count"))
        limit = _count(payload.get("character_limit"))
        if used is None or not limit:
            return build_unavailable(PROVIDER_ID, "parse-pending")
        tier = payload.get("tier")
        plan = tier.strip()[:40] if isinstance(tier, str) and tier.strip() else None
        window = QuotaWindow(
            label="Monthly characters",
            used_percent=round(min(100.0, used / limit * 100), 2),
            reset_at=_iso(payload.get("next_character_count_reset_unix")),
        )
        return QuotaResult(label=PROVIDER_ID, windows=[window], plan=plan,
                           details=[f"{used:,} / {limit:,} characters"])
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
