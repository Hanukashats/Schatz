"""Offline relay: route policy and rendering contract."""
import html
import itertools
import json
from pathlib import Path
import re
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))
RELAY: dict = dict(model='relay', title='Проверка', item='Запрос', source='Условный пример',
             limit='Задержка переключения не задана', brand=False,
             stations=[[n, 'server', 'Роль ' + n] for n in ['Вход', 'А', 'Б', 'В', 'Г', 'Выход']],
             paths=[[0, 1, 3, 5], [0, 2, 4, 5], [0, 1, 4, 5]], times=[60, 20, 70], unit='мс')


def chart(data):
    page = api['render'](data)
    match = re.search('data-relay="([^"]+)"', page)
    if match is None:
        raise AssertionError('No relay chart')
    return page, json.loads(html.unescape(match[1]))


class Relay(unittest.TestCase):
    def test_order_and_exhaustive_masks(self):
        _, data = chart(RELAY)
        self.assertEqual(len(data['choices']), 64)
        # Do not synthesize routes or silently prefer the smallest duration.
        for bits in itertools.product((0, 1), repeat=6):
            off = {i for i, bit in enumerate(bits) if bit}
            allowed = [i for i, row in enumerate(RELAY['paths']) if not off.intersection(row)]
            got = data['choices'][sum(2**i for i in off)]
            self.assertEqual(got, allowed[0] if allowed else -1)
        self.assertEqual(data['choices'][0], 0)
        self.assertEqual(data['choices'][2], 1)
        self.assertEqual(data['choices'][8+4], 2)
        self.assertEqual(data['choices'][2+16], -1)

    def test_shared_and_branch(self):
        _, data = chart(dict(RELAY, stations=[row for i,row in enumerate(RELAY['stations']) if i!=4],
                             paths=[[0, 1, 2, 4], [0, 1, 3, 4]], times=[80, 90]))
        self.assertEqual(data['shared'], [0, 1, 4])
        self.assertEqual(data['choices'][2], -1)
        self.assertEqual(data['choices'][4], 1)
        self.assertEqual(data['choices'][12], -1)

    def test_no_assumed_timing(self):
        page, data = chart({k:v for k,v in RELAY.items() if k not in ('times','unit')})
        self.assertNotIn('times', data)
        self.assertNotIn('unit', data)
        self.assertNotIn('мс', page.split('<noscript>')[1].split('</noscript>')[0])

    def test_offline_fallback_brand_and_injection(self):
        name = '«</script><img src=x>»'
        changed = dict(RELAY, title=name, stations=[[name, 'gateway','@@footer@@']] + RELAY['stations'][1:])
        page, data = chart(changed)
        self.assertEqual(data['stations'][0][0], name)
        self.assertEqual(page.count('<script>'), 1)
        self.assertNotIn('<img', page)
        self.assertNotIn('github.com', page)
        self.assertIn('github.com', api['render'](dict(RELAY,brand=True)))
        self.assertIn('60 мс', page.split('<noscript>')[1].split('</noscript>')[0])
        self.assertIn("connect-src 'none'", page)
        self.assertIn('prefers-reduced-motion', page)
        self.assertNotRegex(page, r'\.innerHTML|\bfetch\(|XMLHttpRequest|<script\s+src')

    def test_malformed_input(self):
        for changes in [dict(unit='s'),dict(times=None),dict(times=[1, 2]),dict(times=[1, True, 2]),
                        dict(times=[3,1,-1]),dict(times=[0,0,10**18]),dict(item=''),dict(title=' '),
                        dict(stations=[None]*6),dict(stations=[['A','server','X']]*6),
                        dict(stations=[['A','unknown','X']]+RELAY['stations'][1:]),
                        dict(paths=True),dict(paths=[None,{}]),dict(paths=[[0,1,3,5]]*3),
                        dict(paths=[[0,1,3,5],[0,1,1,5],[0,2,4,5]]),
                        dict(paths=[[0,1,3,5],[0,False,4,5],[0,2,3,5]]),
                        dict(paths=[[0,1,3,5],[0,2,4,5],[0,2,1,5]]),
                        dict(paths=[[0,1,3,5],[0,2,4,5],[0,2,4,6]]),
                        dict(paths=[[0,1,3,5],[0,2,4,5],[0,2,4]]),
                        dict(paths=[[0,1,3,5],[0,2,4,5],[1,2,4,5]]),
                        dict(paths=[[0,1,3,5],[0,2,4,5],[0,2,4,1]]),
                        dict(brand=1),dict(model='network'), dict(points=[]),dict(rows=[])]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                api['render'](dict(RELAY, **changes))
