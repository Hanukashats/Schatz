import copy
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))
render = api['render']


class Linked(unittest.TestCase):
    def setUp(self):
        example = (ROOT / 'references/linked.md').read_text(encoding='utf-8')
        self.d = json.loads(example.split('```json\n')[1].split('```')[0])

    def test_scenarios(self):
        states = api['linked_plan'](self.d)
        self.assertEqual([(s['total'], s['miss']) for s in states],
                         [(16800, 0), (30000, 3000), (34800, 3000),
                          (64800, 8000), (26400, 0)])
        self.assertAlmostEqual(states[2]['rate'], 81.25)
        self.assertAlmostEqual(states[3]['rate'], 100/3)

    def test_fallback_and_escaping(self):
        self.d['title'] = '</script><img src=x> @@footer@@'
        page = render(self.d)
        self.assertIn('&lt;/script&gt;', page)
        self.assertNotIn('<img src=x>', page)
        self.assertNotIn('github.com', page)
        self.assertIn('16800', page.split('<noscript>')[1].split('</noscript>')[0])
        self.assertIn('Natural Earth', page)
        self.d.pop('sites')
        self.assertNotIn('Natural Earth', render(self.d))

    def test_invalid_inputs(self):
        d = self.d
        for k, v in [('controls', []), ('brand', 1), ('views', ['none']),
                     ('scenarios', [['x', {'slots':7}]]), ('extra', 1),
                     ('controls', d['controls'] + [d['controls'][0]]),
                     ('controls', [['load','L','e',0,5,True]]),
                     ('nodes', list(reversed(d['nodes']))), ('goal', ['rate', '==', 99]),
                     ('history', [[4, float('nan')]]), ('history', [[False, 99]]),
                     ('sites', [['A', 91, 0, 'main'], ['B', 0, 0, 'load']]),
                     ('sites', [['A', 12, 0, 'first'], ['B', 0, 1, 'rate']])]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                render(dict(d, **{k:v}))
        for index, value in [(0,'constructor'), (0,'main'), (3,'eval'),
                             (4,'miss'), (4,'spare'), (5, True), (6,'html')]:
            invalid = copy.deepcopy(d)
            invalid['nodes'][0][index] = value
            with self.assertRaises(ValueError):
                render(invalid)

    def test_undefined_ratio(self):
        self.d['controls'][0][3:6] = [0, 1000, 0]
        self.d['scenarios'] = []
        with self.assertRaises(ValueError):
            render(self.d)

    def test_lessons(self):
        for model in ('methods','strategy','mix','attention'):
            page = render({'model':model, 'brand':False})
            self.assertNotIn('@@footer@@',page)
            self.assertNotIn('github.com',page)
            self.assertIn('<noscript>',page)
            self.assertNotRegex(page, r'innerHTML|eval\(|fetch\(|<script\s+src')
            with self.assertRaises(ValueError):
                render({'model':model, 'source':'Наблюдения'})
        self.assertGreaterEqual(render({'model':'methods'}).count('<details data-group='),12)
