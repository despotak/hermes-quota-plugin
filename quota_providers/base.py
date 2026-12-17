"""Shared types + helpers for quota fetchers (quota plugin, standalone)."""

from __future__ import annotations

import email.utils
import math
import threading
import urllib.error
import urllib.request
import time
from dataclasses import dataclass, field
from typing import Optional, Union


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so a bearer credential is never replayed to another host.

    ``urllib``'s default ``HTTPRedirectHandler`` re-sends the ``Authorization``
    and ``Cookie`` headers to the redirect target, so a 302 from a provider
    endpoint would hand the credential to whichever host named in ``Location``.
    Every authenticated provider request must go through :func:`urlopen_no_redirect`.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ARG002
        return None


#: Opener that never follows a redirect. Use instead of ``urllib.request.urlopen``
#: for every request that carries a credential.
_open_no_redirect = urllib.request.build_opener(NoRedirectHandler()).open

#: Hold applied when a provider answers 429 without a usable ``Retry-After``.
DEFAULT_RETRY_AFTER_S = 10 * 60
#: Upper bound on any hold: a hostile or buggy header must not park a row for days.
MAX_RETRY_AFTER_S = 60 * 60


def parse_retry_after(value: object, now: Optional[float] = None) -> Optional[float]:
    """Seconds to wait from a ``Retry-After`` header (delta-seconds or HTTP-date).

    Returns ``None`` for a missing, malformed, non-finite or already-elapsed
    value so callers fall back to :data:`DEFAULT_RETRY_AFTER_S`; a valid value
    is capped at :data:`MAX_RETRY_AFTER_S`.
    """
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        return None
    text = value.strip()
    seconds: Optional[float] = None
    if text.isascii() and text.replace(".", "", 1).isdigit():
        seconds = float(text)
    else:
        try:
            when = email.utils.parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            from datetime import timezone
            when = when.replace(tzinfo=timezone.utc)
        seconds = when.timestamp() - (time.time() if now is None else now)
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        return None
    return min(seconds, float(MAX_RETRY_AFTER_S))


# A provider fetcher runs on one worker thread and reports 429s through plain
# ``(payload, reason)`` returns, so the hint travels out-of-band on the thread
# instead of widening every fetcher's return shape.
_hint = threading.local()


def note_retry_after(seconds: Optional[float]) -> None:
    """Record that this thread's provider was rate-limited (longest hint wins)."""
    wait = DEFAULT_RETRY_AFTER_S if seconds is None else min(float(seconds), float(MAX_RETRY_AFTER_S))
    current = getattr(_hint, "seconds", None)
    _hint.seconds = wait if current is None else max(current, wait)


def note_http_error(exc: BaseException) -> None:
    """Capture ``Retry-After`` from an ``HTTPError`` that answered 429."""
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
        headers = getattr(exc, "headers", None)
        note_retry_after(parse_retry_after(headers.get("Retry-After") if headers else None))


def reset_retry_after() -> None:
    _hint.seconds = None


def take_retry_after() -> Optional[float]:
    """Seconds noted on this thread since :func:`reset_retry_after`, if any."""
    return getattr(_hint, "seconds", None)


def urlopen_no_redirect(*args, **kwargs):
    """``urlopen`` that never follows redirects and notes 429 ``Retry-After``."""
    try:
        return _open_no_redirect(*args, **kwargs)
    except urllib.error.HTTPError as exc:
        note_http_error(exc)
        raise


@dataclass
class QuotaWindow:
    """One billing window (session / weekly / monthly) for a provider."""

    label: str
    used_percent: Optional[float] = None  # provider-reported *used* fraction 0..100
    reset_at: Optional[str] = None  # ISO-8601 UTC timestamp

    def remaining_pct(self) -> Optional[int]:
        if self.used_percent is None:
            return None
        try:
            rem = 100.0 - float(self.used_percent)
        except (TypeError, ValueError):
            return None
        rem = max(0.0, min(100.0, rem))
        return int(round(rem))


@dataclass
class AccountBalance:
    """Account money, not a key cap or a percentage denominator.

    Decimal strings preserve the precision returned by the provider.
    """

    currency: str
    total_balance: str
    granted_balance: Optional[str] = None
    topped_up_balance: Optional[str] = None


@dataclass
class QuotaAccount:
    """One additional account for a provider (e.g. a second Claude login).

    Rendered as its own row — keyed ``<provider_id>:<id>`` by the cache — so
    one account's failure never masks another's windows. ``id`` is a stable,
    user-chosen identifier; ``label`` is its display name. Everything else
    mirrors a :class:`QuotaResult` so the existing render paths need no
    account-specific code.
    """

    id: str
    label: str = ""
    windows: list[QuotaWindow] = field(default_factory=list)
    plan: Optional[str] = None
    unavailable_reason: Optional[str] = None
    details: list[str] = field(default_factory=list)

    def has_data(self) -> bool:
        return (bool(self.windows) or bool(self.details)) and self.unavailable_reason is None


