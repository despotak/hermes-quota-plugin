"""Novita AI account balance.

``GET https://api.novita.ai/openapi/v1/billing/balance/detail`` with a Bearer
key (https://docs.novita.ai/api-reference/basic-get-user-balance). Every field
is a string in units of 1/10000 USD (``10000`` == $1.00): ``availableBalance``,
``cashBalance``, ``creditLimit``, ``pendingCharges``, ``outstandingInvoices``.

The headline is ``availableBalance``; the other fields are detail lines
(credit limit and outstanding invoices only when non-zero). A balance has no
denominator, so no percentage is invented, and a missing or non-numeric
``availableBalance`` is ``parse-pending``, never zero. Novita is prepaid
pay-as-you-go, so a successful read is labelled ``PAYG_PLAN``.

Credential: Hermes core is tried first if it knows ``novita``, then the
``NOVITA_API_KEY`` environment variable, read inside the resolver only.
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Optional

from .api_keys import amount, get_json
from .base import PAYG_PLAN, AccountBalance, QuotaResult, build_unavailable
from .registry import register

PROVIDER_ID = "novita"
_URL = "https://api.novita.ai/openapi/v1/billing/balance/detail"
_CORE_IDS = ("novita", "novita-ai")
_ENV_KEYS = ("NOVITA_API_KEY",)
_UNIT = Decimal(10000)
_CENT = Decimal("0.01")
_DETAILS = (
    ("cashBalance", "Cash balance", False),
    ("creditLimit", "Credit limit", True),
    ("pendingCharges", "Pending charges", False),
    ("outstandingInvoices", "Outstanding invoices", True),
)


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


def _usd(value) -> Optional[Decimal]:
    """Wire units (1/10000 USD) -> USD, rounded to cents; None if not numeric."""
    raw = amount(value)
    if raw is None:
        return None
    return (raw / _UNIT).quantize(_CENT)


@register(PROVIDER_ID)
def fetch_novita_quota() -> QuotaResult:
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
        if not isinstance(payload, dict):
            return build_unavailable(PROVIDER_ID, "parse-pending")
        total = _usd(payload.get("availableBalance"))
        if total is None:
            return build_unavailable(PROVIDER_ID, "parse-pending")
        details = []
        for key, label, only_nonzero in _DETAILS:
            value = _usd(payload.get(key))
            if value is None or (only_nonzero and value == 0):
                continue
            details.append(f"{label}: {value:f} USD")
        details.append("Account balance; Novita reports amounts in 1/10000 USD")
        return QuotaResult(label=PROVIDER_ID, details=details, plan=PAYG_PLAN,
                           account_balances=[AccountBalance("USD", f"{total:f}")])
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
