"""Chutes AI subscription allowance from ``GET /users/me/subscription_usage``.

One read-only Bearer-key GET on ``https://api.chutes.ai`` (OpenAPI: an
``APIKeyHeader`` on ``Authorization``; CodexBar and the Chutes Quota VS Code
extension send ``Authorization: Bearer <key>``).

The OpenAPI response schema is just ``string``, so the field names are NOT
documented by the vendor. They come from third-party test fixtures and are not
verified against a live account:

* CodexBar ``docs/chutes.md`` and ``Tests/CodexBarTests/ChutesProviderTests.swift``
  (https://github.com/steipete/CodexBar): ``subscription.{active, plan_name,
  current_period_end}``, ``monthly.{used, limit, resets_at, unit}``,
  ``rolling_window.{requests, limit, window_minutes, reset_at, unit}``.
  CodexBar also tolerates ``rolling_window.used`` and ``usage_percent``.

Window semantics come from the server (``chutesai/chutes-api``,
``api/invocation/util.py``): a monthly cap per billing cycle, plus a fixed-UTC
4-hour cap (``get_fixed_four_hour_bucket_start``) that resets at multiples of
4 h UTC, not on a sliding window. So the short window is labelled ``4-hour`` and
the long one ``Monthly``; if the response omits the 4-hour reset, the next UTC
4-hour boundary is used because the server defines it that way.

Parsing is defensive: the body may be a JSON string that itself holds JSON,
blocks may be missing, and any unrecognised shape is ``parse-pending``.
Percentages are only derived when ``limit`` > 0.

Credential: Hermes core's ``chutes`` provider when it knows one, then the
``CHUTES_API_KEY`` environment variable, read inside the resolver only.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from .api_keys import get_json
from .base import QuotaResult, QuotaWindow, build_unavailable, normalize_plan
from .registry import register

PROVIDER_ID = "chutes"
_URL = "https://api.chutes.ai/users/me/subscription_usage"
_CORE_IDS = ("chutes",)
_ENV_KEYS = ("CHUTES_API_KEY",)
_TIMEOUT = 7.0
_FOUR_HOURS = 4 * 3600
_BLOCKS = ("subscription", "monthly", "rolling_window")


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


def _num(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _iso(value) -> Optional[str]:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _body(payload):
    """Unwrap JSON-in-a-string (repeatedly) and a lone ``data`` envelope."""
    for _ in range(4):
        if isinstance(payload, (str, bytes)):
            if len(payload) > 1024 * 1024:
                return None
            try:
                payload = json.loads(payload)
            except (ValueError, UnicodeError):
                return None
        elif isinstance(payload, dict) and isinstance(payload.get("data"), (dict, str)) \
                and not any(k in payload for k in _BLOCKS):
            payload = payload["data"]
        else:
            break
    return payload if isinstance(payload, dict) else None


def _percent(used, limit, direct=None) -> Optional[float]:
    used, limit = _num(used), _num(limit)
    if used is not None and limit is not None and limit > 0 and used >= 0:
        return round(min(100.0, used / limit * 100.0), 2)
    direct = _num(direct)
    if direct is not None and direct >= 0:
        return round(min(100.0, direct), 2)
    return None


def _next_four_hour_boundary(now: datetime) -> str:
    start = math.floor(now.timestamp() / _FOUR_HOURS) * _FOUR_HOURS
    end = datetime.fromtimestamp(start, tz=timezone.utc) + timedelta(seconds=_FOUR_HOURS)
    return end.strftime("%Y-%m-%dT%H:%M:%SZ")


def _short_label(minutes: Optional[float]) -> str:
    if minutes is None or minutes <= 0 or minutes == 240:
        return "4-hour"
    if minutes == int(minutes) and minutes <= 24 * 60:
        m = int(minutes)
        return f"{m // 60}-hour" if m % 60 == 0 else f"{m}-minute"
    return "4-hour"


def _detail(label, used, limit, unit) -> Optional[str]:
    used, limit = _num(used), _num(limit)
    if used is None or limit is None or limit <= 0:
        return None
    suffix = f" {unit.strip()}" if isinstance(unit, str) and unit.strip() and len(unit) <= 24 else ""
    return f"{label}: {used:g}/{limit:g}{suffix}"


def parse(payload, now: Optional[datetime] = None) -> Optional[QuotaResult]:
    """QuotaResult from a ``subscription_usage`` payload, or None if unrecognised."""
    data = _body(payload)
    if data is None:
        return None
    now = now or datetime.now(timezone.utc)
    sub = data.get("subscription") if isinstance(data.get("subscription"), dict) else None
    windows, details = [], []

    rolling = data.get("rolling_window")
    if isinstance(rolling, dict):
        used = rolling.get("requests", rolling.get("used"))
        pct = _percent(used, rolling.get("limit"), rolling.get("usage_percent"))
        if pct is not None:
            minutes = _num(rolling.get("window_minutes"))
            reset = _iso(rolling.get("reset_at"))
            if reset is None and (minutes is None or minutes == 240):
                reset = _next_four_hour_boundary(now)
            label = _short_label(minutes)
            windows.append(QuotaWindow(label=label, used_percent=pct, reset_at=reset))
            line = _detail(label, used, rolling.get("limit"), rolling.get("unit"))
            if line:
                details.append(line)

    monthly = data.get("monthly")
    if isinstance(monthly, dict):
        pct = _percent(monthly.get("used"), monthly.get("limit"), monthly.get("usage_percent"))
        if pct is not None:
            reset = _iso(monthly.get("resets_at")) or _iso(monthly.get("reset_at")) \
                or (_iso(sub.get("current_period_end")) if sub else None)
            windows.append(QuotaWindow(label="Monthly", used_percent=pct, reset_at=reset))
            line = _detail("Monthly", monthly.get("used"), monthly.get("limit"), monthly.get("unit"))
            if line:
                details.append(line)

    if not windows:
        return None
    plan = None
    if sub is not None:
        if sub.get("active") is True:
            plan = normalize_plan(sub.get("plan_name"))
        elif sub.get("active") is False:
            plan = "Free"
    return QuotaResult(label=PROVIDER_ID, windows=windows, plan=plan, details=details)


@register(PROVIDER_ID)
def fetch_chutes_quota() -> QuotaResult:
    try:
        secret = resolve_api_key()
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
    if not secret:
        return build_unavailable(PROVIDER_ID, "no-credentials")
    try:
        payload, error = get_json(_URL, secret, _TIMEOUT)
        if error:
            return build_unavailable(PROVIDER_ID, error)
        return parse(payload) or build_unavailable(PROVIDER_ID, "parse-pending")
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
