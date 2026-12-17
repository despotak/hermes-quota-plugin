"""Service-status mark on provider chips, from the cache's ``service_status``.

Real ``desktop/plugin.js`` through the shared offline renderer; synthetic data.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from widget_harness import nodes, render, text, tooltip_text


def provider(used=20):
    return {"label": "p", "plan": None, "unavailable_reason": None, "details": [],
            "windows": [{"label": "Session", "used_percent": used, "reset_at": "2099-01-01T00:00:00Z"}]}


def entry(indicator, description="Partial outage", checked=None, url="https://status.claude.com"):
    return {"indicator": indicator, "description": description,
            "checked_at": checked or datetime.now(timezone.utc).isoformat(), "url": url}


def status(service_status):
    return render(component="status", id="anthropic", data={
        "providers": {"anthropic": provider(), "elevenlabs": provider()},
        "service_status": service_status})


def marks(tree):
    return [n for n in nodes(tree) if "data-chip-service" in n.get("props", {})]


class ServiceStatusWidgetTest(unittest.TestCase):
    def test_degraded_provider_gets_mark_and_tip_line(self):
        tree = status({"anthropic": entry("major")})
        found = marks(tree)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["props"]["data-chip-service"], "major")
        self.assertIn("Anthropic: Partial outage — status.claude.com", tooltip_text(tree))

    def test_operational_provider_has_no_mark(self):
        for ss in ({}, {"anthropic": entry("none", "All Systems Operational")}):
            tree = status(ss)
            self.assertEqual(marks(tree), [])
            self.assertNotIn("status.claude.com", tooltip_text(tree))

    def test_only_the_affected_chip_is_marked(self):
        tree = status({"elevenlabs": entry("critical", "Major outage", url="https://status.elevenlabs.io")})
        found = marks(tree)
        self.assertEqual([m["props"]["data-chip-service"] for m in found], ["critical"])
        self.assertIn("ElevenLabs: Major outage — status.elevenlabs.io", tooltip_text(tree))
        self.assertNotIn("Anthropic: ", tooltip_text(tree))

    def test_stale_or_malformed_entries_are_ignored(self):
        for bad in (entry("major", checked="2020-01-01T00:00:00Z"), entry("major", url="http://x.example"),
                    entry("bogus"), entry("major", checked="nope"), "string", None):
            self.assertEqual(marks(status({"anthropic": bad})), [], bad)
        self.assertEqual(marks(status("not-a-map")), [])

    def test_pane_card_links_to_status_page(self):
        tree = render(component="pane", id="anthropic", clickLinks=True, data={
            "providers": {"anthropic": provider()}, "service_status": {"anthropic": entry("minor", "Degraded performance")}})
        self.assertIn("Anthropic: Degraded performance", text(tree))
        self.assertEqual(tree["openedExternal"], ["https://status.claude.com"])


if __name__ == "__main__":
    unittest.main()
