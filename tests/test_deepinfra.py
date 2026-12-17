"""Offline DeepInfra balance contracts, using synthetic data only."""
import importlib
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class DeepInfraTests(unittest.TestCase):
    def module(self):
        import quota_providers
        self.assertIn('deepinfra', quota_providers.PROVIDER_FETCHERS)
        return importlib.import_module('quota_providers.deepinfra')

    def fetch(self, checklist, usage=None, usage_error=None):
        mod = self.module()
        period = datetime.now(timezone.utc).strftime('%Y.%m')
        usage = usage if usage is not None else {'months': [{'period': period, 'total_cost': 1234, 'items': []}]}

        def fake(url, secret, timeout=None):
            self.assertEqual(secret, 'SYNTHETIC_SECRET')
            if url.endswith('/payment/checklist'):
                return checklist, None
            self.assertTrue(url.endswith('/payment/usage?from=' + period))
            return (None, usage_error) if usage_error else (usage, None)

        with mock.patch.object(mod, 'resolve_api_key', return_value='SYNTHETIC_SECRET'), \
                mock.patch.object(mod, 'get_json', side_effect=fake):
            result = mod.fetch_deepinfra_quota()
        self.assertNotIn('SYNTHETIC_SECRET', repr(result))
        return result

    def test_balance_is_negated_ledger_plus_recent(self):
        result = self.fetch({'stripe_balance': -20.5, 'recent': 3.25})
        self.assertIsNone(result.unavailable_reason)
        self.assertEqual([(b.currency, b.total_balance) for b in result.account_balances], [('USD', '17.25')])
        self.assertIn('Prepaid credits: 17.25 USD', result.details)
        self.assertTrue(any('spend' in d and '12.34 USD' in d for d in result.details))

    def test_owed_money_is_negative_not_clamped(self):
        result = self.fetch({'stripe_balance': 1, 'recent': 2})
        self.assertEqual(result.account_balances[0].total_balance, '-3')

    def test_missing_current_month_row_means_zero_spend(self):
        result = self.fetch({'stripe_balance': -1, 'recent': 0}, usage={'months': []})
        self.assertTrue(any('0.00 USD' in d and 'spend' in d for d in result.details))

    def test_usage_failure_keeps_balance(self):
        result = self.fetch({'stripe_balance': -5, 'recent': 0}, usage_error='timeout')
        self.assertEqual(result.account_balances[0].total_balance, '5')
        self.assertFalse(any('spend' in d for d in result.details))

    def test_missing_fields_are_parse_pending(self):
        for body in ({'recent': 1}, {'stripe_balance': -1}, {'stripe_balance': 'x', 'recent': 1}, []):
            self.assertEqual(self.fetch(body).unavailable_reason, 'parse-pending')

    def test_credentials_and_http_errors(self):
        mod = self.module()
        with mock.patch.object(mod, 'resolve_api_key', return_value=None):
            self.assertEqual(mod.fetch_deepinfra_quota().unavailable_reason, 'no-credentials')
        with mock.patch.object(mod, 'resolve_api_key', side_effect=ImportError):
            self.assertEqual(mod.fetch_deepinfra_quota().unavailable_reason, 'no-credentials')
        with mock.patch.object(mod, 'resolve_api_key', return_value='k'), \
                mock.patch.object(mod, 'get_json', return_value=(None, 'auth-failed')):
            self.assertEqual(mod.fetch_deepinfra_quota().unavailable_reason, 'auth-failed')


if __name__ == '__main__':
    unittest.main()
