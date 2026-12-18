import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
api = runpy.run_path(str(ROOT / 'scripts/render.py'))
render = api['render']


class Curiosity(unittest.TestCase):
    def test_story_routes(self):
        for level in ('tale', 'explore', 'daily', 'work', 'lab'):
            page = render(dict(model='beacon', level=level, brand=False))
            self.assertIn('data-level="'+level+'"', page)
            self.assertIn('<noscript>', page)
            self.assertIn('prefers-reduced-motion', page)
            self.assertIn('4 из 8', page)
            self.assertIn('4 из 5', page)
            self.assertNotRegex(page, r'@@|github.com|innerHTML|eval\(|fetch\(|<script src')
        self.assertIn('github.com', render(dict(model='beacon')))
        for extra in [dict(level='other'),dict(level=[]),dict(level=None),dict(brand=1),
                      dict(level='</script>'),dict(count=123),dict(source='Observed')]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                render(dict(model='beacon', **extra))

    def test_optional_reader_bridges(self):
        src = (ROOT / 'references/linked.md').read_text(encoding='utf-8')
        spec = json.loads(src.split('```json')[1].split('```')[0])
        spec.pop('bridges',None)
        self.assertIn('id="tempo"',render(spec))
        spec['bridges'] = {'tale':['</script><img src=x>', 'Фонарь — узел.', 'Это не датчик.']}
        page = render(spec)
        self.assertNotIn('<img src=x>',page)
        self.assertIn('id="lens"',page)
        for invalid in [[],{}, {'daily':['A','B']}, {'tale':['A','B','']},
                        {'x':['A','B','C']},{'lab':['A',5,'C']}]:
            with self.subTest(bridges=invalid), self.assertRaises(ValueError):
                render(dict(spec,bridges=invalid))
