import json
import runpy
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(root/'scripts/render.py'))

class Design(unittest.TestCase):
    def test_styles(self):
        d = json.loads((root/'assets/queue.json').read_text())
        variants = [api['render'](dict(d, theme=t, brand=False)) for t in api['PALETTES']]
        self.assertEqual(len(set(variants)), 8)
        for page in variants:
            self.assertNotIn('github.com', page)
            self.assertIn('<details>', page)
        self.assertIn('github.com', api['render'](dict(d, edition='studio')))
