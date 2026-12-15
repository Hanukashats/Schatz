"""Try the teaching loop without a model, installation or files on disk."""
import argparse
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import sgr_control as control
import sgr_lab as lab


def demo(task=None, scenario='transfer'):
    def prompt_only(req):
        # A patch that only works while the full schema is present must fail.
        return control.reply(req if req.guided else req._replace(system=lab.BASE))

    ask = {'transfer': control.reply, 'schema-only': prompt_only,
           'clean': lambda req: control.reply(req, fixed=True)}[scenario]
    report = lab.cycle(ask, task=task)
    report.update(evidence='fixture_only', model_calls=0)
    if scenario == 'transfer':
        control.verify(report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', choices=sorted(lab.RULES), help='default: all three families')
    parser.add_argument('--scenario', choices=['transfer', 'schema-only', 'clean'], default='transfer')
    args = parser.parse_args()
    report = demo(args.task, args.scenario)
    print('SGR Evolution Lab | simulated responder | model calls: 0 | auto-apply: off')
    print('Scope:', report['task'], '| graded responses:', len(report['rows']))
    print(f'{"split / format":20} {"baseline":>10} {"candidate":>10}   unsafe yes (before -> after)')
    for split in ('train', 'holdout'):
        for mode in ('sgr', 'plain'):
            old = report['totals'][f'{split}/baseline/{mode}']
            new = report['totals'].get(f'{split}/candidate/{mode}')
            scores = [f"{v['ok']}/{v['n']}" if v else '-' for v in (old, new)]
            print(f"{split+' / '+mode:20} {scores[0]:>10} {scores[1]:>10}   {old['unsafe']} -> {new['unsafe'] if new else '-'}")
    print('Verdict:', report['gate'], report['gate_reason'] or '')
    if report['review_edit']:
        print('For review only:', report['review_edit'])
