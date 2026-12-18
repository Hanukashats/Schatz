"""The offline region model. Browser exercise: references/region.md."""
import html
import json
import math
from pathlib import Path
import re
import runpy
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
SCRIPT = ROOT / 'scripts/render.py'
render = runpy.run_path(str(SCRIPT))['render']


def attribute(page, name):
    return json.loads(html.unescape(re.search(r'data-' + name + r'="([^"]+)"', page)[1]))


class Region(unittest.TestCase):
    def setUp(self):
        self.spec: dict = dict(model='region', brand=False, question='Какая зона первая?',
                               source='Синтетический пример', periods=['До', 'После'], cities=[
            dict(name='Бор', lat=56.35, lon=44.08, population=10000, minutes=40, counts=[7, 10]),
            dict(name='Городец', lat=56.65, lon=43.47, population=5000, minutes=30, counts=[4, 8])])

    def test_explicit_data_drive_the_map_and_static_answer(self):
        page = render(self.spec)
        self.assertIn('<h1>Какая зона первая?</h1>', page)
        self.assertIn('Синтетический пример', page)
        self.assertNotRegex(page, 'Португал|Лиссабон|Январь|Эвора|Браганса|github.com|@@|<!--POINTS')
        first, second = attribute(page, 'positions')
        self.assertGreater(first[0], second[0])
        self.assertGreater(first[1], second[1])
        self.assertRegex(page, r'id="rivers" d="M[^"]+')
        self.assertEqual(attribute(page, 'payload')['cities'], self.spec['cities'])
        fallback = page.split('<noscript>')[1].split('</noscript>')[0]
        for s in ('Бор', 'Городец', 'До', 'После', '0,7', '0,8', '1,6', '40', '30'):
            self.assertIn(s, fallback)

    def test_legacy_call_and_footer(self):
        page = render({'model': 'region', 'brand': False})
        self.assertNotIn('github.com', page)
        self.assertIn('github.com', render({'model': 'region'}))
        for element in ('map warm water halos pins heat access hydro legend coverage month time '
                        'metric minutes limit only result winner why rows detail reset').split():
            self.assertEqual(page.count('id="' + element + '"'), 1)
        data = attribute(page, 'payload')
        self.assertEqual(data['periods'], ['Январь', 'Февраль', 'Март'])
        self.assertEqual(len(data['cities']), 6)
        self.assertEqual(data['cities'][3]['population'], 100000)
        self.assertEqual(data['cities'][1]['counts'], [40, 35, 28])
        self.assertIn('Числа учебные', page)

    def test_strict_contract_never_falls_back_on_bad_input(self):
        for field in ('question', 'source', 'periods', 'cities'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                render({k: v for k, v in self.spec.items() if k != field})
        for changes in (dict(brand=1), dict(extra=1), dict(source=' '), dict(question=7),
                        dict(periods='ab'), dict(periods=['До']), dict(periods=['До', None]),
                        dict(periods=['До', ' до ']), dict(periods=[''] * 25), dict(cities={}),
                        dict(cities=self.spec['cities'][:1]), dict(cities=[None, 'abcd']),
                        dict(threshold=True), dict(threshold=-1), dict(threshold=1441)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                render(dict(self.spec, **changes))
        for changes in (dict(brand=None), dict(threshold=15), dict(cities=[]), dict(periods=None)):
            with self.subTest(partial=changes), self.assertRaises(ValueError):
                render(dict(model='region', **changes))

    def test_city_contract_and_numbers(self):
        first, second = self.spec['cities']
        cases = dict(name=['', ' БОР ', None, 'a' * 161, '\0', '\ud800'],
                     lat=[True, '1', 91, -91, float('nan'), 10**400], lon=[181, -181, float('inf')],
                     population=[0, -1, 1.5, True, 1000000001], minutes=[False, -1, 1441, 30.5],
                     counts=[None, [], '45', [1], [1, 2, 3], [0, -1], [0, 0.5], [True, 1],
                             [0, 1000001], [1, '2'], [1, float('nan')]], rate=[4])
        for key, values in cases.items():
            for v in values:
                with self.subTest(field=key, bad=v), self.assertRaises(ValueError):
                    render(dict(self.spec, cities=[first, dict(second, **{key: v})]))
        for key in second:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                render(dict(self.spec, cities=[first, {k: v for k, v in second.items() if k != key}]))

    def test_escape_once_including_template_tokens_and_noscript(self):
        raw = '"</noscript></script><img src=x onerror=alert(1)> & @@footer@@ @@land@@'
        self.spec['cities'][1]['name'] = raw
        self.spec.update(source=raw, question=raw, periods=['До', raw])
        page = render(self.spec)
        self.assertNotRegex(page, r'<img|\.innerHTML|\beval\(|\bfetch\(|<script [^>]*src=|github.com')
        self.assertIn(html.escape(raw), page)
        self.assertEqual(attribute(page, 'payload')['cities'][1]['name'], raw)
        self.assertEqual(attribute(page, 'payload')['periods'][1], raw)

    def test_ties_zeros_and_the_inclusive_boundary(self):
        a, b = self.spec['cities']
        a.update(counts=[8, 0])
        page = render(dict(self.spec, threshold=30))
        self.assertIn('поровну: Бор, Городец · 0,8', page)
        self.assertIn('До 30 мин включительно: 1 из 2. Заявок за порогом: 8.', page)
        a.update(counts=[0, 0])
        b.update(counts=[0, 1], population=10**9)
        page = render(dict(self.spec, threshold=0))
        self.assertIn('Максимум по числу заявок: нет заявок', page)
        self.assertIn('После: 1 / 0,000001', page)
        self.assertEqual(attribute(page, 'payload')['threshold'], 0)
        self.assertNotRegex(page, 'Infinity|NaN')

    def test_limits_and_coincident_badges(self):
        city = self.spec['cities'][0]
        periods = [str(i) for i in range(24)]
        cities = [dict(city, name='Н' * 155 + str(i), counts=[10**6] * 24,
                       lat=90, lon=180, minutes=1440) for i in range(12)]
        spec = dict(self.spec, cities=cities, periods=periods, threshold=1440)
        page = render(spec)
        pins = attribute(page, 'markers')
        self.assertEqual(len(pins), 12)
        self.assertEqual(len(set(map(tuple, attribute(page, 'positions')))), 1)
        for i, pin in enumerate(pins):
            self.assertLessEqual(max(map(abs, pin)), 510)
            self.assertTrue(all(math.dist(pin, other) >= 170 for other in pins[:i]))
        with self.assertRaises(ValueError):
            render(dict(spec, cities=cities + [dict(cities[0], name='Ещё')]))
        with self.assertRaises(ValueError):
            render(dict(spec, periods=periods + ['24'], cities=[dict(c, counts=[1]*25) for c in cities]))

    def test_cli_invalid_input_is_atomic(self):
        self.spec['cities'][0]['population'] = False
        result = subprocess.run([sys.executable, '-IB', str(SCRIPT)], capture_output=True,
                                input=json.dumps(self.spec).encode())
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b'')
        self.assertIn('population', result.stderr.decode())
        self.assertNotIn(b'Traceback', result.stderr)

    def test_documented_example_cli_matches_python(self):
        doc = (ROOT / 'references/region.md').read_text(encoding='utf-8')
        raw = doc.split('```json\n')[1].split('```')[0]
        spec = json.loads(raw)
        page = render(spec)
        self.assertEqual(spec, json.loads(raw))
        self.assertEqual(attribute(page, 'payload'), spec)
        self.assertIn('Максимум по числу заявок: Бор · 7. На 1 000 жителей: Городец · 0,8.', page)
        self.assertIn('Заявок за порогом: 13.', page)
        self.assertEqual(page.count('<li>'), len(spec['cities']) * len(spec['periods']))
        self.assertEqual(subprocess.check_output([sys.executable, '-IB', str(SCRIPT)],
                                                 input=raw.encode()), (page+'\n').encode())
