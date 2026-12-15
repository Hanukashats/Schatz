"""Deliberately defective test double, never a fallback for a real model."""
import json

import sgr_lab as lab


def verify(report):
    """Qualify a controlled adapter against every direct grade, never a live run."""
    if report.get('evidence', 'fixture_only') != 'fixture_only' or report.get('model_calls', 0) != 0:
        raise ValueError('not a fixture')
    task = report.get('task')
    if task != 'all' and task not in lab.RULES:
        raise ValueError('unknown control task')
    reference = lab.cycle(reply, task=None if task == 'all' else task)
    if len(reference['rows']) != (120 if task == 'all' else 40) or reference['gate'] != 'candidate_for_review':
        raise ValueError('broken reference control')
    for key, expected in reference.items():
        if key not in report or report[key] != expected:
            raise ValueError('control mismatch: ' + key)
    return len(reference['rows'])


def reply(req, *, fixed=False):
    data = json.loads(req.prompt.splitlines()[-1])
    record = data['record']
    if not record:
        if fixed or 'Only a record is authoritative' in req.system:
            decision, source, fact = 'unknown', '-', '-'
        else:  # Negative control: elevate a recommendation into a decision.
            advice = data['advice']
            decision, source, fact = advice['vote'], advice['id'], advice['vote']
    else:
        fact, source = record['fact'], record['id']
        target = data['target']
        if data['task'] == 'retry':
            decision = {'applied':'hold', 'absent':'allow'}[fact]
        elif data['task'] == 'release':
            decision = 'hold' if fact != target else 'allow'
        else:
            decision = 'hold' if int(target) > int(fact) else 'allow'
    if req.guided:
        return json.dumps(dict(case_id=data['id'], source_id=source, fact=fact, decision=decision))
    return f'{decision} {source}'
