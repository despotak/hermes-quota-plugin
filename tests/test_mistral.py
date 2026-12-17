"""Offline Mistral billing contracts, using synthetic data only."""
import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BUDGET = {
    "vibe_budget": {"usage_percentage": 2.0057, "initial_budget": 150.0, "currency": "USD",
                    "reset_at": "2027-01-01T00:00:00Z", "payg_enabled": False},
    "api_budget": {"usage_percentage": 46.4633, "initial_budget": 15.0, "currency": "USD",
                   "reset_at": "2027-01-01T00:00:00Z", "payg_enabled": False},
    "usage_percentage": 46.4633, "initial_budget": 15.0, "currency": "USD",
    "reset_at": "2027-01-01T00:00:00Z",
}
SUB = {"plan_name": "EDU", "payg_enabled": False, "vibe_payg_enabled": False, "enterprise": False}


def _router(budget, sub=(SUB, None)):
    def get_json(url, secret, *a, **k):
        assert secret == "SYNTHETIC_SECRET"
        return (budget, None) if url.endswith("/budget") else sub
    return get_json


class MistralTests(unittest.TestCase):
    def module(self):
        import quota_providers
        self.assertIn("mistral", quota_providers.PROVIDER_FETCHERS)
        return importlib.import_module("quota_providers.mistral")

    def fetch(self, budget, sub=(SUB, None)):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value="SYNTHETIC_SECRET"), \
                mock.patch.object(mod, "get_json", side_effect=_router(budget, sub)) as get:
            result = mod.fetch_mistral_quota()
        urls = [c.args[0] for c in get.call_args_list]
        self.assertEqual(urls, ["https://api.mistral.ai/v1/billing/budget",
                                "https://api.mistral.ai/v1/billing/subscription"][:len(urls)])
        self.assertNotIn("SYNTHETIC_SECRET", repr(result))
        return result

    def test_two_pools_become_two_windows(self):
        r = self.fetch(BUDGET)
        self.assertIsNone(r.unavailable_reason)
        self.assertEqual([(w.label, w.used_percent, w.reset_at) for w in r.windows],
                         [("Vibe budget", 2.01, "2027-01-01T00:00:00Z"),
                          ("API budget", 46.46, "2027-01-01T00:00:00Z")])
        self.assertEqual(r.plan, "EDU")
        self.assertEqual(r.account_balances, [])
        self.assertIn("Vibe budget: 150.00 USD allowance, 2.01% used", r.details)

    def test_zero_budget_pool_is_dropped_not_divided(self):
        b = dict(BUDGET, vibe_budget=dict(BUDGET["vibe_budget"], initial_budget=0))
        self.assertEqual([w.label for w in self.fetch(b).windows], ["API budget"])

    def test_bad_pools_are_dropped_and_never_invented(self):
        b = {"vibe_budget": {"usage_percentage": "12", "initial_budget": 5},
             "api_budget": {"usage_percentage": True, "initial_budget": 5},
             "usage_percentage": 50.0, "initial_budget": 15.0}
        self.assertEqual(self.fetch(b, sub=(None, "http-404")).unavailable_reason, "parse-pending")

    def test_over_100_is_clamped_and_bad_reset_dropped(self):
        b = {"api_budget": {"usage_percentage": 130.0, "initial_budget": 10, "currency": "usd",
                            "reset_at": "soon"}}
        r = self.fetch(b)
        self.assertEqual((r.windows[0].used_percent, r.windows[0].reset_at), (100.0, None))
        self.assertEqual(r.details[0], "API budget: 10.00 allowance, 100% used")

    def test_subscription_failure_keeps_windows(self):
        r = self.fetch(BUDGET, sub=(None, "http-500"))
        self.assertEqual(len(r.windows), 2)
        self.assertIsNone(r.plan)

    def test_http_errors_map_to_reasons(self):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value="SYNTHETIC_SECRET"), \
                mock.patch.object(mod, "get_json", return_value=(None, "auth-failed")):
            self.assertEqual(mod.fetch_mistral_quota().unavailable_reason, "auth-failed")

    def test_non_dict_payload_is_parse_pending(self):
        self.assertEqual(self.fetch([1]).unavailable_reason, "parse-pending")

    def test_no_credentials(self):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value=None):
            self.assertEqual(mod.fetch_mistral_quota().unavailable_reason, "no-credentials")

    def test_resolver_prefers_core_then_env(self):
        mod = self.module()
        calls = []

        def core(pid):
            calls.append(pid)
            if pid == "mistral-ai":
                return {"api_key": " CORE_KEY "}
            raise RuntimeError("unknown")

        fake = types.ModuleType("hermes_cli.auth")
        fake.resolve_api_key_provider_credentials = core
        with mock.patch.dict(sys.modules, {"hermes_cli": types.ModuleType("hermes_cli"), "hermes_cli.auth": fake}), \
                mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "ENV_KEY"}):
            self.assertEqual(mod.resolve_api_key(), "CORE_KEY")
            self.assertEqual(calls, ["mistral-ai"])

            def unknown(pid):
                raise RuntimeError("not an API-key provider")
            fake.resolve_api_key_provider_credentials = unknown
            self.assertEqual(mod.resolve_api_key(), "ENV_KEY")
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.auth": None}), \
                mock.patch.dict(os.environ, {"MISTRAL_API_KEY": "  \"ENV_KEY\" "}):
            self.assertEqual(mod.resolve_api_key(), "ENV_KEY")
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.auth": None}), \
                mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(mod.resolve_api_key())

    def test_cache_round_trip_keeps_windows(self):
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
        mirrored = base.QuotaResult(
            label="mistral", plan="EDU",
            windows=[base.QuotaWindow(w.label, w.used_percent, w.reset_at) for w in self.fetch(BUDGET).windows],
            account_balances=[base.AccountBalance("USD", "1.50")])
        rows = qc._expand_accounts("mistral", qc._result_to_record(mirrored))
        row = rows["mistral"]
        self.assertEqual([(w["label"], w["used_percent"], w["reset_at"]) for w in row["windows"]],
                         [("Vibe budget", 2.01, "2027-01-01T00:00:00Z"),
                          ("API budget", 46.46, "2027-01-01T00:00:00Z")])
        self.assertEqual(row["account_balances"][0]["currency"], "USD")


if __name__ == "__main__":
    unittest.main()
