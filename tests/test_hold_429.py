"""HTTP 429 keeps the last good reading, marked held, and is not re-called until the hold lapses."""
from __future__ import annotations

import email.utils
import importlib
import json
import os
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_stub = types.ModuleType("hermes_constants")
_stub.get_hermes_home = lambda: Path(os.environ.get("HERMES_HOME") or tempfile.gettempdir())
sys.modules.setdefault("hermes_constants", _stub)
_pkg = types.ModuleType("quota_plugin_hold429")
_pkg.__path__ = [str(ROOT)]
sys.modules["quota_plugin_hold429"] = _pkg

qc = importlib.import_module("quota_plugin_hold429.quota_cache")
base = importlib.import_module("quota_plugin_hold429.quota_providers.base")
api_keys = importlib.import_module("quota_plugin_hold429.quota_providers.api_keys")
QuotaResult, QuotaWindow = base.QuotaResult, base.QuotaWindow


class RetryAfterParsing(unittest.TestCase):
    def test_seconds(self):
        self.assertEqual(base.parse_retry_after("120"), 120.0)
        self.assertEqual(base.parse_retry_after(" 7.5 "), 7.5)

    def test_http_date(self):
        now = 1_800_000_000.0
        header = email.utils.formatdate(now + 90, usegmt=True)
        self.assertAlmostEqual(base.parse_retry_after(header, now=now), 90, delta=1)

    def test_past_date_and_zero_fall_back(self):
        now = 1_800_000_000.0
        self.assertIsNone(base.parse_retry_after(email.utils.formatdate(now - 50, usegmt=True), now=now))
        self.assertIsNone(base.parse_retry_after("0"))

    def test_garbage_and_missing(self):
        for value in (None, "", "   ", "soon", "-5", "1e999", "nan", "12abc", 30, "x" * 500):
            with self.subTest(value=value):
                self.assertIsNone(base.parse_retry_after(value))

    def test_capped(self):
        self.assertEqual(base.parse_retry_after("999999"), base.MAX_RETRY_AFTER_S)
        far = email.utils.formatdate(time.time() + 10 * 86400, usegmt=True)
        self.assertEqual(base.parse_retry_after(far), base.MAX_RETRY_AFTER_S)

    def test_get_json_surfaces_hint_and_keeps_shape(self):
        err = urllib.error.HTTPError("https://x", 429, "Too Many", {"Retry-After": "42"}, None)
        base.reset_retry_after()
        with mock.patch.object(api_keys, "urlopen", side_effect=err):
            self.assertEqual(api_keys.get_json("https://x", "k"), (None, "http-429"))
        self.assertEqual(base.take_retry_after(), 42.0)

    def test_missing_header_notes_default(self):
        err = urllib.error.HTTPError("https://x", 429, "Too Many", {}, None)
        base.reset_retry_after()
        with mock.patch.object(api_keys, "urlopen", side_effect=err):
            api_keys.get_json("https://x", "k")
        self.assertEqual(base.take_retry_after(), base.DEFAULT_RETRY_AFTER_S)

    def test_non_429_leaves_no_hint(self):
        err = urllib.error.HTTPError("https://x", 500, "Boom", {"Retry-After": "5"}, None)
        base.reset_retry_after()
        with mock.patch.object(api_keys, "urlopen", side_effect=err):
            api_keys.get_json("https://x", "k")
        self.assertIsNone(base.take_retry_after())


