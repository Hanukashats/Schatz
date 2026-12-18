"""Offline storyboard and pixels; no ffmpeg, voice or network needed."""
import json
from importlib.util import find_spec
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
LINKED = ROOT / 'skills/native-operator-interaction/references/linked.md'


def scenes(data):
    source = Mock(suffix='.json')
    source.read_text.return_value = json.dumps(data)
    return movie['storyboard'](source, None)[1]


with patch.object(sys, 'path', sys.path.copy()):
    movie = runpy.run_path(str(ROOT / 'docs/movie.py'))


def have_renderer():
    if not find_spec('PIL'):
        return False
    from PIL import ImageFont
    try:
        ImageFont.truetype('DejaVuSans.ttf', 20)
    except OSError:
        return False
    return True


pixels = unittest.skipUnless(have_renderer(), 'Нужны Pillow и DejaVu Sans для отрисовки')


class Movie(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(LINKED.read_text(encoding='utf8').split('```json')[1].split('```')[0])

    def test_split_is_from_base_and_balances_on_one_scale(self):
        rows = scenes(self.data)
        self.assertEqual([s['changes'] for s in rows],
                         [[], ['slots'], ['load'], ['main'], ['main', 'slots']])
        self.assertEqual([s['distribution']['values'] for s in rows],
                         [[9000, 3000, 0], [9000, 0, 3000], [9000, 4000, 3000],
                          [0, 4000, 8000], [0, 12000, 0]])
        for s in rows:
            self.assertEqual(s['distribution']['scale'], 16000)
            self.assertEqual(sum(s['distribution']['values']), s['state']['load'])
        self.assertEqual([c[-1] for c in rows[-1]['cards']], [False, True])
        self.data['scenarios'] = [['Другая нагрузка', {'load': 17983, 'slots': 1}]]
        base, changed = scenes(self.data)
        self.assertEqual(base['distribution']['scale'], 17983)
        self.assertEqual(changed['distribution']['values'], [9000, 2000, 6983])

    def test_general_graph_is_not_the_example(self):
        self.data['nodes'][1][3] = 'max'
        self.data.pop('sites')
        self.assertIsNone(scenes(self.data)[0]['distribution'])
        self.data.update(controls=[['x', 'Сдвиг', 'м', -5, 5, -2]],
                         nodes=[['y', 'Путь', 'м', 'add', 'x', 1, 'flow'],
                                ['z', 'Остаток', 'м', 'sub', 3, 'y', 'box']],
                         views=['z'], scenarios=[['Поворот', {'x': 2}], ['Повтор', {'x': -2}]],
                         goal=['z', '<=', 1], guard=['x', '>=', 0])
        base, turn, repeat = scenes(self.data)
        self.assertEqual(turn['changes'], ['x'])
        self.assertEqual(repeat['changes'], [])
        self.assertEqual(turn['metrics'][0]['key'], 'y')
        self.assertEqual(turn['metrics'][0]['range'], [-1, 3])
        self.assertEqual(base['metrics'], repeat['metrics'])

    def test_result_must_not_look_equal_to_a_violated_threshold(self):
        self.data['goal'] = ['total', '<=', 16800]
        self.data['nodes'][-2][5] = 12000.00001
        card = scenes(self.data)[0]['cards'][0]
        self.assertFalse(card[-1])
        self.assertIn('16800.00001', card[1])
        self.data['guard'] = ['rate', '>=', 33.33333333333334]
        card = scenes(self.data)[3]['cards'][1]
        self.assertFalse(card[-1])
        self.assertIn('33.333333333333336', card[1])

    def test_unchanged_and_disconnected(self):
        self.data.pop('sites')
        self.data['controls'].append(['unused', 'Срок', 'ч', 1, 24, 1])
        self.data['scenarios'] = [['Другое', {'unused': 2}]]
        base, unrelated = scenes(self.data)
        self.assertTrue(unrelated['unrelated'])
        self.assertEqual(unrelated['cards'], base['cards'])
        self.assertEqual(unrelated['controls'][0]['key'], 'unused')
        self.data['scenarios'] = []
        self.assertEqual(scenes(self.data), [base])

    def test_phrase_cut_requires_a_nearby_audio_pause(self):
        split = movie['caption_beats']
        rate = movie['RATE']
        words = 'Убираем резерв. Считаем потери.'
        # A PCM level fixture, not speech. Two seconds, pause, two seconds.
        level = b'\x00\x30' * (2*rate)
        pause = b'\x00\x00' * (rate//2)
        self.assertEqual(split(words, level+pause+level),
                         [(0, 'Убираем резерв.'), (45, 'Считаем потери.')])
        for pcm in (b'', level+level, pause+level+level, level+level+pause):
            self.assertEqual(split(words, pcm), [(0, words)])
        self.assertEqual(split('Число 12.5 ед.', level+pause+level), [(0, 'Число 12.5 ед.')])

    @pixels
    def test_long_controls_and_ratio_in_portrait(self):
        self.data.pop('sites')
        self.data.update(controls=[['bad', 'Брак в партии', 'шт.', 1, 2000, 100],
                                   ['found', 'Найдено дефектных', 'шт.', 0, 2000, 95],
                                   ['extra', 'Ложных тревог на 10 000 исправных', 'на 10 000', 0, 1000, 500]],
                         nodes=[['flags', 'На проверку', 'шт.', 'add', 'found', 5, 'box'],
                                ['coverage', 'Доля найденного брака', '%', 'pct', 'found', 'bad', 'target']],
                         views=['flags'], scenarios=[], goal=['flags', '<=', 200], guard=['coverage', '>=', 95])
        row = dict(scenes(self.data)[0], frames=101)
        size = movie['SIZES']['vertical']
        frame = movie['poster'](size, 'DejaVuSans.ttf', 'Контроль качества', row, 1, 1)
        self.assertEqual(frame(100).size, size)

    @pixels
    def test_precise_boundary_also_fits_the_picture(self):
        self.data['guard'] = ['rate', '>=', 33.33333333333334]
        row = dict(scenes(self.data)[3], frames=101)
        for size in movie['SIZES'].values():
            frame = movie['poster'](size, 'DejaVuSans.ttf', self.data['title'], row, 4, 5)
            self.assertEqual(frame(100).size, size)

    @pixels
    def test_motion_inside_picture_without_time_strip(self):
        title, rows = movie['storyboard'](LINKED, None)
        for size in movie['SIZES'].values():
            with self.subTest(size=size):
                row = rows[1]
                row['frames'] = 101
                frame = movie['poster'](size, 'DejaVuSans.ttf', title, row, 2, len(rows))
                w, h = size
                box = (40, int(h*.30), w-40, int(h*.61))
                # Look *inside* the distribution phase, not across slides.
                a = frame(34).crop(box).tobytes()
                b = frame(49).crop(box).tobytes()
                self.assertNotEqual(a, b)
                self.assertEqual(a, frame(34).crop(box).tobytes())
                self.assertNotEqual(frame(4).crop(box).tobytes(), frame(100).crop(box).tobytes())
                result = (914, 226, 1238, 542) if w > h else (40, 880, 680, 998)
                self.assertEqual(frame(5).crop(result).tobytes(), frame(54).crop(result).tobytes())
                self.assertNotEqual(frame(54).crop(result).tobytes(), frame(90).crop(result).tobytes())
                self.assertEqual(frame(85).tobytes(), frame(100).tobytes())

    @pixels
    def test_new_graph_shows_signed_computation_in_motion(self):
        self.data.pop('sites')
        self.data.update(controls=[['x', 'Сдвиг', 'м', -5, 5, -2]],
                         nodes=[['y', 'Путь', 'м', 'add', 'x', 1, 'flow'],
                                ['z', 'Остаток', 'м', 'sub', 3, 'y', 'box']],
                         views=['z'], scenarios=[['Поворот', {'x': 2}]],
                         goal=['z', '<=', 1], guard=['x', '>=', 0])
        row = dict(scenes(self.data)[1], frames=101)
        for size in movie['SIZES'].values():
            frame = movie['poster'](size, 'DejaVuSans.ttf', 'Расстояние', row, 2, 2)
            box = (370, 165, 870, 549) if size[0] > size[1] else (40, 425, 680, 735)
            self.assertNotEqual(frame(24).crop(box).tobytes(), frame(38).crop(box).tobytes())
            self.assertEqual(frame(100).size, size)
