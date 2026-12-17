"""Mistral AI allowance from the public ``/v1/billing/*`` routes.

Two read-only Bearer-key GETs on ``https://api.mistral.ai`` (a plain inference
key works):

* ``/v1/billing/budget`` -> two independent pools, ``vibe_budget`` (chat plan)
  and ``api_budget`` (API). Each carries ``usage_percentage`` (already
  percentage points, 2.0 == 2 % used), ``initial_budget`` (allowance),
  ``currency`` and ``reset_at`` (ISO-8601). The unnamed top-level block mirrors
  ``api_budget`` and is ignored. A pool with ``initial_budget`` of 0 has no
  denominator and is dropped, never divided by.
* ``/v1/billing/subscription`` -> ``plan_name`` (optional; failure is non-fatal).

The pools have different denominators, so they stay two windows; nothing is
merged and no balance is reported (the allowance is a cap, not remaining funds).

Credential: Hermes core registers this provider as ``mistral-ai`` in newer
releases; older cores do not know it at all. Core is tried first, then the
``MISTRAL_API_KEY`` environment variable, read inside the resolver only.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime
from typing import Optional

from .api_keys import amount, get_json
from .base import QuotaResult, QuotaWindow, build_unavailable
from .registry import register

PROVIDER_ID = "mistral"
_BASE = "https://api.mistral.ai/v1/billing"
_CORE_IDS = ("mistral-ai", "mistral")
_ENV_KEYS = ("MISTRAL_API_KEY",)
_POOLS = (("vibe_budget", "Vibe budget"), ("api_budget", "API budget"))


def resolve_api_key() -> Optional[str]:
    """Hermes core credential if it knows the provider, else the environment."""
    try:
        from hermes_cli.auth import resolve_api_key_provider_credentials

        for pid in _CORE_IDS:
            try:
                secret = resolve_api_key_provider_credentials(pid).get("api_key")
            except Exception:  # noqa: BLE001 - unknown provider / no key on this core
                continue
            if isinstance(secret, str) and secret.strip():
                return secret.strip()
    except ImportError:
        pass
    for name in _ENV_KEYS:
        value = os.environ.get(name)
        if value and value.strip().strip("\"'"):
            return value.strip().strip("\"'")
    return None


def _percent(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return round(min(100.0, float(value)), 2)


def _iso(value) -> Optional[str]:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _pool(row, label):
    """(window, detail) for one pool, or None when it cannot be reported honestly."""
    if not isinstance(row, dict):
        return None
    used = _percent(row.get("usage_percentage"))
    budget = amount(row.get("initial_budget"))
    if used is None or budget is None or budget <= 0:
        return None
    window = QuotaWindow(label=label, used_percent=used, reset_at=_iso(row.get("reset_at")))
    currency = row.get("currency")
    unit = currency if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency) else None
    detail = f"{label}: {budget:.2f}{' ' + unit if unit else ''} allowance, {used:g}% used"
    return window, detail


@register(PROVIDER_ID)
def fetch_mistral_quota() -> QuotaResult:
    try:
        secret = resolve_api_key()
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
    if not secret:
        return build_unavailable(PROVIDER_ID, "no-credentials")
    try:
        payload, error = get_json(f"{_BASE}/budget", secret)
        if error:
            return build_unavailable(PROVIDER_ID, error)
        if not isinstance(payload, dict):
            return build_unavailable(PROVIDER_ID, "parse-pending")
        windows, details = [], []
        for key, label in _POOLS:
            parsed = _pool(payload.get(key), label)
            if parsed:
                windows.append(parsed[0])
                details.append(parsed[1])
        if not windows:
            return build_unavailable(PROVIDER_ID, "parse-pending")
        plan = None
        sub, sub_error = get_json(f"{_BASE}/subscription", secret)
        if not sub_error and isinstance(sub, dict):
            name = sub.get("plan_name")
            if isinstance(name, str) and name.strip():
                plan = name.strip()[:40]
        details.append("Pools are independent allowances; they are not combined")
        return QuotaResult(label=PROVIDER_ID, windows=windows, plan=plan, details=details)
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