#: Prefix the cache gives an account row that has no usable user ``id`` (a
#: malformed entry, or a fetcher that omitted one). It is only a hint: the
#: cache still disambiguates any real collision with a deterministic suffix, so
#: a generated row and a configured row can never silently hide each other.
GENERATED_ACCOUNT_ID_PREFIX = "__invalid-"


@dataclass
class QuotaResult:
    """Normalized quota for one provider, ready to cache."""

    label: str
    windows: list[QuotaWindow] = field(default_factory=list)
    plan: Optional[str] = None
    unavailable_reason: Optional[str] = None
    # Extra provider facts shown under the windows in the widget (e.g. Codex
    # "Credits balance: $12.50", "You have 2 resets banked").
    details: list[str] = field(default_factory=list)
    account_balances: list[AccountBalance] = field(default_factory=list)
    api_calls_available: Optional[bool] = None
    # Additional provider accounts: Claude uses QuotaAccount rows with stable IDs;
    # Codex uses nested QuotaResult records for saved-account display.
    accounts: list[Union[QuotaAccount, QuotaResult]] = field(default_factory=list)
    # Explicit label for legacy single-account provider records (Codex).
    account_label: Optional[str] = None
    # Epoch seconds: when the provider answered 429, do not call it again
    # before this. ``None`` lets the cache use the Retry-After seen on the
    # request, or the default hold.
    retry_after: Optional[float] = None

    def has_data(self) -> bool:
        return (
            bool(self.windows)
            or bool(self.details)
            or bool(self.account_balances)
            or any(a.has_data() for a in self.accounts)
        ) and self.unavailable_reason is None


#: Plan label for vendors that only sell prepaid, pay-as-you-go API access.
#: This is a product fact (they have no tiers or subscriptions), not a guess,
#: but it is only claimed once a balance fetch has actually succeeded, so an
#: unavailable card never asserts it.
PAYG_PLAN = "Pay-as-you-go"


def normalize_plan(value: object, limit: int = 40) -> Optional[str]:
    """Clean a vendor plan string for display.

    Strips and bounds it, and renders an all-lower or all-upper word such as
    ``free`` / ``FREE`` as ``Free``. Mixed-case labels (``Max 5x``, ``Plus``),
    acronyms of up to three letters and anything containing digits are left exactly as the vendor sent them.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()[:limit].strip()
    if not text:
        return None
    # Short all-caps words (EDU, API) read as acronyms and stay as sent.
    if text.isalpha() and (text.islower() or (text.isupper() and len(text) > 3)):
        return text.capitalize()
    return text


def build_unavailable(
    label: str,
    reason: str,
    details: Optional[list[str]] = None,
) -> QuotaResult:
    """Unavailable record; optional details carry per-credential diagnostics."""
    return QuotaResult(
        label=label,
        windows=[],
        plan=None,
        unavailable_reason=reason,
        details=details or [],
    )


def opt_in_flag(value: object) -> bool:
    """Strictly parse a boolean-ish opt-in setting.

    ``bool("false")`` is True, so a YAML/JSON value written as the *string*
    ``"false"`` — or ``"no"``, ``"0"``, ``"off"`` — read as an opt-IN. For
    ``grokEnabled`` that means reading and shipping browser session cookies
    after the user explicitly opted out. Only a real bool, or one of the
    recognised affirmative strings, enables a sensitive source.

    Mirrors the allow/deny sets the env-var path in ``grok._grok_enabled``
    and ``minimax._video_enabled`` already use.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False
class Deadline:
    """Monotonic budget for serial requests and retry/backoff scheduling.

    ``quota_cache.REFRESH_BUDGET_S`` (20s) limits how long a cache refresh
    waits for the provider workers; unfinished providers are recorded as
    ``timeout``. The cache uses daemon workers and cannot cancel a request that
    is still blocked in I/O.

    ``slice()`` caps the timeout passed to the next request, but this is not a
    hard wall-clock deadline for that request. In particular, ``urllib``'s
    socket timeout limits an individual blocking socket operation/inactivity;
    a peer that keeps trickling bytes can keep ``response.read()`` alive beyond
    the remaining budget. Do not treat this class as request cancellation.
    It prevents starting work with no budget left and reduces serial request
    and retry timeouts; it does not bound an active trickling response.
    """

    def __init__(self, budget: float, clock=None) -> None:
        # Resolved at call time, not bound as a default argument, so a test can
        # patch time.monotonic after import and still drive the clock.
        self._clock = clock if clock is not None else time.monotonic
        self._expires = self._clock() + max(0.0, float(budget))

    def remaining(self) -> float:
        """Seconds left, never negative."""
        return max(0.0, self._expires - self._clock())

    def expired(self) -> bool:
        return self.remaining() <= 0.0

    def slice(self, cap: float) -> float:
        """The timeout to hand the next request: the smaller of ``cap`` and
        what is left. Returns 0.0 once spent, which fails fast rather than
        blocking for the full per-request timeout."""
        return min(float(cap), self.remaining())
