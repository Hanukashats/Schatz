import runpy, unittest
from pathlib import Path

render = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction/scripts/render.py'))['render']
DATA = {'model': 'story', 'title': 'Почему машины остались на берегу?', 'icons': ['car', 'boat', 'house'], 'labels': ['Причал', 'Паром', 'Другой берег'], 'total': 12, 'capacity': 8, 'control': 'Мест на пароме', 'chapters': [['До гудка', 'Все машины уже у воды. Сколько останется на причале после одного рейса?'], ['Один рейс', 'Каждая точка — машина. Паром забирает по одной на каждое свободное место. Остальные ждут.'], ['Добавьте места', 'Передвиньте ползунок. Когда очередь исчезнет, добавьте ещё одно место. Почему никто больше не переехал?']], 'source': 'Учебная модель. Одна партия, без новых поступлений и потерь.', 'brand': False}

class Story(unittest.TestCase):
    def test_story(self):
        page = render(DATA)
        self.assertIn('Останется: 4', page)
        self.assertNotIn('github.com', page)
        self.assertIn('github.com', render(dict(DATA, brand=True)))

    def test_reject(self):
        for change in [dict(total=True), dict(capacity=-1), dict(icons=['x']*3), dict(chapters=[]), dict(rows=[]), dict(total=25)]:
            with self.assertRaises(ValueError):
                render(dict(DATA, **change))

    def test_text(self):
        self.assertNotIn('</script><img', render(dict(DATA, title='</script><img')))
