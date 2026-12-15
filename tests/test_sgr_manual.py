import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lab'))
try:
    import manual_lab
    import sgr_control
    import sgr_lab
finally:
    sys.path.pop(0)


class ManualTests(unittest.TestCase):
    def test_roundtrip_blinds_grades_and_labels_manual_results(self):
        turns = []

        def responder(_):
            packet = turns[-1]
            self.assertNotIn('holdout', packet)
            self.assertNotIn('expected', packet)
            system, prompt = packet.split('--- SYSTEM ---\n')[1].split('\n--- USER ---\n')
            prompt = prompt.split('\n--- END ---')[0]
            return sgr_control.reply(sgr_lab.Request(system, prompt, 'Schema: ' in prompt))

        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'scores'
            report = manual_lab.interview('retry', out, read=responder, show=turns.append)
            self.assertEqual(len(turns), 40)
            self.assertEqual(report['evidence'], 'manual_unverified')
            self.assertEqual(report['gate'], 'candidate_for_review')
            self.assertIsNone(report['model_calls'])
            self.assertNotIn('--- USER ---', out.read_text())
            self.assertFalse(json.loads(out.read_bytes())['auto_apply'])
            with self.assertRaises(ValueError):
                sgr_control.verify(report)
            with self.assertRaises(FileExistsError):
                manual_lab.interview('retry', out, read=self.fail, show=self.fail)

    def test_stop_leaves_no_report(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'scores'
            with self.assertRaises(InterruptedError):
                manual_lab.interview('retry', out, read=lambda _: ':stop', show=lambda _: None)
            self.assertFalse(out.exists())
