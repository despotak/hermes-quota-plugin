"""Offline ElevenLabs character-window contracts, synthetic data only."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quota_providers import PROVIDER_FETCHERS  # noqa: E402
from quota_providers import elevenlabs as mod  # noqa: E402

KEY = "SYNTHETIC_SECRET"
PAYLOAD = {"tier": "creator", "character_count": 25000, "character_limit": 100000,
           "next_character_count_reset_unix": 1800000000}


class ElevenLabsTests(unittest.TestCase):
    def run_fetch(self, payload, error=None, env=True):
        environ = {"ELEVENLABS_API_KEY": KEY} if env else {}
        with mock.patch.dict("os.environ", environ, clear=True), \
                mock.patch.object(mod, "get_json", return_value=(payload, error)) as get:
            result = mod.fetch_elevenlabs_quota()
        self.assertNotIn(KEY, repr(result))
        return result, get

    def test_registered(self):
        self.assertEqual(PROVIDER_FETCHERS["elevenlabs"].__module__, "quota_providers.elevenlabs")

    def test_window(self):
        result, get = self.run_fetch(PAYLOAD)
        self.assertEqual(get.call_args.args, ("https://api.elevenlabs.io/v1/user/subscription", KEY))
        self.assertEqual(get.call_args.kwargs["key_header"], "xi-api-key")
        self.assertIsNone(result.unavailable_reason)
        self.assertEqual(result.plan, "Creator")
        w, = result.windows
        self.assertEqual((w.label, w.used_percent, w.reset_at), ("Monthly characters", 25.0, "2027-01-15T08:00:00Z"))
        self.assertEqual(result.details, ["25,000 / 100,000 characters"])

    def test_no_credentials(self):
        result, get = self.run_fetch(PAYLOAD, env=False)
        self.assertEqual(result.unavailable_reason, "no-credentials")
        get.assert_not_called()

    def test_http_error_reason(self):
        self.assertEqual(self.run_fetch(None, "auth-failed")[0].unavailable_reason, "auth-failed")

    def test_bad_shapes(self):
        for bad in ([], {}, {**PAYLOAD, "character_limit": 0}, {**PAYLOAD, "character_count": "x"},
                    {**PAYLOAD, "character_count": True}):
            self.assertEqual(self.run_fetch(bad)[0].unavailable_reason, "parse-pending")

    def test_over_limit_clamped_and_no_reset(self):
        p = {**PAYLOAD, "character_count": 150000}
        del p["next_character_count_reset_unix"]
        w = self.run_fetch(p)[0].windows[0]
        self.assertEqual(w.used_percent, 100.0)
        self.assertIsNone(w.reset_at)


if __name__ == "__main__":
    unittest.main()
