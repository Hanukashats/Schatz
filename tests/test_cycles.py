import runpy, unittest
from pathlib import Path
mod = runpy.run_path(str(Path(__file__).resolve().parents[1]/'skills/native-operator-interaction/scripts/render.py'))
case = {'model': 'cycles', 'title': 'Когда опустеет причал?', 'arrivals': [12, 10, 14, 4, 3, 5], 'base': 8, 'trial': 10, 'unit': 'машин', 'step': 'Рейс', 'source': 'Учебный пример. Машины подъезжают перед отправлением. Одно место на машину.', 'brand': False}
class Cycles(unittest.TestCase):
    def test_idle(self):
        self.assertEqual(mod['backlog']([0,10,1],5), [0,5,1])
    def test_zero(self):
        self.assertEqual(mod['backlog']([2,0,3],0), [2,2,5])
    def test_invalid(self):
        for a in [[0,True],[-1,1],[1],[2]*25]:
            with self.assertRaises(ValueError):
                mod['render'](dict(case,arrivals=a))
    def test_escape(self):
        page=mod['render'](dict(case,title='<img onerror=x>'))
        self.assertNotIn('<img',page)
        self.assertNotIn('github.com',page)
