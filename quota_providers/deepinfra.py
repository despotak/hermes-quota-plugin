"""DeepInfra prepaid account balance and month-to-date spend.

Two read-only Bearer-key GETs on ``https://api.deepinfra.com``:

* ``/payment/checklist`` -> ``stripe_balance`` (signed ledger; negative means
  funds ready to spend, positive means money owed) and ``recent`` (usage
  accrued since the most recent invoice, not yet debited from the ledger).
* ``/payment/usage?from=YYYY.MM`` -> ``months[].total_cost`` in integer CENTS.

Balance formula (the one DeepInfra's own Billing page shows as "Prepaid
Credits"): ``balance = -(stripe_balance + recent)``, both in dollars. Negative
means money owed; it is shown as-is, never clamped. Model-scoped credits
(``scoped_credits``) are separate wallets and are deliberately not added in.
If either amount is missing or non-numeric the fetch reports ``parse-pending``
rather than substituting zero. Spend is a secondary detail: if the usage call
fails, the balance is still reported.
"""
from datetime import datetime, timezone
from decimal import Decimal

from .api_keys import amount, get_json, resolve_api_key
from .base import PAYG_PLAN, AccountBalance, QuotaResult, build_unavailable
from .registry import register

_BASE = "https://api.deepinfra.com/payment"


def _month_spend(payload, period):
    """Month-to-date spend in dollars, or None when the shape is unexpected."""
    months = payload.get("months") if isinstance(payload, dict) else None
    if not isinstance(months, list):
        return None
    for row in months:
        if isinstance(row, dict) and row.get("period") == period:
            cents = amount(row.get("total_cost"))
            return None if cents is None else cents / Decimal(100)
    # No row for the current month yet means nothing has been billed.
    return Decimal(0)


@register("deepinfra")
def fetch_deepinfra_quota() -> QuotaResult:
    try:
        secret = resolve_api_key("deepinfra")
    except (ImportError, RuntimeError):  # noqa: BLE001 - missing core / locked credential store
        return build_unavailable("deepinfra", "no-credentials")
    except Exception:  # noqa: BLE001
        return build_unavailable("deepinfra", "fetch-error")
    if not secret:
        return build_unavailable("deepinfra", "no-credentials")
    try:
        payload, error = get_json(f"{_BASE}/checklist", secret)
        if error:
            return build_unavailable("deepinfra", error)
        if not isinstance(payload, dict):
            return build_unavailable("deepinfra", "parse-pending")
        ledger, recent = amount(payload.get("stripe_balance")), amount(payload.get("recent"))
        if ledger is None or recent is None:
            return build_unavailable("deepinfra", "parse-pending")
        balance = -(ledger + recent)
        details = ["Prepaid credits: " + f"{balance:.2f} USD"]
        period = datetime.now(timezone.utc).strftime("%Y.%m")
        usage, usage_error = get_json(f"{_BASE}/usage?from={period}", secret)
        spend = None if usage_error else _month_spend(usage, period)
        if spend is not None:
            details.append(f"Month-to-date spend ({period}): {spend:.2f} USD")
        details.append("Direct API account balance (native credential); model-scoped credits are not included")
        return QuotaResult(label="deepinfra", details=details, plan=PAYG_PLAN,
                           account_balances=[AccountBalance("USD", f"{balance:f}")])
    except Exception:
        return build_unavailable("deepinfra", "fetch-error")
