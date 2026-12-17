"""Known spherical distances and map boundaries, not a navigation test."""
import hashlib
import html
import json
from pathlib import Path
import re
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))
BASE = {'result': 'Сравните', 'source': 'Пример', 'limit': 'Не навигатор', 'brand': False}
POINTS = [['Стокгольм', 59.3241, 18.0663, 'Начните с западного берега Балтики. Какой из трёх заходов сильнее всего удлиняет путь?'], ['Висбю', 57.6337, 18.3, 'Готланд лежит к югу от прямой линии между Стокгольмом и Мариехамном.'], ['Мариехамн', 60.097, 19.949, 'Аландские острова. Сравните направление линии до и после этой точки.'], ['Турку', 60.4539, 22.255, 'Последний поворот перед Хельсинки. Что изменится, если соединить соседние точки напрямую?'], ['Хельсинки', 60.1638, 24.9325, 'Конец маршрута. Верните все точки и сравните с вариантом без Висбю.']]


def route(points):
    page = api['render'](dict(BASE, points=points))
    match = re.search('data-chart="([^"]+)"', page)
    if not match:
        raise AssertionError('No local map geometry')
    return page, json.loads(html.unescape(match[1]))


class Atlas(unittest.TestCase):
    def test_basemap_integrity(self):
        data = (ROOT / 'assets/atlas.json').read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual(hashlib.sha256(data).hexdigest(), '4963ff270f5866200c6506e51fb736c115e6b5f3f666858ce10fa611c51a8aea')
        self.assertEqual(set(json.loads(data)), {'land', 'rivers', 'lakes'})

    def test_windows_checkout_and_modified_data(self):
        data = (ROOT / 'assets/atlas.json').read_bytes().replace(b'\r\n', b'\n')
        normal = route(POINTS)[0]
        with patch.object(Path, 'read_bytes', return_value=data.replace(b'\n', b'\r\n')):
            self.assertEqual(normal, route(POINTS)[0])
        with patch.object(Path, 'read_bytes', return_value=data[:-10]):
            with self.assertRaisesRegex(ValueError, 'atlas.json'):
                route(POINTS)
        with patch.object(Path, 'read_bytes', side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(ValueError, 'atlas.json'):
                route(POINTS)

    def test_distance_and_detours(self):
        page, data = route(POINTS)
        self.assertAlmostEqual(data['total'], 762.408137, places=5)
        for row, expected in zip(data['options'], (420.260687, 725.924532, 754.293654)):
            self.assertAlmostEqual(row['total'], expected, places=5)
            self.assertAlmostEqual(row['via']-row['direct'], row['gain'], places=6)
        self.assertEqual(len(data['options']), 3)
        self.assertIn('342,1', page.split('<noscript>')[1].split('</noscript>')[0])
        self.assertIn('Natural Earth', page)
        self.assertNotIn('github.com', page)
        self.assertRegex(page, r'id="land" d="M[^"]{150,}')
        self.assertNotRegex(page, r'<(?:script|img|link) [^>]*(?:src|href)=|\bfetch\(')

    def test_date_line(self):
        _, data = route([['A', 0, 179, 'a'], ['B', 0, -179, 'b']])
        self.assertAlmostEqual(data['total'], 222.39016, places=4)
        self.assertGreater(data['half'], 50000)
        self.assertEqual(data['options'], [])

    def test_no_spurious_shortcut(self):
        for latitude in (-90, 0, 90):
            points = [['Точка', latitude, 14, 'А']] * 12
            _, data = route(points)
            self.assertEqual(data['total'], 0)
            self.assertEqual(len(data['options']), 10)
            self.assertEqual(sum(r['gain'] for r in data['options']), 0)
        _, data = route([['А', 0, 0, '1'], ['Б', 0, 1, '2'], ['В', 0, 2, '3']])
        self.assertAlmostEqual(data['options'][0]['gain'], 0)

    def test_original_and_escape(self):
        raw = ['</script><img src=x>', 10, 10, '@@chart@@ & <i>']
        page, _ = route([POINTS[0], raw, POINTS[-1]])
        self.assertNotIn('<img src=x>', page)
        self.assertNotIn('<i>', page)
        payload = re.search('data-payload="([^"]+)"', page)
        assert payload is not None
        self.assertEqual(json.loads(html.unescape(payload[1]))['points'][1], raw)
        self.assertNotIn('.innerHTML', page)

    def test_bad_rows(self):
        for row in (None, {}, 'abcd', ['X', True, 2, 'B'], ['X', 1, 2], ['X', 1, 181, 'b']):
            with self.subTest(row=row), self.assertRaises(ValueError):
                route([POINTS[0], row])

    def test_regional_rivers(self):
        page, _ = route([['Казань', 55.75, 49.12, 'А'], ['Чебоксары', 56.13, 47.25, 'Б'],
                         ['Нижний Новгород', 56.33, 44, 'В']])
        self.assertRegex(page, r'id="rivers" d="M[^"]{50,}')
        self.assertLess(len(page.encode()), 120000)
