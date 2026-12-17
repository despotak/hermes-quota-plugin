"""Public vendor status pages: is the *service* up, independent of your quota.

Credential-free. Every page here is an Atlassian-Statuspage-compatible public
JSON API (``/api/v2/status.json`` and, where one component matters more than the
whole page, ``/api/v2/summary.json``). The result lives in the cache file under
its own top-level ``service_status`` key, never inside a provider row, so a
status failure cannot touch a quota number::

    "service_status": {
      "anthropic": {"indicator": "major", "description": "Partial outage",
                    "checked_at": "2026-12-17T12:00:00+00:00",
                    "url": "https://status.claude.com"}
    }

``indicator`` is Statuspage's vocabulary: none | minor | major | critical.

Disable with ``hermes config set plugins.entries.quota.settings.statusPagesEnabled false``
or ``HERMES_QUOTA_STATUS_PAGES_ENABLED=0`` (the environment wins).

Only pages whose JSON endpoint was fetched successfully are listed. Checked
2026-12-17 and left out: status.openrouter.ai (403 to non-browsers),
status.deepseek.com (no Statuspage API), status.x.ai (Cloudflare challenge),
status.mistral.ai (works, but the plugin has no Mistral provider to attach it to).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlparse

from .base import urlopen_no_redirect

logger = logging.getLogger(__name__)

# provider id -> page. ``components`` narrows the verdict to the parts of the
# vendor this plugin's quota actually covers (an unrelated GitHub Actions outage
# is not a Copilot outage); with none, the page-level indicator is used.
# ``anthropic`` is status.anthropic.com, which redirects to status.claude.com.
STATUS_PAGES: dict[str, dict[str, Any]] = {
    "anthropic": {
        "name": "Anthropic",
        "url": "https://status.claude.com",
        "components": ("claude.ai", "Claude API (api.anthropic.com)", "Claude Code"),
    },
    "openai-codex": {"name": "OpenAI", "url": "https://status.openai.com"},
    "copilot": {
        "name": "Copilot",
        "url": "https://www.githubstatus.com",
        "components": ("Copilot",),
    },
    "elevenlabs": {"name": "ElevenLabs", "url": "https://status.elevenlabs.io"},
    "mistral": {"name": "Mistral", "url": "https://status.mistral.ai"},
    "groq": {"name": "Groq", "url": "https://groqstatus.com"},
}

INDICATORS = ("none", "minor", "major", "critical")
MIN_INTERVAL_S = 5 * 60          # fetch each page at most this often
MAX_AGE_S = 30 * 60              # an entry older than this is not shown
FETCH_TIMEOUT_S = 4.0
_MAX_BYTES = 1_000_000
_ENV = "HERMES_QUOTA_STATUS_PAGES_ENABLED"

# Statuspage component status -> (indicator, human text)
_COMPONENT = {
    "degraded_performance": ("minor", "Degraded performance"),
    "partial_outage": ("major", "Partial outage"),
    "major_outage": ("critical", "Major outage"),
}


def status_pages_enabled() -> bool:
    """Default ON; env var first, then ``plugins.entries.quota.settings``."""
    value = os.environ.get(_ENV, "").strip().lower()
    if value in {"0", "false", "no", "off"}:
        return False
    if value in {"1", "true", "yes", "on"}:
        return True
    try:
        from hermes_cli.config import load_config_readonly
        config = load_config_readonly() or {}
        entries = (config.get("plugins") or {}).get("entries") or {}
        settings = (entries.get("quota") or {}).get("settings") or {}
        if "statusPagesEnabled" in settings:
            raw = settings["statusPagesEnabled"]
            if isinstance(raw, str):
                return raw.strip().lower() not in {"0", "false", "no", "off"}
            return bool(raw)
    except Exception:
        pass
    return True


def _get_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "hermes-quota-plugin"})
    # No redirects: the URLs are constants, so a 3xx means the page moved.
    with urlopen_no_redirect(req, timeout=timeout) as resp:
        return json.loads(resp.read(_MAX_BYTES).decode("utf-8"))


def _verdict(page: dict[str, Any], status_doc: Any, summary_doc: Any) -> Optional[tuple[str, str]]:
    """(indicator, description) from the fetched documents, or None if malformed."""
    components = page.get("components")
    if components:
        rows = summary_doc.get("components") if isinstance(summary_doc, dict) else None
        if isinstance(rows, list):
            worst: Optional[tuple[int, str, str]] = None
            seen = False
            for row in rows:
                if not isinstance(row, dict) or row.get("name") not in components:
                    continue
                seen = True
                hit = _COMPONENT.get(row.get("status"))
                if hit and (worst is None or INDICATORS.index(hit[0]) > worst[0]):
                    worst = (INDICATORS.index(hit[0]), hit[0], hit[1])
            if seen:
                return (worst[1], worst[2]) if worst else ("none", "Operational")
        # Component list absent or renamed upstream: fall back to the page.
    if not isinstance(status_doc, dict):
        return None
    status = status_doc.get("status")
    if not isinstance(status, dict) or status.get("indicator") not in INDICATORS:
        return None
    description = status.get("description")
    return status["indicator"], description.strip()[:120] if isinstance(description, str) else ""


def fetch_page(pid: str, timeout: float = FETCH_TIMEOUT_S,
               get: Callable[[str, float], Any] = _get_json,
               now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """One provider's status entry, or None on any failure (never raises)."""
    page = STATUS_PAGES.get(pid)
    if not page:
        return None
    try:
        base = page["url"].rstrip("/")
        status_doc = get(f"{base}/api/v2/status.json", timeout)
        summary_doc = get(f"{base}/api/v2/summary.json", timeout) if page.get("components") else None
        verdict = _verdict(page, status_doc, summary_doc)
        if verdict is None:
            return None
        return {
            "indicator": verdict[0],
            "description": verdict[1],
            "checked_at": (now or datetime.now(timezone.utc)).isoformat(),
            "url": page["url"],
        }
    except Exception:
        logger.debug("status_pages ▸ %s fetch failed", pid, exc_info=True)
        return None


