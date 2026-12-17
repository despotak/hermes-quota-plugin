"""Offline Chutes subscription_usage contracts, synthetic data only.

Field names mirror CodexBar's test fixtures (third-party; not verified live).
"""
import importlib
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BODY = {
    "subscription": {"active": True, "plan_name": "Pro", "current_period_end": "2027-01-01T00:00:00Z"},
    "monthly": {"used": 250, "limit": 1000, "resets_at": "2027-01-01T00:00:00Z", "unit": "credits"},
    "rolling_window": {"requests": 40, "limit": 100, "window_minutes": 240,
                       "reset_at": "2026-12-17T16:00:00Z", "unit": "requests"},
}


class ChutesTests(unittest.TestCase):
    def module(self):
        import quota_providers
        self.assertIn("chutes", quota_providers.PROVIDER_FETCHERS)
        return importlib.import_module("quota_providers.chutes")

    def fetch(self, payload, error=None, key="SYNTHETIC_SECRET"):
        mod = self.module()
        seen = []

        def get_json(url, secret, *a, **k):
            seen.append((url, secret))
            return payload, error

        with mock.patch.object(mod, "resolve_api_key", return_value=key), \
                mock.patch.object(mod, "get_json", side_effect=get_json):
            return mod.fetch_chutes_quota(), seen

    def test_maps_both_windows_and_plan(self):
        result, seen = self.fetch(BODY)
        self.assertEqual(seen, [("https://api.chutes.ai/users/me/subscription_usage", "SYNTHETIC_SECRET")])
        self.assertIsNone(result.unavailable_reason)
        self.assertEqual([(w.label, w.used_percent, w.reset_at) for w in result.windows],
                         [("4-hour", 40.0, "2026-12-17T16:00:00Z"), ("Monthly", 25.0, "2027-01-01T00:00:00Z")])
        self.assertEqual(result.plan, "Pro")

    def test_inactive_subscription_is_free_and_missing_block_is_none(self):
        body = {**BODY, "subscription": {"active": False}}
        self.assertEqual(self.fetch(body)[0].plan, "Free")
        body = {k: v for k, v in BODY.items() if k != "subscription"}
        result = self.fetch(body)[0]
        self.assertIsNone(result.plan)
        self.assertEqual(len(result.windows), 2)

    def test_json_string_body_and_data_envelope(self):
        for payload in (json.dumps(BODY), json.dumps(json.dumps(BODY)), {"data": BODY}):
            with self.subTest(type=type(payload).__name__):
                self.assertEqual([w.label for w in self.fetch(payload)[0].windows], ["4-hour", "Monthly"])

    def test_single_block_keeps_just_that_window(self):
        result = self.fetch({"monthly": BODY["monthly"]})[0]
        self.assertEqual([w.label for w in result.windows], ["Monthly"])
        result = self.fetch({"rolling_window": {"used": 5, "limit": 10}})[0]
        self.assertEqual([(w.label, w.used_percent) for w in result.windows], [("4-hour", 50.0)])

    def test_no_percent_without_positive_limit(self):
        for limit in (0, -5, None, "x", True):
            with self.subTest(limit=limit):
                body = {"monthly": {"used": 5, "limit": limit}}
                self.assertEqual(self.fetch(body)[0].unavailable_reason, "parse-pending")

    def test_used_over_limit_clamps_at_100(self):
        self.assertEqual(self.fetch({"monthly": {"used": 30, "limit": 10}})[0].windows[0].used_percent, 100.0)

    def test_missing_four_hour_reset_uses_next_utc_bucket(self):
        mod = self.module()
        now = datetime(2026, 12, 17, 13, 30, tzinfo=timezone.utc)
        result = mod.parse({"rolling_window": {"requests": 1, "limit": 4}}, now)
        self.assertEqual(result.windows[0].reset_at, "2026-12-17T16:00:00Z")
        result = mod.parse({"rolling_window": {"requests": 1, "limit": 4, "window_minutes": 60}}, now)
        self.assertEqual((result.windows[0].label, result.windows[0].reset_at), ("1-hour", None))

    def test_unknown_shapes_are_parse_pending(self):
        for payload in ({}, [], "plain text", 7, None, {"subscription": {"active": True}},
                        {"monthly": "x", "rolling_window": []}, '{"nope": 1}', {"data": "not json"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.fetch(payload)[0].unavailable_reason, "parse-pending")

    def test_http_errors_and_missing_key_fail_open(self):
        self.assertEqual(self.fetch(None, "auth-failed")[0].unavailable_reason, "auth-failed")
        self.assertEqual(self.fetch(None, "http-500")[0].unavailable_reason, "http-500")
        self.assertEqual(self.fetch(BODY, key=None)[0].unavailable_reason, "no-credentials")
        mod = self.module()
        with mock.patch.object(mod, "resolve_api_key", side_effect=RuntimeError):
            self.assertEqual(mod.fetch_chutes_quota().unavailable_reason, "fetch-error")
        with mock.patch.object(mod, "resolve_api_key", return_value="S"), \
                mock.patch.object(mod, "get_json", side_effect=RuntimeError):
            self.assertEqual(mod.fetch_chutes_quota().unavailable_reason, "fetch-error")

    def test_credential_core_then_env(self):
        mod = self.module()
        core = mock.Mock(return_value={"api_key": " core-key "})
        fake = mock.MagicMock(resolve_api_key_provider_credentials=core)
        with mock.patch.dict(sys.modules, {"hermes_cli": mock.MagicMock(), "hermes_cli.auth": fake}), \
                mock.patch.dict("os.environ", {"CHUTES_API_KEY": "env-key"}):
            self.assertEqual(mod.resolve_api_key(), "core-key")
            core.return_value = {}
            self.assertEqual(mod.resolve_api_key(), "env-key")
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.auth": None}), \
                mock.patch.dict("os.environ", {"CHUTES_API_KEY": " 'quoted' "}):
            self.assertEqual(mod.resolve_api_key(), "quoted")
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.auth": None}), \
                mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(mod.resolve_api_key())

    def test_cache_round_trip(self):
        from test_refresh_sweep import qc
        result = self.fetch(BODY)[0]
        rows = qc._expand_accounts("chutes", qc._result_to_record(result))
        self.assertEqual([w["label"] for w in rows["chutes"]["windows"]], ["4-hour", "Monthly"])
        self.assertEqual(rows["chutes"]["plan"], "Pro")


class ChutesWidgetTests(unittest.TestCase):
    def test_chutes_renders_a_dual_ring(self):
        from widget_harness import nodes, render
        record = {"windows": [{"label": "4-hour", "used_percent": 40}, {"label": "Monthly", "used_percent": 25}]}
        tree = render(component="status", statusMode="all", data={"age_s": 0, "providers": {"chutes": record}})
        ring = next((n for n in nodes(tree) if "data-ring-pair" in n.get("props", {})), None)
        self.assertIsNotNone(ring)
        self.assertEqual(ring["props"]["data-ring-pair"], "60/75")

    def test_four_hour_pace_tick_uses_a_four_hour_duration(self):
        from test_widget_monitor import run
        from widget_harness import nodes
        now = int(datetime(2030, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        iso = lambda h: datetime.fromtimestamp(now / 1000 + h * 3600, tz=timezone.utc).isoformat()  # noqa: E731
        provider = {"windows": [
            {"label": "4-hour", "used_percent": 10, "reset_at": iso(1)},      # 1h of 4h left -> 25
            {"label": "Monthly", "used_percent": 10, "reset_at": iso(360)},   # not a known duration
        ]}
        tree = run(expr="ProviderChip(" + json.dumps({"pid": "chutes", "provider": provider}) + ")",
                   now=now, enroll=False)["value"]
        ring = next(n for n in nodes(tree) if "data-ring-pair" in n.get("props", {}))
        ticks = [n["props"]["data-reset-pace"] for n in nodes(ring) if "data-reset-pace" in n.get("props", {})]
        self.assertEqual([round(t) for t in ticks], [25])


if __name__ == "__main__":
    unittest.main()
