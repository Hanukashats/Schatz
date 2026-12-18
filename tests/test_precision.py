import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))
render = api['render']
BASE = dict(result='Баланс', source='Пример', limit='Без налогов')
FIN = dict(BASE, finance=[15, 10, 2000, 0])


class Precision(unittest.TestCase):
    def test_templates(self):
        for model in ('methods', 'attention', 'mix', 'strategy'):
            with patch.object(Path, 'read_text', autospec=True, return_value='X@@footer@@') as load:
                self.assertEqual(render(dict(model=model)), 'X' + api['CREDIT'])
                self.assertEqual(load.call_args.args[0], ROOT / 'assets' / (model + '.html'))
                self.assertEqual(render(dict(model=model, brand=False)), 'X')
                for extra in (dict(brand=1), dict(lang='ru'), dict(paths=[]), dict(chapters=[])):
                    with self.assertRaises(ValueError):
                        render(dict(model=model, **extra))

    def test_unknown_fields(self):
        garden = json.loads((ROOT / 'assets/garden.json').read_text())
        for spec in (garden, FIN, dict(model='orchard'), dict(stages=[['A', 1], ['B', 2]]),
                     dict(BASE, dimensions=[1, 2, 3]), dict(BASE, nodes=['A', 'B'], edges=[[0, 1]]),
                     dict(BASE, points=[['A', 0, 0, 'a'], ['B', 1, 1, 'b']])):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                render(dict(spec, typo=True))
        garden['lab']['typo'] = True
        with self.assertRaises(ValueError):
            render(garden)
        for key in (*BASE, 'unit', 'period'):
            with self.assertRaises(ValueError):
                render({'model': 'orchard', key: 'x'})

    def test_finance_units(self):
        for currency, symbol in [('RUB', '₽'), ('USD', '$'), ('EUR', '€')]:
            for period, label in [('месяц', 'месяц'), ('неделя', 'неделю'), ('год', 'год')]:
                page = render(dict(FIN, currency=currency, period=period))
                static, live = page.split('</noscript>')
                self.assertIn('За ' + label + ':', static)
                self.assertIn('-2000 ' + symbol, static)
                self.assertIn('от 400 шт.', static)
                self.assertIn('Результат за ' + label, live)
                self.assertIn('Цена, ' + symbol, live)
                self.assertNotIn('@@', page)
        for extra in (dict(currency='GBP'), dict(period='день'), dict(period=None), dict(currency=[])):
            with self.assertRaises(ValueError):
                render(dict(FIN, **extra))

    def test_threshold(self):
        for q, profit in [(399, -5), (400, 0), (401, 5)]:
            static = render(dict(FIN, finance=[15, 10, 2000, q])).split('</noscript>')[0]
            self.assertIn(f'За месяц: (15 − 10) × {q} − 2000 = {profit} ₽.', static)
