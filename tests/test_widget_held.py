"""A row held after an HTTP 429 renders its last reading muted, with the held note in the tooltip."""
import unittest
from widget_harness import render, nodes, text, tooltip_text


def provider(**extra):
    return {'windows': [{'label': 'Weekly', 'used_percent': 30}],
            'details': ['Last reading from 10:00 · rate-limited until 10:10'], **extra}


def values(tree):
    return [n['props'] for n in nodes(tree) if n.get('props', {}).get('className') == 'tabular-nums']


class HeldWidgetTests(unittest.TestCase):
    def test_held_row_renders_values_muted_and_struck_through(self):
        held = render(component='status', data={'age_s': 0, 'providers': {
            'anthropic': provider(held_until='2099-01-01T10:10:00+00:00')}})
        fresh = render(component='status', data={'age_s': 0, 'providers': {'anthropic': provider()}})
        self.assertEqual(values(held)[0]['children'], '70%')
        self.assertEqual(values(held)[0]['style']['textDecoration'], 'line-through')
        self.assertFalse(values(fresh)[0].get('style'))
        ring = next(n for n in nodes(held) if 'data-ring' in n.get('props', {}))
        self.assertEqual(ring['props']['data-ring'], 'muted')
        button = next(n for n in nodes(held) if n.get('type') == 'button')
        self.assertIn('held', button['props']['aria-label'])

    def test_tooltip_shows_held_detail(self):
        tree = render(component='status', data={'age_s': 0, 'providers': {
            'anthropic': provider(held_until='2099-01-01T10:10:00+00:00')}})
        tip = tooltip_text(tree)
        self.assertIn('held', tip)
        self.assertIn('Last reading from 10:00 · rate-limited until 10:10', tip)
        self.assertIn('70% left', tip)

    def test_unheld_tooltip_has_no_held_marker(self):
        tree = render(component='status', data={'age_s': 0, 'providers': {'anthropic': provider()}})
        self.assertNotIn('· held', tooltip_text(tree))

    def test_held_label_exists_in_every_bundle(self):
        import re
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / 'desktop' / 'plugin.js').read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r'^\theld: "', src, re.M)), 10)


if __name__ == '__main__':
    unittest.main()
