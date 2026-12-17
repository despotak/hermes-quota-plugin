"""Groq rate-limit windows, read from the headers of an opt-in 1-token call.

Groq has no balance or usage endpoint. Inference responses instead carry
rate-limit headers (https://console.groq.com/docs/rate-limits):

* ``x-ratelimit-limit-requests`` / ``-remaining-requests`` / ``-reset-requests``
  -- requests per DAY.
* ``x-ratelimit-limit-tokens`` / ``-remaining-tokens`` / ``-reset-tokens``
  -- tokens per MINUTE.

Reset values are Go duration strings (``2m59.56s``, ``7.66s``, ``1h2m3s``).

``GET /openai/v1/models`` does NOT carry them (checked against the live API;
some third-party trackers claim otherwise). Reading them therefore costs one
request: a ``max_tokens: 1`` chat completion to a small model. Because that
spends against the very limit being shown, the provider is opt-in
(``groqProbeEnabled`` / ``HERMES_QUOTA_GROQ_PROBE_ENABLED``) and reports
``opt-in-disabled`` until enabled. ``groqProbeModel`` overrides the model.

Only the daily-requests window is a ``QuotaWindow``. The per-minute token
bucket is almost always near 100 % and refills in seconds, so it would be
noise in a status bar; it is a detail line instead. ``plan`` stays unset: no
header or documented field says which tier a key is on.

Credential: Hermes core is asked first (older cores do not know ``groq``),
then the ``GROQ_API_KEY`` environment variable, read inside the resolver only.
"""
from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

from .api_keys import get_json  # noqa: F401 - kept for callers/tests that patch it
from .base import QuotaResult, QuotaWindow, build_unavailable, opt_in_flag, urlopen_no_redirect
from .registry import register

PROVIDER_ID = "groq"
_URL = "https://api.groq.com/openai/v1/chat/completions"
# A small model Groq still serves (its Llama chat models were retired); override with the groqProbeModel setting
# if Groq retires it.
_PROBE_MODEL = "openai/gpt-oss-20b"
_CORE_IDS = ("groq",)
_ENV_KEYS = ("GROQ_API_KEY",)

_UNIT_SECONDS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ns": 1e-9}
_TOKEN = re.compile(r"(\d+(?:\.\d*)?|\.\d+)(ms|us|µs|μs|ns|h|m|s)")
_MAX_SECONDS = 366 * 86400.0


def parse_duration(value) -> Optional[float]:
    """Seconds for a Go-style duration (``1h2m3s``, ``7.66s``, ``250ms``), else None.

    Unsigned only; empty, unit-less (except a bare ``0``), garbage, non-finite
    and absurdly large values are rejected rather than coerced.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 64:
        return None
    if text == "0":
        return 0.0
    pos, total = 0, 0.0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            return None
        total += float(m.group(1)) * _UNIT_SECONDS[m.group(2)]
        pos = m.end()
    if not math.isfinite(total) or total > _MAX_SECONDS:
        return None
    return total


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


def _int(value) -> Optional[int]:
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,15}", value.strip()):
        return None
    return int(value.strip())


def _bucket(headers, kind):
    """(limit, remaining, reset_seconds|None) for ``requests``/``tokens``, or None."""
    limit = _int(headers.get(f"x-ratelimit-limit-{kind}"))
    remaining = _int(headers.get(f"x-ratelimit-remaining-{kind}"))
    if limit is None or remaining is None or limit <= 0:
        return None
    return limit, min(remaining, limit), parse_duration(headers.get(f"x-ratelimit-reset-{kind}"))


def _fmt_reset(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    if seconds < 90:
        return f", resets in {seconds:.0f}s"
    if seconds < 5400:
        return f", resets in {seconds / 60:.0f}m"
    return f", resets in {seconds / 3600:.1f}h"


def _settings() -> dict:
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly() or {}
        entries = (config.get("plugins") or {}).get("entries") or {}
        settings = (entries.get("quota") or {}).get("settings") or {}
        return settings if isinstance(settings, dict) else {}
    except Exception:  # noqa: BLE001 - config is optional
        return {}


def probe_enabled() -> bool:
    """Opt-in: reading Groq's limits costs one (1-token) request against them."""
    env = os.environ.get("HERMES_QUOTA_GROQ_PROBE_ENABLED", "").strip().lower()
    if env in {"1", "true", "yes", "on"}:
        return True
    if env in {"0", "false", "no", "off"}:
        return False
    return opt_in_flag(_settings().get("groqProbeEnabled"))


def _probe(secret: str, model: str, timeout: float = 10.0) -> tuple[dict, Optional[str]]:
    """POST one 1-token completion; return (lower-cased headers, safe reason).

    Groq states its limits only in ``x-ratelimit-*`` headers on inference
    responses; GET /models carries none (checked against the live API). A 429
    still carries the headers, so it is read rather than treated as a failure.
    """
    body = json.dumps({"model": model, "max_tokens": 1,
                       "messages": [{"role": "user", "content": "."}]}).encode()
    req = urllib.request.Request(_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {secret}", "Content-Type": "application/json",
        "Accept": "application/json", "User-Agent": "hermes-quota-plugin"})
    try:
        with urlopen_no_redirect(req, timeout=timeout) as resp:
            resp.read(64 * 1024)
            return {k.lower(): v for k, v in resp.headers.items()}, None
    except urllib.error.HTTPError as exc:
        headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        code = exc.code
        if exc.fp is not None:
            exc.close()
        if code == 429:
            return headers, None
        return {}, "auth-failed" if code == 401 else f"http-{code}"
    except TimeoutError:
        return {}, "timeout"
    except Exception:  # noqa: BLE001
        return {}, "fetch-error"


@register(PROVIDER_ID)
def fetch_groq_quota() -> QuotaResult:
    if not probe_enabled():
        return build_unavailable(PROVIDER_ID, "opt-in-disabled")
    try:
        secret = resolve_api_key()
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
    if not secret:
        return build_unavailable(PROVIDER_ID, "no-credentials")
    try:
        model = _settings().get("groqProbeModel")
        model = model.strip() if isinstance(model, str) and model.strip() else _PROBE_MODEL
        headers, error = _probe(secret, model)
        if error:
            return build_unavailable(PROVIDER_ID, error)
        now = datetime.now(timezone.utc)
        windows, details = [], []
        daily = _bucket(headers, "requests")
        if daily:
            limit, remaining, reset = daily
            reset_at = None
            if reset is not None:
                reset_at = (now + timedelta(seconds=reset)).isoformat(timespec="seconds")
            windows.append(QuotaWindow(label="Daily requests",
                                       used_percent=round((limit - remaining) * 100.0 / limit, 2),
                                       reset_at=reset_at))
            details.append(f"Daily requests: {remaining}/{limit} remaining{_fmt_reset(reset)}")
        minute = _bucket(headers, "tokens")
        if minute:
            limit, remaining, reset = minute
            details.append(f"Tokens per minute: {remaining}/{limit} remaining{_fmt_reset(reset)}")
        if not windows:
            return build_unavailable(PROVIDER_ID, "parse-pending")
        details.append("Rate limits read from response headers; Groq exposes no balance endpoint")
        return QuotaResult(label=PROVIDER_ID, windows=windows, details=details)
    except Exception:  # noqa: BLE001
        return build_unavailable(PROVIDER_ID, "fetch-error")
