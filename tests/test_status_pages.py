"""Public vendor status pages: fetcher, cache round trip, CLI line.

Offline: every HTTP call is a stub. The contract that matters most is the
failure domain - a status fetch can fail in any way without touching a quota row.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_stub = types.ModuleType("hermes_constants")
_stub.get_hermes_home = lambda: Path(os.environ.get("HERMES_HOME") or tempfile.gettempdir())
sys.modules.setdefault("hermes_constants", _stub)
_pkg = types.ModuleType("quota_plugin_status_test")
_pkg.__path__ = [str(ROOT)]
sys.modules["quota_plugin_status_test"] = _pkg

sp = importlib.import_module("quota_plugin_status_test.quota_providers.status_pages")
qc = importlib.import_module("quota_plugin_status_test.quota_cache")
cmds = importlib.import_module("quota_plugin_status_test.commands")
from quota_plugin_status_test.quota_providers.base import QuotaResult, QuotaWindow  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


def page_doc(indicator="none", description="All Systems Operational"):
    return {"page": {}, "status": {"indicator": indicator, "description": description}}


def summary_doc(**statuses):
    return {"components": [{"name": n, "status": s} for n, s in statuses.items()]}


def fake_get(docs, calls=None):
    def get(url, timeout):
        if calls is not None:
            calls.append(url)
        doc = docs[url.rsplit("/", 1)[1].split(".")[0]]
        if isinstance(doc, Exception):
            raise doc
        return doc
    return get


class FetchPageTest(unittest.TestCase):
    def test_page_level_indicators(self):
        for indicator in ("none", "minor", "major", "critical"):
            entry = sp.fetch_page("elevenlabs", get=fake_get({"status": page_doc(indicator, "x")}), now=NOW)
            self.assertEqual(entry["indicator"], indicator)
            self.assertEqual(entry["description"], "x")
            self.assertEqual(entry["url"], "https://status.elevenlabs.io")
            self.assertEqual(entry["checked_at"], NOW.isoformat())

    def test_component_verdict_ignores_unrelated_components(self):
        docs = {"status": page_doc("major", "Partial System Outage"),
                "summary": summary_doc(Copilot="operational", Actions="major_outage")}
        self.assertEqual(sp.fetch_page("copilot", get=fake_get(docs), now=NOW)["indicator"], "none")
        docs["summary"] = summary_doc(Copilot="partial_outage", Actions="operational")
        entry = sp.fetch_page("copilot", get=fake_get(docs), now=NOW)
        self.assertEqual((entry["indicator"], entry["description"]), ("major", "Partial outage"))
        docs["summary"] = summary_doc(Copilot="major_outage")
        self.assertEqual(sp.fetch_page("copilot", get=fake_get(docs), now=NOW)["indicator"], "critical")
        docs["summary"] = summary_doc(Copilot="degraded_performance")
        self.assertEqual(sp.fetch_page("copilot", get=fake_get(docs), now=NOW)["indicator"], "minor")

    def test_worst_tracked_component_wins(self):
        docs = {"status": page_doc(), "summary": summary_doc(
            **{"claude.ai": "degraded_performance", "Claude Code": "major_outage"})}
        self.assertEqual(sp.fetch_page("anthropic", get=fake_get(docs), now=NOW)["indicator"], "critical")

    def test_renamed_components_fall_back_to_page_indicator(self):
        docs = {"status": page_doc("minor", "Minor"), "summary": summary_doc(Other="operational")}
        self.assertEqual(sp.fetch_page("copilot", get=fake_get(docs), now=NOW)["indicator"], "minor")

    def test_malformed_documents_yield_nothing(self):
        for bad in ({}, [], "x", {"status": {}}, {"status": {"indicator": "weird"}},
                    {"status": {"indicator": 3}}, None):
            self.assertIsNone(sp.fetch_page("elevenlabs", get=fake_get({"status": bad}), now=NOW), bad)

    def test_network_errors_yield_nothing(self):
        for exc in (TimeoutError("t"), OSError("down"), json.JSONDecodeError("bad", "", 0)):
            self.assertIsNone(sp.fetch_page("elevenlabs", get=fake_get({"status": exc}), now=NOW))

    def test_unknown_provider(self):
        self.assertIsNone(sp.fetch_page("nope", get=fake_get({}), now=NOW))

    def test_every_configured_url_is_https(self):
        for pid, page in sp.STATUS_PAGES.items():
            self.assertTrue(page["url"].startswith("https://"), pid)


class RefreshTest(unittest.TestCase):
    def docs(self, indicator):
        return {"status": page_doc(indicator, indicator)}

    def test_reuses_entry_within_five_minutes(self):
        calls = []
        first = sp.refresh({}, ["elevenlabs"], get=fake_get(self.docs("minor"), calls), now=NOW)
        self.assertEqual(len(calls), 1)
        later = NOW + timedelta(minutes=4, seconds=59)
        again = sp.refresh(first, ["elevenlabs"], get=fake_get(self.docs("critical"), calls), now=later)
        self.assertEqual(len(calls), 1)  # no second request
        self.assertEqual(again["elevenlabs"]["indicator"], "minor")
        after = NOW + timedelta(minutes=5, seconds=1)
        third = sp.refresh(first, ["elevenlabs"], get=fake_get(self.docs("critical"), calls), now=after)
        self.assertEqual(len(calls), 2)
        self.assertEqual(third["elevenlabs"]["indicator"], "critical")

    def test_failed_fetch_keeps_recent_entry_then_drops_it(self):
        first = sp.refresh({}, ["elevenlabs"], get=fake_get(self.docs("major")), now=NOW)
        down = {"status": TimeoutError()}
        kept = sp.refresh(first, ["elevenlabs"], get=fake_get(down), now=NOW + timedelta(minutes=10))
        self.assertEqual(kept["elevenlabs"]["indicator"], "major")
        gone = sp.refresh(first, ["elevenlabs"], get=fake_get(down), now=NOW + timedelta(minutes=31))
        self.assertEqual(gone, {})

    def test_only_requested_known_providers(self):
        calls = []
        out = sp.refresh({}, ["elevenlabs", "nope"], get=fake_get(self.docs("none"), calls), now=NOW)
        self.assertEqual(list(out), ["elevenlabs"])
        self.assertEqual(len(calls), 1)

    def test_normalize_drops_garbage(self):
        good = sp.refresh({}, ["elevenlabs"], get=fake_get(self.docs("minor")), now=NOW)["elevenlabs"]
        raw = {"elevenlabs": good, "nope": good, "copilot": {**good, "indicator": "bogus"},
               "anthropic": {**good, "url": "http://insecure.example"}, "openai-codex": "str"}
        self.assertEqual(list(sp.normalize(raw, NOW)), ["elevenlabs"])
        self.assertEqual(sp.normalize("x", NOW), {})
        self.assertEqual(sp.normalize(raw, NOW + timedelta(hours=1)), {})

    def test_degraded_excludes_operational(self):
        out = sp.refresh({}, ["elevenlabs", "openai-codex"], now=NOW, get=fake_get(self.docs("none")))
        self.assertEqual(sp.degraded(out, NOW), {})


class SettingTest(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get("HERMES_QUOTA_STATUS_PAGES_ENABLED")

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("HERMES_QUOTA_STATUS_PAGES_ENABLED", None)
        else:
            os.environ["HERMES_QUOTA_STATUS_PAGES_ENABLED"] = self._prev

    def test_env_override(self):
        for value in ("0", "false", "off", "No"):
            os.environ["HERMES_QUOTA_STATUS_PAGES_ENABLED"] = value
            self.assertFalse(sp.status_pages_enabled(), value)
        for value in ("1", "true", "on"):
            os.environ["HERMES_QUOTA_STATUS_PAGES_ENABLED"] = value
            self.assertTrue(sp.status_pages_enabled(), value)

    def test_default_on(self):
        os.environ.pop("HERMES_QUOTA_STATUS_PAGES_ENABLED", None)
        self.assertTrue(sp.status_pages_enabled())


class SweepTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("HERMES_HOME", "HERMES_QUOTA_STATUS_PAGES_ENABLED")}
        os.environ["HERMES_HOME"] = self._tmp.name
        os.environ.pop("HERMES_QUOTA_STATUS_PAGES_ENABLED", None)
        self._fetch = sp.fetch_page
        self._fetchers = qc.PROVIDER_FETCHERS
        qc.PROVIDER_FETCHERS = {
            "elevenlabs": lambda: QuotaResult(label="elevenlabs", windows=[QuotaWindow(label="m", used_percent=10.0)]),
            "copilot": lambda: QuotaResult(label="copilot", unavailable_reason="no-credentials"),
        }

    def tearDown(self):
        sp.fetch_page = self._fetch
        qc.PROVIDER_FETCHERS = self._fetchers
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def disk(self):
        return json.loads((Path(self._tmp.name) / "quota_cache.json").read_text())

    def test_cache_round_trip_and_unconfigured_vendor_skipped(self):
        seen = []

        def fake(pid, timeout=4.0, get=None, now=None):
            seen.append(pid)
            return {"indicator": "major", "description": "Partial outage",
                    "checked_at": datetime.now(timezone.utc).isoformat(), "url": "https://status.elevenlabs.io"}

        sp.fetch_page = fake
        cache = qc.refresh_quota_cache()
        self.assertEqual(seen, ["elevenlabs"])  # copilot has no credentials
        self.assertEqual(self.disk()["service_status"], cache["service_status"])
        self.assertEqual(qc.read_quota_cache()["service_status"]["elevenlabs"]["indicator"], "major")
        # A second sweep inside five minutes reuses it: no new request.
        qc.refresh_quota_cache()
        self.assertEqual(seen, ["elevenlabs"])
        # The CLI JSON carries it, normalized.
        self.assertIn("elevenlabs", json.loads(cmds._render_quota_json())["service_status"])

    def test_status_failure_never_touches_quota_rows(self):
        def boom(*a, **k):
            raise RuntimeError("status exploded")

        sp.fetch_page = boom
        cache = qc.refresh_quota_cache()
        row = cache["providers"]["elevenlabs"]
        self.assertIsNone(row["unavailable_reason"])
        self.assertEqual(row["windows"][0]["used_percent"], 10.0)
        self.assertEqual(cache["service_status"], {})

    def test_disabled_makes_no_requests_and_clears(self):
        os.environ["HERMES_QUOTA_STATUS_PAGES_ENABLED"] = "0"
        sp.fetch_page = lambda *a, **k: self.fail("fetched while disabled")
        cache = qc.refresh_quota_cache()
        self.assertEqual(cache["service_status"], {})
        self.assertIn("elevenlabs", cache["providers"])


class CliLineTest(unittest.TestCase):
    def test_degraded_service_line(self):
        now = datetime.now(timezone.utc).isoformat()
        cache = {"service_status": {
            "anthropic": {"indicator": "major", "description": "Partial outage", "checked_at": now,
                          "url": "https://status.claude.com"},
            "elevenlabs": {"indicator": "none", "description": "ok", "checked_at": now,
                           "url": "https://status.elevenlabs.io"}}}
        lines = cmds._service_status_lines(cache, "")
        self.assertEqual(len(lines), 1)
        self.assertIn("Anthropic", lines[0])
        self.assertIn("Partial outage", lines[0])
        self.assertIn("status.claude.com", lines[0])
        self.assertEqual(cmds._service_status_lines(cache, "elevenlabs"), [])
        self.assertEqual(len(cmds._service_status_lines(cache, "anthropic")), 1)


if __name__ == "__main__":
    unittest.main()