def _age(entry: Any, now: datetime) -> Optional[float]:
    try:
        stamp = datetime.fromisoformat(entry["checked_at"])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (now - stamp).total_seconds()
    except Exception:
        return None


def _valid(pid: str, entry: Any) -> bool:
    return (isinstance(entry, dict) and pid in STATUS_PAGES
            and entry.get("indicator") in INDICATORS
            and isinstance(entry.get("description"), str)
            and isinstance(entry.get("url"), str)
            and urlparse(entry["url"]).scheme == "https")


def normalize(raw: Any, now: Optional[datetime] = None) -> dict[str, dict[str, Any]]:
    """Keep only well-formed, still-fresh entries (cache or hand-edited input)."""
    now = now or datetime.now(timezone.utc)
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for pid, entry in raw.items():
        if not _valid(pid, entry):
            continue
        age = _age(entry, now)
        if age is None or age > MAX_AGE_S:
            continue
        out[pid] = {k: entry[k] for k in ("indicator", "description", "checked_at", "url")}
    return out


def refresh(previous: Any, provider_ids: Iterable[str], *,
            timeout: float = FETCH_TIMEOUT_S,
            get: Callable[[str, float], Any] = _get_json,
            now: Optional[datetime] = None) -> dict[str, dict[str, Any]]:
    """New ``service_status`` map. Reuses an entry younger than 5 minutes and
    keeps a previous entry (up to 30 min) when a fetch fails. Never raises."""
    now = now or datetime.now(timezone.utc)
    old = normalize(previous, now)
    wanted = [p for p in dict.fromkeys(provider_ids) if p in STATUS_PAGES]
    result: dict[str, dict[str, Any]] = {}
    todo: list[str] = []
    for pid in wanted:
        age = _age(old.get(pid), now) if pid in old else None
        if age is not None and 0 <= age < MIN_INTERVAL_S:
            result[pid] = old[pid]
        else:
            todo.append(pid)
    fetched: dict[str, Optional[dict[str, Any]]] = {}

    def work(pid: str) -> None:
        try:
            fetched[pid] = fetch_page(pid, timeout, get, now)
        except Exception:
            fetched[pid] = None

    threads = [threading.Thread(target=work, args=(p,), daemon=True) for p in todo]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 1.0)
    for pid in todo:
        entry = fetched.get(pid) or old.get(pid)
        if entry:
            result[pid] = entry
    return result


def degraded(service_status: Any, now: Optional[datetime] = None) -> dict[str, dict[str, Any]]:
    """Fresh entries whose indicator is not ``none``."""
    return {pid: e for pid, e in normalize(service_status, now).items() if e["indicator"] != "none"}


def display_name(pid: str) -> str:
    return str(STATUS_PAGES.get(pid, {}).get("name") or pid)


def host(url: str) -> str:
    return urlparse(url).netloc
