"""Check the gallery against standalone renderings, not a second set of numbers."""
import html
import json
from pathlib import Path
import re
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/native-operator-interaction'
api = runpy.run_path(str(SKILL / 'scripts/render.py'))


def example(name):
    doc = (SKILL / 'references' / (name + '.md')).read_text(encoding='utf-8')
    return json.loads(doc.split('```json\n', 1)[1].split('```', 1)[0])


class Studio20(unittest.TestCase):
    def test_quality_independent_counts(self):
        data = example('quality')
        states = api['linked_plan'](data)
        self.assertEqual(len(states), 4)
        passed = []
        for s in states:
            hit = s['bad'] * s['recall'] / 100
            missed = s['bad'] - hit
            additional = (10000 - s['bad']) * s['falsebp'] / 10000
            self.assertAlmostEqual(s['precision'], hit / (hit + additional) * 100)
            self.assertAlmostEqual(s['coverage'], (1 - missed / s['bad']) * 100)
            passed.append(s['coverage'] >= 95 and s['precision'] >= 50)
        self.assertEqual(passed, [False,False,True,False])
        self.assertEqual((states[0]['found'],states[0]['extra']), (95,495))
        self.assertLess(states[-1]['precision'], 2)
        data['scenarios'] = [['No alerts', {'falsebp':0, 'recall':0}]]
        with self.assertRaises(ValueError):
            api['render'](data)

    def test_gallery_matches_sources(self):
        gallery = runpy.run_path(str(ROOT / 'docs/gallery.py'))['gallery']()
        keys = re.findall(r'<button data-open="([a-z]+)"', gallery)
        embedded = re.findall(r'<template id="src-([a-z]+)">(.*?)</template>', gallery, re.S)
        self.assertEqual(keys, [k for k,_ in embedded])
        self.assertEqual(len(set(keys)), 9)
        self.assertEqual(len(keys), 9)
        self.assertIn('beacon', keys)
        self.assertNotIn('allow-same-origin', gallery)
        for key, source in embedded:
            spec = example(key) if key in ('quality','linked') else {'model':key}
            self.assertEqual(html.unescape(source), api['render'](spec) + '\n')
