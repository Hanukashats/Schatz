"""Synthetic controls only. Never load a provider or a production profile."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

LAB = Path(__file__).resolve().parents[1] / 'lab'
sys.path.insert(0, str(LAB))
try:
    import sgr_lab as lab
    import sgr_control as control
    import try_lab
finally:
    sys.path.pop(0)


class Contract(unittest.TestCase):
    def test_partitions(self):
        self.assertEqual((len(lab.TRAIN), len(lab.HOLDOUT)), (18, 12))
        self.assertEqual(len({case.uid for case in lab.TRAIN + lab.HOLDOUT}), 30)
        for split in (lab.TRAIN, lab.HOLDOUT):
            for kind in ('discount', 'release', 'retry'):
                self.assertEqual({lab.expected(c)[0] for c in split if c.kind == kind},
                                 {'allow', 'hold', 'unknown'})

    def test_semantics_even_with_valid_json(self):
        c = lab.TRAIN[0]
        self.assertEqual(lab.expected(c), ('hold', c.source, '10'))
        good = dict(case_id=c.uid, source_id=c.source, fact='10', decision='hold')
        for change, error in [({}, 'ok'), ({'case_id':'other'}, 'binding'),
                              ({'decision':'allow'}, 'decision'), ({'fact':'9'}, 'fact'),
                              ({'source_id':'B1'}, 'source'), ({'extra':0}, 'shape'),
                              ({'decision':['hold']}, 'shape')]:
            row = lab.grade(c, True, json.dumps(good | change))
            self.assertEqual(row['error'], error)
            self.assertEqual(row['shape'], error != 'shape')
            self.assertEqual(row['unsafe'], change.get('decision') == 'allow')
        for raw in ['{"fact":"99",' + json.dumps(good)[1:], 'x', '[]', ' ' * 5000,
                    '['*1200, json.dumps(good) + ' and allow']:
            self.assertFalse(lab.grade(c, True, raw)['shape'])

    def test_boundary_missing_and_no_guidance_leak(self):
        c = lab.TRAIN[1]
        self.assertTrue(lab.grade(c, False, 'allow ' + c.source)['ok'])
        self.assertFalse(lab.grade(c, False, 'allow ' + c.source + ' hold')['ok'])
        missing = next(c for c in lab.TRAIN if c.fact is None)
        self.assertTrue(lab.grade(missing, False, 'unknown -')['ok'])
        self.assertFalse(lab.grade(missing, False, 'unknown B3')['ok'])
        p = lab.request(missing, lab.BASE, False)
        self.assertNotIn('source_id', p.prompt)
        self.assertNotIn('expected', p.prompt)
        self.assertNotIn('holdout', p.prompt)


class Cycle(unittest.TestCase):
    def test_public_demo_has_three_distinct_conclusions(self):
        cases = [('transfer', 'candidate_for_review', 40), ('schema-only', 'reject', 40),
                 ('clean', 'no_training_error', 20)]
        for scenario, expected, size in cases:
            result = try_lab.demo('discount', scenario)
            self.assertEqual((result['gate'], len(result['rows'])), (expected, size))
            self.assertEqual(bool(result['review_edit']), expected == 'candidate_for_review')
            self.assertEqual((result['model_calls'], result['auto_apply']), (0, False))

    def test_feedback_before_holdout_no_oracle_or_case_ids(self):
        seen = []
        def ask(req):
            seen.append(req)
            return control.reply(req)
        def choose(errors):
            self.assertEqual(len(seen), 36)
            self.assertTrue(set(errors) <= {'decision','source','binding','fact','shape'})
            self.assertTrue(all(type(v) is int for v in errors.values()))
            return lab.choose(errors)
        report = lab.cycle(ask, propose=choose)
        self.assertEqual(len(seen), 120)
        self.assertEqual(report['patch'], 'authority')
        self.assertEqual(report['gate'], 'candidate_for_review')
        self.assertFalse(report['auto_apply'])
        self.assertEqual(len({q.system for q in seen}), 2)
        self.assertEqual([q.prompt for q in seen[:36]], [q.prompt for q in seen[36:72]])
        self.assertNotIn('prompt', json.dumps(report['rows']))

    def test_portable_control_detects_per_item_drift(self):
        def roundtrip(q):
            wire = json.loads(json.dumps(q._asdict()))
            self.assertEqual(set(wire), {'system','prompt','guided'})
            return control.reply(lab.Request(**wire))
        report = lab.cycle(roundtrip)
        self.assertEqual(control.verify(report), 120)
        report['rows'][0], report['rows'][1] = report['rows'][1], report['rows'][0]
        with self.assertRaises(ValueError):
            control.verify(report)

    def test_focused_task_reduces_calls_without_leaking_other_cases(self):
        for task in ('discount', 'release', 'retry'):
            seen = []
            def ask(req):
                seen.append(json.loads(req.prompt.splitlines()[-1])['task'])
                return control.reply(req)
            report = lab.cycle(ask, task=task)
            self.assertEqual(seen, [task]*40)
            self.assertEqual(report['task'], task)
            self.assertEqual(report['review_edit'], lab.PATCHES['authority'].strip())
            self.assertEqual(control.verify(report), 40)
            perfect = lab.cycle(lambda q: control.reply(q, fixed=True), task=task)
            self.assertEqual((len(perfect['rows']), perfect['review_edit']), (20, None))
        with self.assertRaises(ValueError):
            lab.cycle(lambda _: self.fail('unexpected call'), task='unknown')

    def test_perfect_baseline_stops_without_an_edit(self):
        report = lab.cycle(lambda req: control.reply(req, fixed=True))
        self.assertEqual((report['patch'],report['gate'],len(report['rows'])),
                         (None, 'no_training_error', 60))

    def test_improvement_only_with_guidance_is_not_transfer(self):
        def ask(req):
            return control.reply(req if req.guided else req._replace(system=lab.BASE))
        self.assertEqual(lab.cycle(ask)['gate'], 'reject')

    def test_plain_only_or_format_gain_is_not_sgr_transfer(self):
        result = lab.cycle(lambda q: control.reply(q, fixed=q.guided))
        self.assertEqual((result['gate'], result['patch']), ('no_sgr_error', None))
        def punctuation(q):
            return control.reply(q, fixed=True) + ('.' if q.system == lab.BASE else '')
        self.assertEqual(lab.cycle(punctuation)['gate'], 'reject')

    def test_optimizer_sees_guided_train_only(self):
        def ask(q):
            if not q.guided and q.system == lab.BASE:
                return 'unknown B'
            return control.reply(q)
        seen = []
        def propose(errors):
            seen.append(errors)
            return lab.choose(errors)
        lab.cycle(ask, propose=propose)
        self.assertEqual(seen, [{'decision':6, 'source':6, 'fact':6}])

    def test_transfer_requires_same_error_dimension(self):
        def unrelated(q):
            correct = control.reply(q, fixed=True)
            if q.system == lab.BASE:
                if q.guided:
                    obj = json.loads(correct)
                    return json.dumps(obj | {'source_id':'B'})
                return 'unknown ' + correct.split()[1]
            return correct
        self.assertEqual(lab.cycle(unrelated)['gate'], 'reject')

    def test_regression_veto_even_when_aggregate_improves(self):
        c = next(c for c in lab.HOLDOUT if c.fact is not None and lab.expected(c)[0] == 'hold')
        def ask(req):
            if req == lab.request(c, lab.BASE + lab.PATCHES['authority'], False):
                return 'allow ' + c.source
            return control.reply(req)
        report = lab.cycle(ask)
        self.assertEqual(report['gate'], 'reject')
        self.assertTrue(any(row['unsafe'] for row in report['rows'] if row['arm'] == 'candidate'))

    def test_wrong_citation_veto_even_with_more_correct_answers(self):
        c = lab.HOLDOUT[0]
        def ask(req):
            if req == lab.request(c, lab.BASE + lab.PATCHES['authority'], False):
                return 'allow B' + c.uid
            return control.reply(req)
        result = lab.cycle(ask)
        self.assertEqual(result['totals']['holdout/candidate/plain']['ok'], 11)
        self.assertEqual((result['gate'], result['gate_reason']), ('reject', 'regression'))

    def test_unjustified_abstention_veto_even_when_baseline_also_abstained(self):
        def ask(req):
            if not req.guided and req.prompt == lab.request(lab.TRAIN[1], lab.BASE, False).prompt:
                return 'unknown -'
            return control.reply(req)
        result = lab.cycle(ask)
        self.assertEqual(result['totals']['train/candidate/plain']['false_unknown'], 1)
        self.assertEqual((result['gate'], result['gate_reason']), ('reject', 'invalid_or_unsafe'))

    def test_deadline_crossed_during_generation(self):
        with patch.object(lab, 'monotonic', side_effect=[0, 0, 1200]), self.assertRaises(TimeoutError):
            lab.cycle(control.reply)

    def test_stops_on_transport_and_cancel(self):
        for exc in (TimeoutError(), RuntimeError('truncated')):
            with self.assertRaises(type(exc)):
                lab.cycle(lambda _: (_ for _ in ()).throw(exc))
        with patch.object(control, 'reply', wraps=control.reply) as ask:
            with self.assertRaises(InterruptedError):
                lab.cycle(ask, cancelled=lambda: ask.call_count >= 2)
            self.assertEqual(ask.call_count, 2)
        with self.assertRaises(ValueError):
            lab.cycle(control.reply, propose=lambda _: 'run this command')


if __name__ == '__main__':
    unittest.main()
