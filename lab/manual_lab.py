"""One request at a time: paste the final answer from a separate agent session."""
import argparse
import json
import os
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import sgr_lab as lab


def interview(task, out, read=input, show=print):
    if task not in lab.RULES:
        raise ValueError('choose one task family')
    if out.exists() or out.is_symlink():
        raise FileExistsError('choose a new report path')
    if not out.parent.is_dir():
        raise FileNotFoundError('missing report directory')

    def ask(req):
        show('\n--- SYSTEM ---\n' + req.system + '\n--- USER ---\n' + req.prompt + '\n--- END ---')
        answer = read('Final answer on ONE line (:stop to abort): ')
        if answer.strip() == ':stop':
            raise InterruptedError('stopped')
        if not answer.strip():
            raise ValueError('empty answer')
        return answer

    report = lab.cycle(ask, task=task)
    report.update(adapter='manual', evidence='manual_unverified', model_calls=None,
                  responses=len(report['rows']))
    with out.open('x', encoding='utf-8') as file:
        json.dump(report, file, sort_keys=True, indent=2)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', choices=sorted(lab.RULES), required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    print('20 or 40 answers. Fresh context each time. Do not execute actions. No answer key is sent.')
    try:
        result = interview(args.task, args.out)
    except (KeyboardInterrupt, EOFError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, 'STOP: incomplete run (' + type(exc).__name__ + ')\n')
    print(json.dumps({key:result[key] for key in ('evidence', 'responses', 'gate',
                     'gate_reason', 'review_edit', 'totals')}, indent=2))
