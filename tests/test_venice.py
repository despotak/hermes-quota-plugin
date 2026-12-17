"""Offline Venice AI contracts, using synthetic data only."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DATA = {"data": {"balances": {"USD": 12.5, "DIEM": 3.25, "BUNDLED_CREDITS": 7},
                 "apiTier": {"id": "paid", "isCharged": True}, "accessPermitted": True,
                 "nextEpochBegins": "2027-01-01T00:00:00Z", "rateLimits": [{"x": 1}]}}


class VeniceTests(unittest.TestCase):
    def module(self):
        import quota_providers
        self.assertIn("venice", quota_providers.PROVIDER_FETCHERS)
        return importlib.import_module("quota_providers.venice")

    def fetch(self, payload, error=None):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value="SYNTHETIC_SECRET"), \
                mock.patch.object(mod, "get_json", return_value=(payload, error)) as get:
            result = mod.fetch_venice_quota()
        self.assertEqual(get.call_args.args, ("https://api.venice.ai/api/v1/api_keys/rate_limits", "SYNTHETIC_SECRET"))
        self.assertNotIn("SYNTHETIC_SECRET", repr(result))
        return result

    def test_full_payload(self):
        r = self.fetch(DATA)
        self.assertEqual([(b.currency, b.total_balance) for b in r.account_balances], [("USD", "12.5")])
        self.assertEqual(r.plan, "Paid")
        self.assertIs(r.api_calls_available, True)
        self.assertEqual(r.windows, [])
        self.assertIn("DIEM balance: 3.25", r.details)
        self.assertIn("Bundled credits: 7", r.details)
        self.assertIn("Next epoch: 2027-01-01T00:00:00Z", r.details)

    def test_diem_never_a_balance(self):
        r = self.fetch({"data": {"balances": {"DIEM": 4}}})
        self.assertEqual(r.account_balances, [])
        self.assertTrue(r.has_data())

    def test_access_denied(self):
        d = {"data": {**DATA["data"], "accessPermitted": False}}
        self.assertIs(self.fetch(d).api_calls_available, False)

    def test_zero_usd_is_data(self):
        r = self.fetch({"data": {"balances": {"USD": 0}}})
        self.assertEqual(r.account_balances[0].total_balance, "0")

    def test_odd_fields_are_parse_pending(self):
        bad = {"data": {"balances": {"USD": "abc", "DIEM": True, "BUNDLED_CREDITS": -1}}}
        for p in ({}, [], {"data": []}, {"data": {}}, bad):
            r = self.fetch(p)
            self.assertEqual(r.unavailable_reason, "parse-pending", p)
            self.assertEqual(r.account_balances, [])

    def test_bad_reset_and_tier_dropped(self):
        d = {"data": {"balances": {"USD": 1}, "nextEpochBegins": "soon", "apiTier": "x"}}
        r = self.fetch(d)
        self.assertIsNone(r.plan)
        self.assertFalse(any("Next epoch" in x for x in r.details))

    def test_http_error_passthrough(self):
        self.assertEqual(self.fetch(None, "auth-failed").unavailable_reason, "auth-failed")

    def test_no_credentials(self):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value=None):
            self.assertEqual(mod.fetch_venice_quota().unavailable_reason, "no-credentials")

    def test_env_resolution(self):
        mod = self.module()
        with mock.patch.dict("os.environ", {"VENICE_API_KEY": " k "}), \
                mock.patch.dict(sys.modules, {"hermes_cli": None}):
            self.assertEqual(mod.resolve_api_key(), "k")

    def test_cache_round_trip(self):
        if "quota_plugin_under_test" not in sys.modules:
            pkg = types.ModuleType("quota_plugin_under_test")
            pkg.__path__ = [str(ROOT)]
            sys.modules["quota_plugin_under_test"] = pkg
        qc = importlib.import_module("quota_plugin_under_test.quota_cache")
        mod = importlib.import_module("quota_plugin_under_test.quota_providers.venice")
        with mock.patch.object(mod, "resolve_api_key", return_value="S"), \
                mock.patch.object(mod, "get_json", return_value=(DATA, None)):
            r = mod.fetch_venice_quota()
        rec = qc._expand_accounts("venice", qc._result_to_record(r))["venice"]
        self.assertEqual(rec["plan"], "Paid")
        self.assertEqual(rec["account_balances"][0]["currency"], "USD")
        self.assertEqual(rec["account_balances"][0]["total_balance"], "12.5")
        self.assertIn("DIEM balance: 3.25", rec["details"])


if __name__ == "__main__":
    unittest.main()
