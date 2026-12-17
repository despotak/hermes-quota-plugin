"""Offline Groq rate-limit-header contracts, using synthetic data only."""
import importlib
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HEADERS = {
    "x-ratelimit-limit-requests": "14400", "x-ratelimit-remaining-requests": "14370",
    "x-ratelimit-reset-requests": "2m59.56s",
    "x-ratelimit-limit-tokens": "6000", "x-ratelimit-remaining-tokens": "5997",
    "x-ratelimit-reset-tokens": "7.66s",
}


class DurationTests(unittest.TestCase):
    def test_parse(self):
        import quota_providers.groq as g
        cases = {"2m59.56s": 179.56, "7.66s": 7.66, "1h2m3s": 3723.0, "250ms": 0.25, "1m30.5s": 90.5,
                 "0": 0.0, "0s": 0.0, "1h": 3600.0, "1m250ms": 60.25, " 5s ": 5.0, ".5s": 0.5,
                 "24h0m0s": 86400.0}
        for text, want in cases.items():
            self.assertAlmostEqual(g.parse_duration(text), want, places=6, msg=text)

    def test_rejects_garbage(self):
        import quota_providers.groq as g
        for bad in ("", "abc", "5", "-5s", "5x", "1h 2m", "s", "1.2.3s", "inf", None, 5, "9999999h",
                    "5s junk", "1m-3s"):
            self.assertIsNone(g.parse_duration(bad), repr(bad))


class GroqTests(unittest.TestCase):
    def fetch(self, headers, error=None, payload=None):
        mod = importlib.import_module("quota_providers.groq")

        def fake(url, secret, timeout=None, key_header=None, headers_out=None):
            self.assertEqual(url, "https://api.groq.com/openai/v1/models")
            self.assertEqual(secret, "SYNTHETIC_SECRET")
            if error:
                return None, error
            headers_out.update(headers)
            return payload or {"data": []}, None

        with mock.patch.object(mod, "resolve_api_key", return_value="SYNTHETIC_SECRET"), \
                mock.patch.object(mod, "get_json", side_effect=fake):
            result = mod.fetch_groq_quota()
        self.assertNotIn("SYNTHETIC_SECRET", repr(result))
        return result

    def test_registered(self):
        import quota_providers
        self.assertIn("groq", quota_providers.PROVIDER_FETCHERS)

    def test_daily_window_and_minute_detail(self):
        before = datetime.now(timezone.utc)
        r = self.fetch(HEADERS)
        self.assertIsNone(r.unavailable_reason)
        self.assertEqual([w.label for w in r.windows], ["Daily requests"])
        w = r.windows[0]
        self.assertAlmostEqual(w.used_percent, 0.21, places=2)
        delta = (datetime.fromisoformat(w.reset_at) - before).total_seconds()
        self.assertTrue(178 <= delta <= 183, delta)
        self.assertIsNone(r.plan)
        self.assertTrue(any(d.startswith("Tokens per minute: 5997/6000") for d in r.details))

    def test_missing_headers_is_parse_pending(self):
        self.assertEqual(self.fetch({}).unavailable_reason, "parse-pending")
        only_tokens = {k: v for k, v in HEADERS.items() if k.endswith("tokens")}
        self.assertEqual(self.fetch(only_tokens).unavailable_reason, "parse-pending")

    def test_bad_values_never_guessed(self):
        bad = dict(HEADERS, **{"x-ratelimit-remaining-requests": "lots"})
        self.assertEqual(self.fetch(bad).unavailable_reason, "parse-pending")
        zero = dict(HEADERS, **{"x-ratelimit-limit-requests": "0"})
        self.assertEqual(self.fetch(zero).unavailable_reason, "parse-pending")

    def test_bad_reset_keeps_window_without_reset_at(self):
        r = self.fetch(dict(HEADERS, **{"x-ratelimit-reset-requests": "soon"}))
        self.assertIsNone(r.windows[0].reset_at)

    def test_remaining_over_limit_clamped(self):
        r = self.fetch(dict(HEADERS, **{"x-ratelimit-remaining-requests": "99999"}))
        self.assertEqual(r.windows[0].used_percent, 0.0)

    def test_http_error_passes_through(self):
        self.assertEqual(self.fetch({}, error="auth-failed").unavailable_reason, "auth-failed")

    def test_no_credentials(self):
        mod = importlib.import_module("quota_providers.groq")
        with mock.patch.object(mod, "resolve_api_key", return_value=None):
            self.assertEqual(mod.fetch_groq_quota().unavailable_reason, "no-credentials")

    def test_cache_round_trip(self):
        import os
        import tempfile
        import types
        if "hermes_constants" not in sys.modules:
            stub = types.ModuleType("hermes_constants")
            stub.get_hermes_home = lambda: Path(os.environ.get("HERMES_HOME") or tempfile.gettempdir())
            sys.modules["hermes_constants"] = stub
        if "quota_plugin_under_test" not in sys.modules:
            pkg = types.ModuleType("quota_plugin_under_test")
            pkg.__path__ = [str(ROOT)]
            sys.modules["quota_plugin_under_test"] = pkg
        qc = importlib.import_module("quota_plugin_under_test.quota_cache")
        base = importlib.import_module("quota_plugin_under_test.quota_providers.base")
        r = self.fetch(HEADERS)
        mirrored = base.QuotaResult(
            label="groq", details=r.details,
            windows=[base.QuotaWindow(w.label, w.used_percent, w.reset_at) for w in r.windows])
        row = qc._expand_accounts("groq", qc._result_to_record(mirrored))["groq"]
        self.assertEqual([(w["label"], w["used_percent"]) for w in row["windows"]], [("Daily requests", 0.21)])
        self.assertTrue(row["windows"][0]["reset_at"])


class HeadersOutTests(unittest.TestCase):
    def test_get_json_headers_out_and_default_shape(self):
        import io
        from quota_providers import api_keys

        class Resp(io.BytesIO):
            headers = {"X-RateLimit-Limit-Requests": "5"}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        with mock.patch.object(api_keys, "urlopen", side_effect=lambda *a, **k: Resp(b'{"a":1}')):
            out = {}
            self.assertEqual(api_keys.get_json("https://x", "k", headers_out=out), ({"a": 1}, None))
            self.assertEqual(out, {"x-ratelimit-limit-requests": "5"})
            self.assertEqual(api_keys.get_json("https://x", "k"), ({"a": 1}, None))


if __name__ == "__main__":
    unittest.main()
