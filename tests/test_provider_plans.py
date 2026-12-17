"""Plan / tier labels per provider. Mocked HTTP and synthetic data only."""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quota_providers import base, builtin  # noqa: E402

USAGE = {"five_hour": {"utilization": 12, "resets_at": "2026-09-30T07:59:59+00:00"}}


def _profile(tier=None, org_type=None, status=None, has_max=False, has_pro=False):
    org = {"organization_type": org_type, "rate_limit_tier": tier, "billing_type": "stripe_subscription"}
    if status is not None:
        org["subscription_status"] = status
    return {"organization": org, "account": {"has_claude_max": has_max, "has_claude_pro": has_pro}}


class _Resp:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]


class ParseAnthropicPlanTests(unittest.TestCase):
    def test_mapping_table(self):
        cases = [
            (_profile(tier="default_claude_max_5x", org_type="claude_max"), "Max 5x"),
            (_profile(tier="default_claude_max_20x", org_type="claude_max"), "Max 20x"),
            (_profile(tier="default_claude_ai", org_type="claude_pro"), "Pro"),
            (_profile(org_type="claude_team"), "Team"),
            (_profile(org_type="claude_enterprise"), "Enterprise"),
            (_profile(org_type="claude_max"), "Max"),
            (_profile(org_type="something_new", has_max=True), "Max"),
            (_profile(org_type="something_new", has_pro=True), "Pro"),
            (_profile(org_type="something_new"), None),
            ({}, None),
            ([], None),
            (None, None),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                self.assertEqual(builtin._parse_anthropic_plan(payload), expected)

    def test_inactive_status_is_appended_active_is_not(self):
        base_p = dict(tier="default_claude_max_5x", org_type="claude_max")
        self.assertEqual(builtin._parse_anthropic_plan(_profile(status="past_due", **base_p)), "Max 5x (past_due)")
        self.assertEqual(builtin._parse_anthropic_plan(_profile(status="active", **base_p)), "Max 5x")
        # An unknown plan is never decorated into a guess.
        self.assertIsNone(builtin._parse_anthropic_plan(_profile(status="past_due")))


class AnthropicPlanFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        for patch in (
            mock.patch.object(builtin, "_backoff_state_path",
                              return_value=str(self.dir / builtin._ANTHROPIC_BACKOFF_FILENAME)),
            mock.patch.object(builtin, "_claude_accounts_setting", return_value=([], False)),
            mock.patch.object(builtin, "_core_anthropic_token", return_value="synthetic-token"),
            mock.patch.object(builtin, "_core_anthropic_is_oauth", return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.profile_calls = 0
        self.usage_calls = 0
        self.profile_body = _profile(tier="default_claude_max_5x", org_type="claude_max")
        self.profile_error = None

    def _opener(self, req, timeout=None):  # noqa: ARG002
        if req.full_url == builtin._ANTHROPIC_PROFILE_URL:
            self.profile_calls += 1
            self.assertEqual(req.get_header("Anthropic-beta"), "oauth-2025-04-20")
            self.assertTrue(req.get_header("Authorization").startswith("Bearer "))
            if self.profile_error is not None:
                raise self.profile_error
            return _Resp(self.profile_body)
        self.usage_calls += 1
        return _Resp(USAGE)

    def refresh(self):
        with mock.patch.object(builtin, "urlopen_no_redirect", self._opener):
            return builtin._fetch_anthropic()

    def test_plan_is_read_and_cached_for_24h(self):
        r = self.refresh()
        self.assertEqual(r.plan, "Max 5x")
        self.assertEqual(r.windows[0].used_percent, 12)
        self.assertEqual(self.profile_calls, 1)
        r2 = self.refresh()
        self.assertEqual(r2.plan, "Max 5x")
        self.assertEqual(self.profile_calls, 1, "second refresh must not call the profile")
        # The raw token never reaches the state file.
        self.assertNotIn("synthetic-token", (self.dir / builtin._ANTHROPIC_PLAN_FILENAME).read_text())
        path = self.dir / builtin._ANTHROPIC_PLAN_FILENAME
        data = json.loads(path.read_text())
        for entry in data.values():
            entry["at"] -= 24 * 3600 + 5
        path.write_text(json.dumps(data))
        self.refresh()
        self.assertEqual(self.profile_calls, 2, "expired after 24h")

    def test_no_profile_call_during_429_cooldown(self):
        builtin._open_anthropic_cooldown("synthetic-token")
        self.assertTrue(builtin._anthropic_cooling_down("synthetic-token"))
        self.assertIsNone(builtin._anthropic_plan("synthetic-token"))
        self.assertEqual(self.profile_calls, 0)
        with mock.patch.object(builtin, "urlopen_no_redirect", self._opener):
            self.assertIsNone(builtin._anthropic_plan("synthetic-token"))
        self.assertEqual(self.profile_calls, 0)

    def test_profile_failure_leaves_windows_intact(self):
        for error in (urllib.error.HTTPError(builtin._ANTHROPIC_PROFILE_URL, 429, "x", None, None),
                      urllib.error.HTTPError(builtin._ANTHROPIC_PROFILE_URL, 403, "x", None, None),
                      OSError("boom")):
            with self.subTest(error=repr(error)):
                (self.dir / builtin._ANTHROPIC_PLAN_FILENAME).unlink(missing_ok=True)
                self.profile_error = error
                r = self.refresh()
                self.assertIsNone(r.unavailable_reason)
                self.assertIsNone(r.plan)
                self.assertEqual(r.windows[0].used_percent, 12)
                # Failures are remembered briefly: no retry on the next refresh.
                calls = self.profile_calls
                self.refresh()
                self.assertEqual(self.profile_calls, calls)
        # A profile 429 must not open the usage cooldown.
        self.assertFalse(builtin._anthropic_cooling_down("synthetic-token"))

    def test_unknown_profile_shape_gives_no_plan(self):
        self.profile_body = {"organization": {"organization_type": "brand_new"}}
        self.assertIsNone(self.refresh().plan)

    def test_plan_is_per_token(self):
        with mock.patch.object(builtin, "urlopen_no_redirect", self._opener):
            self.assertEqual(builtin._anthropic_plan("token-a"), "Max 5x")
            self.profile_body = _profile(org_type="claude_pro")
            self.assertEqual(builtin._anthropic_plan("token-b"), "Pro")
            self.assertEqual(builtin._anthropic_plan("token-a"), "Max 5x")
        self.assertEqual(self.profile_calls, 2)


class NormalizePlanTests(unittest.TestCase):
    def test_casing(self):
        n = base.normalize_plan
        self.assertEqual(n("FREE"), "Free")
        self.assertEqual(n("free"), "Free")
        self.assertEqual(n("  creator "), "Creator")
        for keep in ("Max 5x", "Plus", "Pro", "EDU", "Individual", "Free tier", "Pay-as-you-go"):
            self.assertEqual(n(keep), keep)
        for empty in (None, "", "   ", 5, []):
            self.assertIsNone(n(empty))
        self.assertEqual(len(n("x" * 100)), 40)


class OpenRouterPlanTests(unittest.TestCase):
    def fetch(self, key_data, key_error=None, creds=None):
        mod = importlib.import_module("quota_providers.openrouter")
        creds = creds or [("Key 1 (native)", "FAKE_A")]

        def get(url, secret):
            if url.endswith("/credits"):
                return {"data": {"total_credits": 20, "total_usage": 12}}, None
            if key_error:
                return None, key_error
            return {"data": key_data}, None

        with mock.patch.object(mod, "_resolve_credentials", return_value=creds), \
                mock.patch.object(mod, "_get_json", side_effect=get):
            return mod.fetch_openrouter_quota()

    def test_is_free_tier(self):
        self.assertEqual(self.fetch({"is_free_tier": True, "usage_monthly": 0}).plan, "Free tier")
        self.assertEqual(self.fetch({"is_free_tier": False, "usage_monthly": 0}).plan, "Pay-as-you-go")
        self.assertIsNone(self.fetch({"usage_monthly": 0}).plan)
        self.assertIsNone(self.fetch({"is_free_tier": "yes", "usage_monthly": 0}).plan)

    def test_primary_native_key_decides(self):
        calls = {"FAKE_A": {"is_free_tier": False, "usage_monthly": 0},
                 "FAKE_B": {"is_free_tier": True, "usage_monthly": 0}}
        mod = importlib.import_module("quota_providers.openrouter")

        def get(url, secret):
            if url.endswith("/credits"):
                return {"data": {"total_credits": 1, "total_usage": 0}}, None
            return {"data": calls[secret]}, None

        with mock.patch.object(mod, "_resolve_credentials",
                               return_value=[("Key 1 (native)", "FAKE_A"), ("Key 2 (saved)", "FAKE_B")]), \
                mock.patch.object(mod, "_get_json", side_effect=get):
            self.assertEqual(mod.fetch_openrouter_quota().plan, "Pay-as-you-go")
        # Without a native key the provider plan is not borrowed from a saved one.
        with mock.patch.object(mod, "_resolve_credentials", return_value=[("Key 1 (saved)", "FAKE_B")]), \
                mock.patch.object(mod, "_get_json", side_effect=get):
            self.assertIsNone(mod.fetch_openrouter_quota().plan)

    def test_failed_key_read_has_no_plan(self):
        self.assertIsNone(self.fetch({}, key_error="http-500").plan)


class PaygPlanTests(unittest.TestCase):
    def test_constant(self):
        self.assertEqual(base.PAYG_PLAN, "Pay-as-you-go")

    def test_deepseek(self):
        mod = importlib.import_module("quota_providers.deepseek")
        ok = {"is_available": True, "balance_infos": [
            {"currency": "USD", "total_balance": "1", "granted_balance": "0", "topped_up_balance": "1"}]}
        for payload, error, expected in ((ok, None, base.PAYG_PLAN), (None, "http-500", None), ({}, None, None)):
            with self.subTest(error=error), \
                    mock.patch.object(mod, "resolve_api_key", return_value="S"), \
                    mock.patch.object(mod, "get_json", return_value=(payload, error)):
                self.assertEqual(mod.fetch_deepseek_quota().plan, expected)

    def test_deepinfra(self):
        mod = importlib.import_module("quota_providers.deepinfra")
        for payload, error, expected in (({"stripe_balance": -1, "recent": 0}, None, base.PAYG_PLAN),
                                         (None, "auth-failed", None), ({"stripe_balance": "x"}, None, None)):
            with self.subTest(error=error), \
                    mock.patch.object(mod, "resolve_api_key", return_value="S"), \
                    mock.patch.object(mod, "get_json", return_value=(payload, error)):
                self.assertEqual(mod.fetch_deepinfra_quota().plan, expected)

    def test_kimi_platform_only(self):
        from quota_providers import kimi
        ok = {"status": True, "data": {"available_balance": "5"}}
        with mock.patch.object(kimi, "_load_hermes_creds", return_value=("k", "https://api.moonshot.ai/v1")):
            with mock.patch.object(kimi, "get_json", return_value=(ok, None)):
                self.assertEqual(kimi.fetch_kimi_quota().plan, base.PAYG_PLAN)
            with mock.patch.object(kimi, "get_json", return_value=(None, "http-500")):
                self.assertIsNone(kimi.fetch_kimi_quota().plan)
            with mock.patch.object(kimi, "get_json", return_value=({"data": {}}, None)):
                self.assertIsNone(kimi.fetch_kimi_quota().plan)
        # The Kimi Code subscription path does not claim a pay-as-you-go plan.
        with mock.patch.object(kimi, "_load_hermes_creds", return_value=("k", "https://api.kimi.com/coding/v1")), \
                mock.patch.object(kimi, "_fetch_with", return_value=base.QuotaResult(label="kimi")) as fw:
            self.assertIsNone(kimi.fetch_kimi_quota().plan)
            fw.assert_called_once()


class SourceCasingTests(unittest.TestCase):
    def test_mistral_and_elevenlabs(self):
        mistral = importlib.import_module("quota_providers.mistral")
        budget = {"api_budget": {"usage_percentage": 1.0, "initial_budget": 10, "currency": "EUR"}}
        for raw, expected in (("FREE", "Free"), ("Pro", "Pro"), ("EDU", "EDU")):
            def get(url, secret, raw=raw):
                return ({"plan_name": raw} if url.endswith("/subscription") else budget), None
            with self.subTest(raw=raw), mock.patch.object(mistral, "resolve_api_key", return_value="S"), \
                    mock.patch.object(mistral, "get_json", side_effect=get):
                self.assertEqual(mistral.fetch_mistral_quota().plan, expected)
        eleven = importlib.import_module("quota_providers.elevenlabs")
        payload = {"character_count": 1, "character_limit": 10, "tier": "free"}
        with mock.patch.object(eleven, "resolve_api_key", return_value="S"), \
                mock.patch.object(eleven, "get_json", return_value=(payload, None)):
            self.assertEqual(eleven.fetch_elevenlabs_quota().plan, "Free")


class CacheRoundTripTests(unittest.TestCase):
    def test_plan_survives_cache_round_trip(self):
        if "hermes_constants" not in sys.modules:
            stub = types.ModuleType("hermes_constants")
            stub.get_hermes_home = lambda: Path(tempfile.gettempdir())
            sys.modules["hermes_constants"] = stub
        if "quota_plugin_under_test" not in sys.modules:
            pkg = types.ModuleType("quota_plugin_under_test")
            pkg.__path__ = [str(ROOT)]
            sys.modules["quota_plugin_under_test"] = pkg
        qc = importlib.import_module("quota_plugin_under_test.quota_cache")
        pbase = importlib.import_module("quota_plugin_under_test.quota_providers.base")
        for pid, plan in (("anthropic", "Max 5x"), ("openrouter", "Pay-as-you-go"), ("deepseek", pbase.PAYG_PLAN)):
            with self.subTest(pid=pid):
                r = pbase.QuotaResult(label=pid, plan=plan, details=["x"])
                rows = qc._expand_accounts(pid, qc._result_to_record(r))
                self.assertEqual(rows[pid]["plan"], plan)


if __name__ == "__main__":
    unittest.main()
