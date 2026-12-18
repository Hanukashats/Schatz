import json
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))


class Director(unittest.TestCase):
    def setUp(self):
        doc = (ROOT / 'references/linked.md').read_text(encoding='utf-8')
        self.spec = json.loads(doc.split('```json\n')[1].split('```')[0])

    def test_base_only(self):
        self.spec['scenarios'] = []
        page = api['render'](self.spec)
        self.assertIn('id="camera"', page)
        self.assertIn('aria-valuetext', page)
        self.assertIn('prefers-reduced-motion', page)

    def test_unchanged_goal(self):
        self.spec['scenarios'] = [['Повтор', {'slots': self.spec['controls'][next(i for i, row in enumerate(self.spec['controls']) if row[0] == 'slots')][5]}]]
        base, repeat = api['linked_plan'](self.spec)
        self.assertEqual(base, repeat)
        self.assertIn('не изменился', api['render'](self.spec))
