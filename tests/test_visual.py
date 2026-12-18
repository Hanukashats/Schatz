import json
import runpy
import unittest
from pathlib import Path

skill = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
render = runpy.run_path(str(skill / 'scripts/render.py'))['render']


class Visual(unittest.TestCase):
    def setUp(self):
        self.d = json.loads((skill / 'assets/queue.json').read_text())

    def test_artifact(self):
        html = render(self.d)
        self.assertEqual(html.strip(), (skill / 'assets/queue.html').read_text().strip())
        self.assertEqual(html.count('<svg'), 20)
        self.assertEqual(html.count('<li>'), 3)
        self.assertIn('width:25.00000%', html)

    def test_change_data(self):
        self.d.update(rows=[['<script>', 1], ['B', 5]])
        html = render(self.d)
        self.assertNotIn('<script>', html)
        self.assertIn('width:20.00000%', html)

    def test_no_fake_data(self):
        del self.d['rows']
        self.assertNotIn('class="bar"', render(self.d))
        del self.d['steps']
        with self.assertRaises(ValueError):
            render(self.d)

    def test_reject_bad_numbers(self):
        for bad in (-1, float('nan'), True):
            self.d['rows'][0][1] = bad
            with self.assertRaises(ValueError):
                render(self.d)

    def test_lab(self):
        d = json.loads((skill / 'assets/garden.json').read_text())
        self.assertEqual(render(d).strip(), (skill / 'assets/garden.html').read_text().strip())
        d['lab']['frames'][1][3] = '</script><img src=x>'
        self.assertNotIn('<img src=x>', render(d))
        d['lab']['frames'][1][1] = -1
        with self.assertRaises(ValueError):
            render(d)
