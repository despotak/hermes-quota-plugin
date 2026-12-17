"""Status bar (mode 'all') steps chip density down as the chip count grows."""
import unittest

from widget_harness import nodes, render, text

IDS = ['anthropic', 'openai-codex', 'deepseek', 'gemini', 'grok', 'kimi', 'zai', 'cursor', 'minimax']


def providers(ids):
    return {pid: {'windows': [{'label': 'Current session', 'used_percent': 30},
                              {'label': 'Current week', 'used_percent': 60}]} for pid in ids}


def bar(n=None, ids=None, storage=None, **extra):
    ids = ids or IDS[:n]
    return render(component='status', statusMode='all', storage=storage or {},
                  data={'age_s': 0, 'providers': providers(ids)}, **extra)


def chips(tree):
    return [n for n in nodes(tree) if n.get('type') == 'button' and 'data-density' in n.get('props', {})]


def container_density(tree):
    return tree['props']['data-density']


class DensityLevelTests(unittest.TestCase):
    def test_three_providers_are_full(self):
        tree = bar(3)
        self.assertEqual(container_density(tree), 'full')
        self.assertEqual({c['props']['data-density'] for c in chips(tree)}, {'full'})
        self.assertIn('%', text(chips(tree)[0]))
        self.assertIn('Anthropic', text(chips(tree)[0]))

    def test_five_providers_are_compact_without_percent_sign(self):
        tree = bar(5)
        self.assertEqual(len(chips(tree)), 5)
        self.assertEqual({c['props']['data-density'] for c in chips(tree)}, {'compact'})
        visible = text(chips(tree)[0])
        self.assertNotIn('%', visible)
        self.assertIn('Anthropic', visible)
        self.assertIn('%', chips(tree)[0]['props']['aria-label'])

    def test_eight_providers_are_meter_with_monogram(self):
        tree = bar(8)
        self.assertEqual(len(chips(tree)), 8)
        self.assertEqual({c['props']['data-density'] for c in chips(tree)}, {'meter'})
        first = chips(tree)[0]
        self.assertEqual(text(first).strip(), 'A')
        self.assertNotIn('%', text(first))

    def test_boundaries(self):
        for n, level in ((3, 'full'), (4, 'compact'), (6, 'compact'), (7, 'meter')):
            self.assertEqual(container_density(bar(n)), level, n)

    def test_narrow_window_steps_down_one_level(self):
        from test_widget_monitor import run
        got = run(expr='[statusDensity(3,true),statusDensity(5,true),statusDensity(8,true),statusDensity(3,false)]',
                  enroll=False)['value']
        self.assertEqual(got, ['compact', 'meter', 'meter', 'full'])


class MeterAccessibilityTests(unittest.TestCase):
    def test_aria_label_keeps_full_name_and_value(self):
        tree = bar(8)
        label = chips(tree)[0]['props']['aria-label']
        self.assertIn('Anthropic', label)
        self.assertIn('%', label)
        self.assertNotEqual(text(chips(tree)[0]).strip(), label)

    def test_dual_ring_and_pace_survive_every_level(self):
        for n in (3, 5, 8):
            tree = bar(n)
            rings = [x for x in nodes(tree) if 'data-ring-pair' in x.get('props', {})]
            self.assertEqual(len(rings), n, n)
            self.assertIn('Session', rings[0]['props']['aria-label'])

    def test_stale_codex_keeps_muted_ring_in_meter(self):
        tree = render(component='status', statusMode='all',
                      data={'age_s': 1000, 'providers': providers(IDS[:8])})
        codex = next(c for c in chips(tree) if 'OpenAI Codex' in c['props']['aria-label'])
        self.assertEqual(codex['props']['data-density'], 'meter')

    def test_compact_balance_drops_currency_code(self):
        def bal(pid):
            return {'windows': [], 'details': [], 'api_calls_available': True,
                    'account_balances': [{'currency': 'USD', 'total_balance': '14.98'}]}
        data = {'age_s': 0, 'providers': {pid: bal(pid) for pid in ('deepseek', 'deepinfra', 'openrouter', 'elevenlabs')}}
        tree = render(component='status', statusMode='all', data=data)
        for c in chips(tree):
            self.assertEqual(c['props']['data-density'], 'compact')
        shown = text(chips(tree)[0])
        aria = chips(tree)[0]['props']['aria-label']
        self.assertIn('$14.98', shown)
        self.assertNotIn('USD', shown)
        self.assertIn('USD', aria)


class PinTests(unittest.TestCase):
    def test_pins_filter_and_set_density_from_pinned_count(self):
        tree = bar(8, storage={'pinnedProviders': ['anthropic', 'deepseek']})
        names = [c['props']['aria-label'] for c in chips(tree)]
        self.assertEqual(len(names), 2)
        self.assertTrue(any('Anthropic' in n for n in names))
        self.assertTrue(any('DeepSeek' in n for n in names))
        self.assertEqual(container_density(tree), 'full')

    def test_empty_pins_show_everything(self):
        for storage in ({}, {'pinnedProviders': []}, {'pinnedProviders': 'junk'}):
            self.assertEqual(len(chips(bar(5, storage=storage))), 5)

    def test_pins_matching_nothing_fall_back_to_all(self):
        tree = bar(5, storage={'pinnedProviders': ['not-a-provider']})
        self.assertEqual(len(chips(tree)), 5)

    def test_single_pin_renders_only_that_provider(self):
        tree = render(component='status', statusMode='all', storage={'pinnedProviders': ['grok']},
                      data={'age_s': 0, 'providers': providers(IDS[:5])})
        found = chips(tree)
        self.assertEqual(len(found), 1)
        self.assertIn('xAI Grok', found[0]['props']['aria-label'])


if __name__ == '__main__':
    unittest.main()
