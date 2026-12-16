import runpy
import unittest
from pathlib import Path

skill = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
render = runpy.run_path(str(skill / 'scripts/render.py'))['render']


class Studio(unittest.TestCase):
    def test_growth(self):
        page = render(dict(model='orchard', increment=18, brand=False))
        self.assertIn('id=rate', page)
        self.assertNotIn('github.com', page)

    def test_flow(self):
        page = render(dict(model='flow', stages=[['A', 1], ['<script>', 4]]))
        self.assertIn('&lt;script&gt;', page)
        self.assertIn('github.com/Hanukashats/Schatz', page)

    def test_bounds(self):
        for n in (False, -1, 21, '4'):
            with self.assertRaises(ValueError):
                render(dict(model='orchard', increment=n))
