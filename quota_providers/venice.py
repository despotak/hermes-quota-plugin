"""Venice AI account balances from the public API-key rate-limit route.

``GET https://api.venice.ai/api/v1/api_keys/rate_limits`` with a plain
inference key as Bearer. Documented shape: ``data.balances`` (``USD``,
``DIEM``, ``BUNDLED_CREDITS``, numbers), ``data.apiTier`` (``id``,
``isCharged``), ``data.accessPermitted``, ``data.nextEpochBegins`` (ISO-8601)
and ``data.rateLimits[]`` (ignored).

Only USD is money, so only USD becomes an ``AccountBalance``. DIEM is a staked
inference-credit token, not a currency, and bundled credits are a separate
pool; both are detail lines. Balances have no denominator, so no percentage is
ever invented. The admin-only ``/billing/balance`` route is never used.

Credential: Hermes core's ``venice`` provider when it knows it, then the
``VENICE_API_KEY`` environment variable (read inside the resolver only).
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

from .api_keys import amount, get_json
from .base import AccountBalance, QuotaResult, build_unavailable, normalize_plan
from .registry import register

PROVIDER_ID = "venice"
_URL = "https://api.venice.ai/api/v1/api_keys/rate_limits"
_CORE_IDS = ("venice",)
_ENV_KEYS = ("VENICE_API_KEY",)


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


def _iso(value) -> Optional[str]:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _nonneg(value):
    number = amount(value)
    return number if number is not None and number >= 0 else None


@register(PROVIDER_ID)
def fetch_venice_quota() -> QuotaResult:
    try:
        secret = resolve_api_key()
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
    if not secret:
        return build_unavailable(PROVIDER_ID, "no-credentials")
    try:
        payload, error = get_json(_URL, secret)
        if error:
            return build_unavailable(PROVIDER_ID, error)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return build_unavailable(PROVIDER_ID, "parse-pending")
        raw = data.get("balances")
        raw = raw if isinstance(raw, dict) else {}
        usd, diem, bundled = (_nonneg(raw.get(k)) for k in ("USD", "DIEM", "BUNDLED_CREDITS"))
        permitted = data.get("accessPermitted")
        permitted = permitted if isinstance(permitted, bool) else None
        if usd is None and diem is None and bundled is None and permitted is None:
            return build_unavailable(PROVIDER_ID, "parse-pending")

        balances, details = [], []
        if usd is not None:
            balances.append(AccountBalance("USD", f"{usd:f}"))
            details.append(f"USD balance: {usd:f}")
        if diem is not None:
            details.append(f"DIEM balance: {diem:f}")
        if bundled is not None:
            details.append(f"Bundled credits: {bundled:f}")
        reset = _iso(data.get("nextEpochBegins"))
        if reset:
            details.append(f"Next epoch: {reset}")
        tier = data.get("apiTier")
        plan = normalize_plan(tier.get("id")) if isinstance(tier, dict) else None
        if permitted is not None:
            details.append("API calls available: " + ("yes" if permitted else "no"))
        details.append("DIEM and bundled credits are not currency and are not combined with USD")
        return QuotaResult(label=PROVIDER_ID, details=details, plan=plan,
                           account_balances=balances, api_calls_available=permitted)
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
