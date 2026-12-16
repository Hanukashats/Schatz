"""Offline visual explainer. JSON on stdin, standalone HTML on stdout."""
import json
import math
import sys
from html import escape


def text(s):
    if not isinstance(s, str) or not s.strip() or len(s) > 1600:
        raise ValueError('Expected a short nonempty label')
    return escape(s)


def series(rows, unit):
    if not 2 <= len(rows) <= 16:
        raise ValueError('Use 2–16 labelled observations')
    values = [v for _, v in rows]
    if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values):
        raise ValueError('Expected finite nonnegative quantities')
    peak = max(values) or 1
    for label, value in rows:
        yield f'<p>{text(label)} · <b>{value} {text(unit)}</b></p>'
        yield f'<div class="rail"><div class="bar" style="width:{value / peak * 100:.5f}%"></div></div>'


def render(d):
    lang = text(d['lang'])
    body = [f'<h1>{text(d["result"])}</h1>', f'<p>{text(d["source"])}</p>']
    if 'anchors' in d:
        if len(d['anchors']) != 3:
            raise ValueError('Three familiar anchors required')
        body.append('<section>' + ''.join('<p>✓ ' + text(s) + '</p>' for s in d['anchors'])
                    + '<aside>→ ' + text(d['concept']) + '</aside></section>')
    if not d.get('steps') and not d.get('rows'):
        raise ValueError('Need a process or measurements')
    if 'steps' in d:
        body.append('<ol>')
        for i, (label, note) in enumerate(d['steps'], 1):
            body.append(f'<li><b>{i} · {text(label)}</b><br>{text(note)}</li>')
        body.append('</ol>')
    if 'people' in d:
        body.append('<section><h2>' + text(d['legend']) + '</h2>')
        for label, count in d['people']:
            if type(count) is not int or not 0 <= count <= 20:
                raise ValueError('Use at most 20 people per line')
            icon = '<svg aria-hidden="true" width="23" height="42" viewBox="0 0 23 42" fill="#12685e"><circle cx="11" cy="6" r="5"/><path d="M4 13H18L21 26H17V39H12V28H10V39H5V26H1Z"/></svg>'
            body.append(f'<p>{text(label)} · {count}</p>' + icon * count)
        body.append('</section>')
    if 'rows' in d:
        body.append('<section><h2>' + text(d['caption']) + '</h2>')
        body.extend(series(d['rows'], d['unit']))
        body.append('</section>')
    for question, answer in d.get('checks', []):
        body.append(f'<details><summary>{text(question)}</summary><p>{text(answer)}</p></details>')
    body.append('<footer>' + text(d['limit']) + '</footer>')
    return f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{text(d["result"])}</title>' + STYLE + '<main>' + ''.join(body) + '</main></html>'


STYLE = """<style>
body{font:18px/1.5 system-ui;background:#f2f6f7;color:#122c42;margin:0;overflow-wrap:anywhere}
main{max-width:740px;margin:auto;padding:5%}h1{font-size:clamp(26px,5vw,41px);line-height:1.13}
h2{font-size:22px}section,li,details,footer{background:white;padding:18px;border-radius:15px;margin:14px 0}
section p{margin:8px 0}aside{background:#e5e9ef;border-left:4px solid #536376;padding:12px}
ol{list-style:none;padding:0}li{position:relative;margin:28px 0;border:2px solid #157265}
li+li:before{content:'↓';position:absolute;top:-30px;left:48%}
.rail,.bar{height:16px;border-radius:4px;background:#dfe8ef}.bar{background:#086f68}
summary{cursor:pointer;color:#004e72;font-weight:bold}footer{border-left:5px solid #b65b00}
@media print{*{print-color-adjust:exact}li,section{break-inside:avoid}}
</style>"""

if __name__ == '__main__':
    print(render(json.load(sys.stdin)))
