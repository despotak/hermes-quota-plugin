"""Session + weekly windows render as two concentric rings on a status chip."""
import unittest
from widget_harness import render, nodes


def provider(*windows, **extra):
    return {'windows': [{'label': label, 'used_percent': used} for label, used in windows], **extra}


def chip_ring(pid, prov, age=0):
    tree = render(component='status', statusMode='all', data={'age_s': age, 'providers': {pid: prov}})
    return tree, next((n for n in nodes(tree) if 'data-ring-pair' in n.get('props', {})), None)


def arcs(ring):
    # The harness drops React keys; the larger radius is the outer ring.
    found = sorted((n['props'] for n in nodes(ring)
                    if n.get('type') == 'circle' and n['props'].get('strokeDasharray')),
                   key=lambda p: p['r'], reverse=True)
    return dict(zip(('outer', 'inner'), found))


class DualRingTests(unittest.TestCase):
    def test_anthropic_session_outer_week_inner(self):
        _, ring = chip_ring('anthropic', provider(('Current session', 88), ('Current week', 45)))
        self.assertIsNotNone(ring)
        self.assertEqual(ring['props']['data-ring-pair'], '12/55')
        a = arcs(ring)
        self.assertEqual(a['outer']['stroke'], 'var(--ui-red)')
        self.assertEqual(a['inner']['stroke'], 'var(--ui-green)')
        self.assertGreater(a['outer']['r'], a['inner']['r'])
        self.assertIn('Session 12%', ring['props']['aria-label'])
        self.assertIn('Week 55%', ring['props']['aria-label'])

    def test_model_scoped_week_counts_toward_the_inner_ring(self):
        _, ring = chip_ring('anthropic', provider(('Current session', 0), ('Current week', 5), ('Fable week', 70)))
        self.assertEqual(ring['props']['data-ring-pair'], '100/30')

    def test_codex_session_and_weekly(self):
        _, ring = chip_ring('openai-codex', provider(('Session', 8), ('Weekly', 1)))
        self.assertEqual(ring['props']['data-ring-pair'], '92/99')

    def test_single_window_keeps_the_single_ring(self):
        tree, ring = chip_ring('grok', provider(('Weekly Limit', 0)))
        self.assertIsNone(ring)
        self.assertTrue(any('data-ring' in n.get('props', {}) for n in nodes(tree)))

    def test_unavailable_provider_has_no_ring_pair(self):
        _, ring = chip_ring('anthropic', provider(('Current session', 10), ('Current week', 10),
                                                  unavailable_reason='auth-failed'))
        self.assertIsNone(ring)

    def test_stale_codex_keeps_the_muted_single_ring(self):
        tree, ring = chip_ring('openai-codex', provider(('Session', 8), ('Weekly', 1)), age=1000)
        self.assertIsNone(ring)
        single = next(n for n in nodes(tree) if 'data-ring' in n.get('props', {}))
        self.assertEqual(single['props']['data-ring'], 'muted')


if __name__ == '__main__':
    unittest.main()
