"""Offline Novita balance contracts, synthetic data only."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

URL = "https://api.novita.ai/openapi/v1/billing/balance/detail"


class NovitaTests(unittest.TestCase):
    def module(self):
        import quota_providers
        self.assertIn("novita", quota_providers.PROVIDER_FETCHERS)
        return importlib.import_module("quota_providers.novita")

    def fetch(self, payload, error=None):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value="SYNTHETIC_SECRET"), \
                mock.patch.object(mod, "get_json", return_value=(payload, error)) as get:
            result = mod.fetch_novita_quota()
        self.assertEqual(get.call_args.args, (URL, "SYNTHETIC_SECRET"))
        self.assertNotIn("SYNTHETIC_SECRET", repr(result))
        return result

    def test_unit_conversion_and_details(self):
        r = self.fetch({"availableBalance": "125000", "cashBalance": "100000", "creditLimit": "50000",
                        "pendingCharges": "1234", "outstandingInvoices": "2500"})
        self.assertIsNone(r.unavailable_reason)
        self.assertEqual(r.plan, "Pay-as-you-go")
        bal = r.account_balances[0]
        self.assertEqual((bal.currency, bal.total_balance), ("USD", "12.50"))
        text = "\n".join(r.details)
        for line in ("Cash balance: 10.00 USD", "Credit limit: 5.00 USD",
                     "Pending charges: 0.12 USD", "Outstanding invoices: 0.25 USD"):
            self.assertIn(line, text)
        self.assertEqual(r.windows, [])

    def test_zero_credit_and_invoices_omitted_zero_balance_valid(self):
        r = self.fetch({"availableBalance": "0", "cashBalance": "0", "creditLimit": "0",
                        "pendingCharges": "0", "outstandingInvoices": "0"})
        self.assertEqual(r.account_balances[0].total_balance, "0.00")
        text = "\n".join(r.details)
        self.assertNotIn("Credit limit", text)
        self.assertNotIn("Outstanding invoices", text)
        self.assertIn("Cash balance: 0.00 USD", text)

    def test_negative_balance_preserved(self):
        r = self.fetch({"availableBalance": "-5000"})
        self.assertEqual(r.account_balances[0].total_balance, "-0.50")

    def test_parse_pending_never_zero(self):
        for payload in ({}, [], {"availableBalance": "abc"}, {"availableBalance": None},
                        {"availableBalance": True}, {"cashBalance": "10000"}):
            with self.subTest(payload=payload):
                r = self.fetch(payload)
                self.assertEqual(r.unavailable_reason, "parse-pending")
                self.assertFalse(r.account_balances)

    def test_odd_detail_field_skipped_not_fatal(self):
        r = self.fetch({"availableBalance": "10000", "cashBalance": "x"})
        self.assertEqual(r.account_balances[0].total_balance, "1.00")
        self.assertNotIn("Cash balance", "\n".join(r.details))

    def test_http_error_passes_reason(self):
        self.assertEqual(self.fetch(None, "auth-failed").unavailable_reason, "auth-failed")

    def test_no_credentials(self):
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", return_value=None):
            self.assertEqual(mod.fetch_novita_quota().unavailable_reason, "no-credentials")

    def test_env_resolution(self):
        mod = self.module()
        with mock.patch.dict(sys.modules, {"hermes_cli": None}), \
                mock.patch.dict("os.environ", {"NOVITA_API_KEY": " 'k' "}):
            self.assertEqual(mod.resolve_api_key(), "k")

    def test_cache_round_trip(self):
        if "quota_plugin_under_test" not in sys.modules:
            pkg = types.ModuleType("quota_plugin_under_test")
            pkg.__path__ = [str(ROOT)]
            sys.modules["quota_plugin_under_test"] = pkg
        qc = importlib.import_module("quota_plugin_under_test.quota_cache")
        mod = importlib.import_module("quota_plugin_under_test.quota_providers.novita")
        with mock.patch.object(mod, "resolve_api_key", return_value="S"), \
                mock.patch.object(mod, "get_json", return_value=({"availableBalance": "125000"}, None)):
            r = mod.fetch_novita_quota()
        row = qc._expand_accounts("novita", qc._result_to_record(r))["novita"]
        self.assertEqual(row["plan"], "Pay-as-you-go")
        self.assertEqual(row["account_balances"][0]["total_balance"], "12.50")


if __name__ == "__main__":
    unittest.main()