class HoldSweep(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = self._prev
        self._tmp.cleanup()

    def sweep(self, fetcher, name="prov"):
        original = qc.PROVIDER_FETCHERS
        qc.PROVIDER_FETCHERS = {name: fetcher}
        try:
            return qc.refresh_quota_cache()
        finally:
            qc.PROVIDER_FETCHERS = original

    def good(self):
        return QuotaResult(label="prov", plan="Pro", windows=[QuotaWindow("Weekly", 30.0)])

    def limited(self, retry_after=None):
        return QuotaResult(label="prov", unavailable_reason="http-429", retry_after=retry_after)

    def counting(self, results):
        calls = []

        def fetch():
            calls.append(1)
            return results[min(len(calls), len(results)) - 1]
        return fetch, calls

    def rewrite_cache(self, mutate):
        path = Path(self._tmp.name) / "quota_cache.json"
        data = json.loads(path.read_text())
        mutate(data)
        path.write_text(json.dumps(data))

    def test_rate_limited_carries_previous_reading_forward(self):
        self.sweep(self.good)
        cache = self.sweep(lambda: self.limited(time.time() + 300))
        row = cache["providers"]["prov"]
        self.assertIsNone(row["unavailable_reason"])
        self.assertEqual(row["windows"][0]["used_percent"], 30.0)
        self.assertEqual(row["plan"], "Pro")
        self.assertTrue(row["held_until"] and row["held_since"])
        self.assertTrue(any(d.startswith("Last reading from ") and "rate-limited until" in d
                            for d in row["details"]))
        until = datetime.fromisoformat(row["held_until"]).timestamp()
        self.assertAlmostEqual(until, time.time() + 300, delta=5)

    def test_default_hold_when_no_retry_after(self):
        self.sweep(self.good)
        row = self.sweep(lambda: self.limited())["providers"]["prov"]
        until = datetime.fromisoformat(row["held_until"]).timestamp()
        self.assertAlmostEqual(until, time.time() + base.DEFAULT_RETRY_AFTER_S, delta=5)

    def test_hold_skips_the_fetch_across_processes(self):
        self.sweep(self.good)
        self.sweep(lambda: self.limited(time.time() + 600))
        fetch, calls = self.counting([self.good()])
        cache = self.sweep(fetch)  # same file, no in-memory state shared
        self.assertEqual(calls, [])
        self.assertEqual(cache["providers"]["prov"]["windows"][0]["used_percent"], 30.0)
        self.assertTrue(cache["providers"]["prov"]["held_until"])

    def test_hold_releases_after_expiry(self):
        self.sweep(self.good)
        self.sweep(lambda: self.limited(time.time() + 600))
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.rewrite_cache(lambda d: d["providers"]["prov"].update(held_until=past))
        recovered = QuotaResult(label="prov", windows=[QuotaWindow("Weekly", 55.0)])
        fetch, calls = self.counting([recovered])
        row = self.sweep(fetch)["providers"]["prov"]
        self.assertEqual(len(calls), 1)
        self.assertNotIn("held_until", row)
        self.assertEqual(row["windows"][0]["used_percent"], 55.0)

    def test_still_limited_after_expiry_keeps_original_reading_time(self):
        self.sweep(self.good)
        first = self.sweep(lambda: self.limited(time.time() + 600))["providers"]["prov"]
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.rewrite_cache(lambda d: d["providers"]["prov"].update(held_until=past))
        second = self.sweep(lambda: self.limited(time.time() + 600))["providers"]["prov"]
        self.assertEqual(second["held_since"], first["held_since"])
        self.assertEqual(len([d for d in second["details"] if d.startswith("Last reading")]), 1)

    def test_no_previous_reading_stays_unavailable_but_is_still_held(self):
        row = self.sweep(lambda: self.limited(time.time() + 600))["providers"]["prov"]
        self.assertEqual(row["unavailable_reason"], "http-429")
        self.assertTrue(row["held_until"])
        fetch, calls = self.counting([self.good()])
        self.sweep(fetch)
        self.assertEqual(calls, [])

    def test_reading_older_than_max_age_is_not_carried(self):
        self.sweep(self.good)
        old = (datetime.now(timezone.utc) - timedelta(seconds=qc.HELD_MAX_AGE_S + 60)).isoformat()
        self.rewrite_cache(lambda d: d.update(fetched_at=old))
        row = self.sweep(lambda: self.limited(time.time() + 600))["providers"]["prov"]
        self.assertEqual(row["unavailable_reason"], "http-429")

    def test_header_hint_from_thread_is_used(self):
        self.sweep(self.good)

        def fetch():
            base.note_retry_after(120)
            return self.limited()
        row = self.sweep(fetch)["providers"]["prov"]
        until = datetime.fromisoformat(row["held_until"]).timestamp()
        self.assertAlmostEqual(until, time.time() + 120, delta=5)

    def test_rate_limited_reason_is_also_held(self):
        self.sweep(self.good)
        res = QuotaResult(label="prov", unavailable_reason="rate-limited")
        self.assertTrue(self.sweep(lambda: res)["providers"]["prov"]["held_until"])

    def test_held_rows_are_not_recorded_as_history_samples(self):
        from quota_plugin_hold429.quota_monitor import quotas
        self.sweep(self.good)
        held = self.sweep(lambda: self.limited(time.time() + 600))
        with mock.patch.object(quotas.trial, "require_enrollment"):
            self.assertEqual(quotas.items_from_cache(held), [])


if __name__ == "__main__":
    unittest.main()
