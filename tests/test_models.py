"""Контракт новых моделей, включая граничные значения и защиту данных."""
import html
import json
from pathlib import Path
import re
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
render = runpy.run_path(str(ROOT / 'scripts/render.py'))['render']
BASE = {'result': 'Сравните варианты', 'source': 'Пример', 'limit': 'Не прогноз'}


class Models(unittest.TestCase):
    def test_roundtrip(self):
        for fields in [dict(points=[['Запад', 0, -180, 'А'], ['Восток', 90, 180, 'Б']]),
                       dict(dimensions=[1, 100, 1]), dict(nodes=['А', 'Б'], edges=[[0, 1], [1, 0]]),
                       dict(finance=[0, 0, 0, 0])]:
            spec = dict(BASE, **fields)
            with self.subTest(spec=spec):
                page = render(spec)
                data = re.search('data-payload="([^"]*)"', page)[1]
                self.assertEqual(json.loads(html.unescape(data)), spec)
                self.assertNotIn('@@', page)
                self.assertIn('github.com/Hanukashats/Schatz', page)
                self.assertNotIn('github.com', render(dict(spec, brand=False)))
                self.assertIn('<noscript>', page)

    def test_reject_invalid(self):
        for fields in [dict(dimensions=[0, 1, 2]), dict(dimensions=[1, 2, 101]),
                       dict(finance=[1, -1, 3, 5]), dict(finance=[1, False, 2, 3]),
                       dict(points=[['А', 0, 0, 'а'], ['Б', 91, 0, 'б']]),
                       dict(points=[['А', float('nan'), 0, 'а'], ['Б', 1, 0, 'б']]),
                       dict(nodes=['А','Б'], edges=[[0, 2]]), dict(nodes=['А','Б'], edges=[[0,0]]),
                       dict(nodes=['А','Б'], edges=[[0,1],[0,1]]), dict(nodes=['А',' А '], edges=[[0,1]]),
                       dict(nodes=['А','Б']), dict(stages=[['А',1],['Б',2]],dimensions=[1,1,1]),
                       dict(points=[['А',1,1,'а']]),dict(finance=[1,1,1,1], rows=[['x',1],['y',2]])]:
            with self.subTest(case=fields), self.assertRaises(ValueError):
                render(dict(BASE, **fields))

    def test_markup_stays_text(self):
        sample = '"  <i>только текст</i> & #1'
        page = render(dict(BASE, result=sample, nodes=[sample,'Б'], edges=[[0,1]],brand=False))
        self.assertNotIn('<i>',page)
        self.assertEqual(json.loads(html.unescape(re.search('data-payload="([^"]*)"',page)[1]))['nodes'][0],sample)

    def test_static_fallback(self):
        for data, value in [(dict(finance=[700,400,3000,11]),'300'),(dict(dimensions=[40,30,20]),'24'),
                            (dict(nodes=['А','Б'], edges=[[0,1]]),'А → Б'),
                            (dict(points=[['А',0,0,'а'],['Б',0,1,'б']]),'111')]:
            page = render(dict(BASE, **data))
            self.assertIn(value, page.split('<noscript>')[1].split('</noscript>')[0])
