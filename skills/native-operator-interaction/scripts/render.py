"""Offline visual explainer. JSON on stdin, standalone HTML on stdout."""
import hashlib
import json
import math
import sys
from html import escape
from pathlib import Path
import re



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



def only(d, allowed):
    if not isinstance(d, dict) or set(d) - allowed:
        raise ValueError('Unsupported fields for this model')


def lab(m, lang):
    only(m, set('question analogy names unit axis frames rule'.split()))
    ru = lang.startswith('ru')
    def tr(a, b):
        return a if ru else b
    frames = m['frames']
    if not 2 <= len(frames) <= 61:
        raise ValueError('2–61 ordered states')
    data = []
    for label, a, b, note in frames:
        text(label)
        text(note)
        if not all(type(v) in (float, int) and 0 <= v <= 1e15 for v in (a, b)):
            raise ValueError('Compare nonnegative finite numbers in one unit')
        data.append([label, a, b, note])
    title, unit = text(m['question']), text(m['unit'])
    first, second = map(text, m['names'])
    table = ''.join(f'<tr><th>{text(l)}</th><td>{a}</td><td>{b}</td></tr>' for l,a,b,_ in data)
    payload = escape(json.dumps(data, ensure_ascii=False))
    return f"""<section class="lab" data-frames="{payload}">
    <small>01 / {tr('ПРОВЕРКА ИНТУИЦИИ','PREDICT & TEST')}</small><h2>{title}</h2>
    <p>{text(m['analogy'])}</p>
    <div id="stage" hidden>
    <strong id="stamp"></strong>
    <svg viewBox="0 0 320 158" aria-hidden="true" style="width:100%">
    <path d="M49 10V146H308 M49 78H308" stroke="#58718b" fill="none"/>
    <polyline id="one" stroke="#64e2d0"/><polyline id="two" stroke="#ffca74" stroke-dasharray="6 4"/>
    <circle r="5" fill="#64e2d0"/><rect width="8" height="8" fill="#ffca74"/></svg>
    <div class="pair"><span>● {first}<b id="a"></b></span><span>■ {second}<b id="b"></b></span></div>
    <label>{text(m['axis'])}<input id="slide" type="range" min="0" max="{len(data)-1}" value="0"></label>
    <button id="go">{tr('Пуск','Play')}</button> <button id="again">{tr('Сначала','Reset')}</button>
    <p id="note" aria-live="polite"></p></div>
    <details><summary>{tr('Все значения','All values')} · {unit}</summary><table><tr><th>{text(m['axis'])}</th><th>{first}</th><th>{second}</th></tr>{table}</table></details>
    <details><summary>{tr('Почему так?','Why?')}</summary><p>{text(m['rule'])}</p></details></section>
    <style>.lab{{background:#102944;color:white;padding:clamp(14px,4vw,36px)}}.lab small,#stamp{{color:#99eddf;letter-spacing:.07em}}.lab polyline{{fill:none;stroke-width:3}}.pair{{display:grid;grid-template-columns:1fr 1fr;gap:8px;color:#64e2d0}}.pair span+span{{color:#ffca74}}.pair b{{display:block;font-size:1.28em}}.lab input{{display:block;width:100%;margin:12px 0 22px;accent-color:#66e8cb}}.lab button{{padding:11px 14px;border:0;border-radius:22px;font:inherit;cursor:pointer}}#go{{background:#64e2d0}}.lab details{{color:#122c42;padding:12px}}table{{width:100%;table-layout:fixed;font-size:.88em}}td{{text-align:center}}</style>
    <script>(()=>{{
    const el=id=>document.getElementById(id), root=document.querySelector('.lab');
    const rows=JSON.parse(root.dataset.frames), slider=el('slide'), btn=el('go'), start=btn.textContent;
    const peak=Math.max(1,...rows.flatMap(r=>r.slice(1,3))), x=i=>49+259*i/(rows.length-1), y=v=>146-136*v/peak;
    for(const fraction of [0,.5,1]){{
      const mark=document.createElementNS('http://www.w3.org/2000/svg','text');
      mark.setAttribute('x',44);mark.setAttribute('text-anchor','end');mark.setAttribute('fill','#cbe2f1');mark.setAttribute('font-size','11');mark.setAttribute('y',150-136*fraction);
      mark.textContent=(fraction*peak).toLocaleString(langCode(),{{notation:'compact',maximumSignificantDigits:2}});root.querySelector('svg').append(mark);
    }}
    function langCode(){{return document.documentElement.lang}}
    let timer;
    function draw(i){{
      slider.value=i;const r=rows[i];el('stamp').textContent=r[0];el('note').textContent=r[3];
      for(const k of [1,2]){{
        el(k===1?'a':'b').textContent=r[k].toLocaleString(document.documentElement.lang,{{maximumFractionDigits:10}})+' '+root.querySelector('summary').textContent.split(' · ').slice(1).join(' · ');
        el(k===1?'one':'two').setAttribute('points',rows.slice(0,i+1).map((v,j)=>x(j)+','+y(v[k])).join(' '));
      }}
      const c=root.querySelector('circle'),s=root.querySelector('rect');
      c.setAttribute('cx',x(i));c.setAttribute('cy',y(r[1]));s.setAttribute('x',x(i)-4);s.setAttribute('y',y(r[2])-4);
    }}
    function stop(){{clearInterval(timer);timer=null;btn.textContent=start}}
    slider.oninput=()=>{{stop();draw(+slider.value)}};el('again').onclick=()=>{{stop();draw(0)}};
    btn.onclick=()=>{{if(timer)return stop();if(+slider.value===rows.length-1)draw(0);
      btn.textContent='{tr('Пауза','Pause')}';timer=setInterval(()=>{{draw(+slider.value+1);if(+slider.value===rows.length-1)stop()}},1200)}};
    draw(0);el('stage').hidden=false;
    }})();</script>"""


CREDIT = '<footer><span>✳\u3000Сделано по методике Schatz</span><a rel="noreferrer" href="https://github.com/Hanukashats/Schatz/tree/native-ml/skills/native-operator-interaction">Хочу такие ответы от своего ИИ ↗</a></footer>'


def studio(d):
    model = d.get('model', 'flow')
    if type(d.get('brand', True)) is not bool or d.get('lang', 'ru') != 'ru':
        raise ValueError('Studio expects Russian input and boolean brand')
    fields = {'footer': CREDIT if d.get('brand', True) else ''}
    if model == 'orchard':
        only(d, {'model', 'brand', 'lang', 'increment'})
        k = d.get('increment', 10)
        if type(k) is not int or not 3 <= k <= 20:
            raise ValueError('Expected an increment of 3–20')
        t = next(i for i in range(9) if 2**i > 1+k*i)
        fields.update(k=str(k), answer=f'В сезоне {t} справа {2**t}, слева {1+k*t}.')
    elif model == 'flow':
        only(d, set('model brand lang stages result source limit unit'.split()))
        stages = d['stages']
        if not isinstance(stages, list) or not 2 <= len(stages) <= 6:
            raise ValueError('Expected 2–6 stages')
        labels, capacities = [], []
        for name, n in stages:
            label = text(name).strip()
            if label in labels or type(n) is not int or not 0 <= n <= 10000:
                raise ValueError('Expected distinct names and integer capacity 0–10000')
            labels.append(label)
            capacities.append(n)
        low, high = min(capacities), max(20, 2 * max(capacities))
        controls = ''.join(
            f'<li><label><span>{i}. {label}</span><output>{n}</output>'
            f'<input type="range" min="0" max="{high}" value="{n}"></label><strong></strong></li>'
            for i, (label, n) in enumerate(zip(labels, capacities), 1))
        fields.update(stages=controls, min=str(low), title=text(d.get('result', 'Что тормозит работу?')),
                      source=text(d.get('source', 'Учебная модель. Все этапы обязательны.')),
                      unit=text(d.get('unit', 'заказов в час')),
                      limit=text(d.get('limit', 'Считаем установившийся поток без простоев и брака. Спрос не ограничен.')),
                      summary='Ограничение: ' + ', '.join(l for l, n in zip(labels, capacities) if n == low))
    else:
        raise ValueError('Unknown model')
    template = (Path(__file__).resolve().parents[1] / 'assets' / (model+'.html')).read_text(encoding='utf-8')
    return re.sub(r'@@([a-z]+)@@', lambda m: fields[m[1]], template)



PALETTES = {
    'atlas': ('#fff5dc','#783827','#156758','Georgia'),
    'lab': ('#edf3fc','#243b61','#584db1','system-ui'),
    'business': ('#eaf4ef','#153b39','#046553','system-ui'),
    'blueprint': ('#e2eef9','#16385b','#075692','monospace'),
    'travel': ('#edf7fb','#14344b','#006b76','Georgia'),
    'editorial': ('#f7eeea','#342b33','#96374e','Georgia'),
    'play': ('#fff7dd','#37265e','#7250bc','system-ui'),
    'system': ('#e6f4f2','#093e4b','#125c76','monospace'),
}


def decorate(d, page):
    auto = ('lab' if 'lab' in d else 'play' if 'people' in d else
            'business' if 'rows' in d else 'editorial')
    key = d.get('theme', auto)
    bg, ink, accent, face = PALETTES[key]
    css = f"""<style>
    body{{background:linear-gradient(145deg,{bg},white);color:{ink}}}
    h1,h2{{font-family:{face};letter-spacing:-.025em}}h1{{border-top:5px solid {accent};padding-top:18px}}
    .bar{{background:{accent}}}section,details{{box-shadow:0 12px 30px #2333420d}}
    a{{color:inherit}}footer{{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px}}
    :focus-visible{{outline:3px solid #d48127;outline-offset:3px}}
    @media print{{button,input{{display:none}}body{{background:white}}}}
    </style>"""
    return page.replace('<main>', css+'<main>', 1).replace('</main>', (CREDIT if d.get('brand', True) else '')+'</main>', 1)



SPECIAL = {'finance': 'finance', 'volume': 'dimensions', 'network': 'nodes', 'geo': 'points'}


RADIUS_KM = 6371.0088
ATLAS_SHA = "4963ff270f5866200c6506e51fb736c115e6b5f3f666858ce10fa611c51a8aea"


def arc(a, b):
    """Haversine on the mean sphere, independent of the drawing projection."""
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    dl = math.radians(b[2] - a[2])
    h = (math.sin((lat2-lat1)/2)**2 + math.cos(lat1) *
         math.cos(lat2) * math.sin(dl/2)**2)
    return 2 * RADIUS_KM * math.asin(math.sqrt(min(1, max(h, 0))))


def itinerary(points) -> dict:
    legs = [0.0] + [arc(a, b) for a, b in zip(points, points[1:])]
    total = math.fsum(legs)
    options = []
    for i in range(1, len(points)-1):
        via = legs[i] + legs[i+1]
        direct = arc(points[i-1], points[i+1])
        gain = max(0., via-direct)
        if gain < 1e-8:
            gain = 0.
        options.append(dict(index=i, via=via, direct=direct, gain=gain,
                            total=max(0., total-gain)))
    return dict(total=total, legs=legs, options=options)


def map_frame(points) -> dict:
    # Cut the sphere in the largest gap, not necessarily at Greenwich or 180°.
    lons = sorted(x[2] % 360 for x in points)
    gaps = list(zip(lons, lons[1:] + [lons[0]+360]))
    left, right = max(gaps, key=lambda gap: gap[1]-gap[0])
    lon = (right + left + 360) / 2 % 360
    if lon >= 180:
        lon -= 360
    north = max(x[1] for x in points)
    south = min(x[1] for x in points)
    lat = (north + south)/2
    k = max(.08, math.cos(math.radians(lat)))
    # A regional, not a street map. Keep axes isotropic at the central latitude.
    span = max((360-(right-left))*k, north-south, .55)
    unit = 1000 / span
    coords = [[((p[2]-lon+180) % 360-180)*unit*k, (lat-p[1])*unit] for p in points]
    return dict(x=lon, y=lat, sx=unit*k, sy=unit, xy=coords,
                half=math.radians(span/2)*RADIUS_KM*1000, edge=180*unit*k)


def clip_ring(ring, bounds):
    """Sutherland–Hodgman: never join unrelated river segments as polygons."""
    for axis, sign, bound in bounds:
        if not ring:
            break
        result = []
        prev = ring[-1]
        inside = sign*(prev[axis]-bound) <= 0
        for pt in ring:
            ok = sign*(pt[axis]-bound) <= 0
            if ok != inside:
                t = (bound-prev[axis])/(pt[axis]-prev[axis])
                result.append(tuple(a+t*(b-a) for a, b in zip(prev, pt)))
            if ok:
                result.append(pt)
            inside, prev = ok, pt
        ring = result
    return ring


def clip_line(line, bounds):
    chain = []
    for a, b in zip(line, line[1:]):
        for axis, sign, bound in bounds:
            first = sign*(a[axis]-bound) > 0
            last = sign*(b[axis]-bound) > 0
            if first and last:
                break
            if first or last:
                t = (bound-a[axis])/(b[axis]-a[axis])
                hit = tuple(x+t*(y-x) for x, y in zip(a, b))
                if first:
                    a = hit
                else:
                    b = hit
        else:
            if not chain or chain[-1] != a:
                if chain:
                    yield chain
                chain = [a]
            chain.append(b)
    if chain:
        yield chain


def map_paths(frame):
    """Embed just the regional contours as numeric SVG path commands."""
    path = Path(__file__).resolve().parents[1] / 'assets' / 'atlas.json'
    try:
        # A Windows checkout may convert the terminal LF to CRLF.
        raw = path.read_bytes().replace(b'\r\n', b'\n')
    except OSError as err:
        raise ValueError('Нужен файл assets/atlas.json из комплекта навыка') from err
    if hashlib.sha256(raw).hexdigest() != ATLAS_SHA:
        raise ValueError('Повреждён слой карты assets/atlas.json')
    x, y, sx, sy = (frame[k] for k in ('x', 'y', 'sx', 'sy'))
    dx, dy = min(180, 1650/sx), 1450/sy
    west, east = x-dx, x+dx
    south, north = y-dy, y+dy
    bounds = [(0,-1,west), (0,1,east), (1,-1,south), (1,1,north)]
    layers = {}
    for name, lines in json.loads(raw).items():
        commands = []
        closed = name != 'rivers'
        for x0, y0, x1, y1, coords in lines:
            if y1 < south*10000 or y0 > north*10000:
                continue
            for shift in (-360, 0, 360):
                if x1 < (west-shift)*10000 or x0 > (east-shift)*10000:
                    continue
                line = [(a/10000+shift, b/10000) for a, b in coords]
                sections = [clip_ring(line, bounds)] if closed else clip_line(line, bounds)
                for section in sections:
                    pts = []
                    for a, b in section:
                        point = (round((a-x)*sx), round((y-b)*sy))
                        if not pts or point != pts[-1]:
                            pts.append(point)
                    if len(pts) >= (3 if closed else 2):
                        commands.append('M' + ' '.join(f'{a},{b}' for a, b in pts) + ('Z' if closed else ''))
        layers[name] = ''.join(commands)
    return layers


CURRENCIES = {'RUB': '₽', 'USD': '$', 'EUR': '€'}
PERIODS = {'месяц': 'месяц', 'неделя': 'неделю', 'год': 'год'}


def fallback(data, model, route=None):
    """Встроенный ответ на том же входе для читателя без JavaScript."""
    arr = data[SPECIAL[model]]
    if model == 'volume':
        answer = ' × '.join(map(str, arr)) + f' см → {math.prod(arr)/1000:g} л'
    elif model == 'network':
        answer = '; '.join(arr[a] + ' → ' + arr[b] for a, b in data['edges'])
    elif model == 'finance':
        price, cost, rent, sales = arr
        period = PERIODS[data.get('period', 'месяц')]
        symbol = CURRENCIES[data.get('currency', 'RUB')]
        answer = (f'За {period}: ({price} − {cost}) × {sales} − {rent} = '
                  f'{(price-cost)*sales-rent} {symbol}.')
        if price > cost:
            answer += f' Без убытка от {math.ceil(rent / (price-cost))} шт.'
    else:
        route = route or itinerary(arr)
        def km(v):
            return f'{v:.1f}'.replace('.', ',') + ' км'
        answer = ' → '.join(pt[0] for pt in arr) + ' · ' + km(route['total']) + ' по сфере.'
        for opt in route['options']:
            name = arr[opt['index']][0]
            answer += f" Без точки «{name}»: {km(opt['total'])} (разница {km(opt['gain'])})."
    return ('<noscript><style>main{display:none}article{margin:auto;max-width:70ch;'
            'padding:20px;overflow-wrap:anywhere}</style><article><h1>' + text(data['result']) +
            '</h1><p>' + text(data['source']) + '</p><b>' + escape(answer) + '</b><p>' +
            text(data['limit']) + '</p>Для интерактивного опыта откройте файл в браузере.</article></noscript>')


def special(d, model):
    if d.get('lang', 'ru') != 'ru':
        raise ValueError('Russian components only')
    key = SPECIAL[model]
    extra = {'network': {'edges'}, 'finance': {'currency', 'period'}}
    only(d, {'model', 'lang', 'brand', 'result', 'source', 'limit', key} | extra.get(model, set()))
    data = {n: d[n] for n in ('result', 'source', 'limit')}
    for value in data.values():
        text(value)
    if model == 'finance':
        for name, options in [('currency', CURRENCIES), ('period', PERIODS)]:
            if name in d:
                if not isinstance(d[name], str) or d[name] not in options:
                    raise ValueError('Invalid ' + name)
                data[name] = d[name]
    arr = d[key]
    if not isinstance(arr, list):
        raise ValueError('List required')
    if model in ('finance', 'volume'):
        size, lo, hi = (4, 0, 1000000) if model == 'finance' else (3, 1, 100)
        if len(arr) != size or any(type(x) is not int or not lo <= x <= hi for x in arr):
            raise ValueError('Wrong number or range of parameters')
    elif model == 'geo':
        if not 2 <= len(arr) <= 12:
            raise ValueError('Expected 2–12 points')
        for row in arr:
            if not isinstance(row, list) or len(row) != 4:
                raise ValueError('Точка: название, широта, долгота, пояснение')
            name, lat, lon, note = row
            text(name); text(note)
            if any(type(x) not in (int,float) or not abs(x) <= bound for x,bound in ((lat,90),(lon,180))):
                raise ValueError('Invalid coordinates')
    else:
        if not 2 <= len(arr) <= 8 or len({text(v).strip() for v in arr}) != len(arr):
            raise ValueError('Expected 2–8 distinct nodes')
        edges = d.get('edges')
        if not isinstance(edges, list) or not 1 <= len(edges) <= 56:
            raise ValueError('Missing or excessive connections')
        for a,b in edges:
            if a == b or any(type(x) is not int or not 0 <= x < len(arr) for x in (a,b)):
                raise ValueError('Invalid connection')
        if len(set(map(tuple, edges))) != len(edges):
            raise ValueError('Duplicate connection')
        data['edges'] = edges
    data[key] = arr
    template = (Path(__file__).resolve().parents[1]/'assets'/(model+'.html')).read_text(encoding='utf-8')
    fields = {'footer': CREDIT if d.get('brand', True) else '',
              'payload': escape(json.dumps(data, ensure_ascii=False))}
    route = None
    if model == 'finance':
        fields.update(symbol=CURRENCIES[d.get('currency', 'RUB')],
                      period=PERIODS[d.get('period', 'месяц')])
    if model == 'geo':
        route = itinerary(arr)
        frame = map_frame(arr)
        fields.update(map_paths(frame))
        fields['chart'] = escape(json.dumps({**route, **frame}, separators=(',', ':')))
        fields['title'] = text(d['result'])
    page = re.sub(r'@@([a-z]+)@@', lambda m: fields[m[1]], template)
    return page.replace('<main', fallback(data, model, route) + '<main', 1)


def story(d):
    fields = 'title control source icons labels total capacity chapters model'.split()
    if set(d)-{'brand'} != set(fields) or d['model'] != 'story' or type(d.get('brand', True)) is not bool:
        raise ValueError('Неверные поля истории')
    n, c = d['total'], d['capacity']
    if type(n) is not int or type(c) is not int or not (1 <= n <= 24 and 0 <= c <= 26):
        raise ValueError('Размер партии 1–24, вместимость 0–26')
    def group(a, size=3):
        if not isinstance(a, list) or len(a) != size:
            raise ValueError('Неверное число элементов')
        return a
    icons = group(d['icons'])
    if any(not isinstance(i, str) or i not in 'car boat house file server person coin tree'.split() for i in icons):
        raise ValueError('Неизвестный объект')
    parts = []
    for i, pair in enumerate(group(d['chapters'])):
        h, body = map(text, group(pair, 2))
        parts.append(f'<section><small>0{i+1} / 03</small><h2>{h}</h2><p>{body}</p></section>')
    values = {k:text(d[k]) for k in ['title','control','source']}
    values.update(n=str(n), c=str(c), left=str(max(0,n-c)), parts=''.join(parts),
                  credit=CREDIT if d.get('brand', True) else '',
                  labels=''.join('<span>'+text(x)+'</span>' for x in group(d['labels'])),
                  art=''.join(f'<use href="#{icon}" x="{x}" y="66"/>' for icon,x in zip(icons,[40,200,360])),
                  theme='sea' if icons[1]=='boat' else 'night')
    template = (Path(__file__).resolve().parents[1]/'assets/story.html').read_text(encoding='utf-8')
    return re.sub(r'@@(\w+)@@', lambda m: values[m[1]], template)


def backlog(arrivals, capacity):
    left, result = 0, []
    for incoming in arrivals:
        left = max(0, left + incoming - capacity)
        result.append(left)
    return result


def cycles(d):
    keys = set('model title arrivals base trial unit step source'.split())
    if set(d)-{'brand'} != keys or type(d.get('brand', True)) is not bool:
        raise ValueError('Неверные поля циклов')
    a, b, c = d['arrivals'], d['base'], d['trial']
    if not isinstance(a, list) or not 2 <= len(a) <= 24 or any(
            type(x) is not int or not 0 <= x <= 1000 for x in [*a,b,c]):
        raise ValueError('2–24 шага; целые значения 0–1000')
    values = {k:text(d[k]) for k in ('title','step','source','unit')}
    values.update(data=json.dumps([a,b,c]), base=str(b), trial=str(c),
                  credit=CREDIT if d.get('brand', True) else '',
                  rows=''.join(f'<tr><th>{i}</th><td>{v}</td><td>{x}</td><td>{y}</td></tr>'
                               for i,(v,x,y) in enumerate(zip(a,backlog(a,b),backlog(a,c)),1)))
    template = (Path(__file__).resolve().parents[1]/'assets/cycles.html').read_text(encoding='utf-8')
    return re.sub(r'@@(\w+)@@', lambda m: values[m[1]], template)


RELAY_ICONS = {'laptop', 'gateway', 'server', 'database', 'parcel', 'depot', 'van', 'store'}


def relay_plan(d) -> dict:
    """Compile a finite set of approved paths, never the closure of their edges."""
    required = {'model', 'title', 'item', 'source', 'limit', 'stations', 'paths'}
    if (set(d) - {'brand', 'times', 'unit'} != required or d['model'] != 'relay'
            or type(d.get('brand', True)) is not bool):
        raise ValueError('Проверьте поля модели relay')
    for key in ('title', 'item', 'source', 'limit'):
        text(d[key])
    if len(d['item']) > 32:
        raise ValueError('Короткое название передаваемого объекта: до 32 знаков')
    stations, paths = d['stations'], d['paths']
    if not isinstance(stations, list) or not 4 <= len(stations) <= 9:
        raise ValueError('Нужно от 4 до 9 узлов')
    names = set()
    for row in stations:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError('Узел: [название, значок, пояснение]')
        label, icon, note = row
        text(label)
        text(note)
        key = label.strip().casefold()
        if len(label) > 24 or key in names:
            raise ValueError('Узлы: разные названия длиной до 24 знаков')
        if not isinstance(icon, str) or icon not in RELAY_ICONS:
            raise ValueError('Неизвестный значок')
        names.add(key)
    if not isinstance(paths, list) or not 2 <= len(paths) <= 4:
        raise ValueError('Задайте 2–4 разрешённых пути в порядке приоритета')
    n = len(stations)
    layers, seen = [], set()
    for i, row in enumerate(paths):
        if not isinstance(row, list) or not 3 <= len(row) <= 5:
            raise ValueError('В каждом пути 3–5 узлов')
        if any(type(x) is not int or not 0 <= x < n for x in row):
            raise ValueError('Номер узла вне схемы')
        if not i:
            layers = [[] for _ in row]
        if len(row) != len(layers) or row[0] != paths[0][0] or row[-1] != paths[0][-1]:
            raise ValueError('Нужны общие начало и конец, одинаковое число этапов')
        if len(set(row)) != len(row) or tuple(row) in seen:
            raise ValueError('Петли и повторы путей не допускаются')
        seen.add(tuple(row))
        for level, station in enumerate(row):
            if station not in layers[level]:
                layers[level].append(station)
    if (max(map(len, layers)) > 3 or sum(map(len, layers)) != n or
            set().union(*layers) != set(range(n))):
        raise ValueError('Каждый узел на одном этапе, до трёх узлов на этапе; нет лишних узлов')
    plan: dict = dict(stations=stations, paths=paths, layers=layers, item=d['item'])
    if 'unit' in d or 'times' in d:
        times = d.get('times')
        if (d.get('unit') not in ('мс', 'с', 'мин', 'ч') or not isinstance(times, list)
                or len(times) != len(paths) or
                any(type(t) is not int or not 0 <= t <= 1000000 for t in times)):
            raise ValueError('Дайте время для каждого пути целиком (0–1000000) и общую единицу')
        plan.update(times=times, unit=d['unit'])
    shared = [i for i in paths[0] if all(i in row for row in paths)]
    masks = [sum(1 << x for x in row) for row in paths]
    choices = [next((j for j, mask in enumerate(masks) if not mask & off), -1)
               for off in range(1 << n)]
    # The first exclusive stop really selects the second path. The smallest
    # cut excludes common endpoints and shared stages to demonstrate two risks.
    switch = next(i for i in paths[0] if i not in paths[1])
    common = sum(1 << i for i in shared)
    cuts = (m for m, j in enumerate(choices) if j == -1 and not m & common)
    cut = min(cuts, key=lambda m: (bin(m).count('1'), m))
    plan.update(choices=choices, shared=shared, switch=switch, cut=cut)
    return plan


def relay(d):
    plan = relay_plan(d)
    stations = plan['stations']
    def names(indices):
        return ' → '.join(text(stations[i][0]) for i in indices)
    paths = []
    for j, row in enumerate(plan['paths']):
        duration = f" · {plan['times'][j]} {plan['unit']}" if 'times' in plan else ''
        paths.append(f'<li>{names(row)}{duration}</li>')
    cut = [i for i in range(len(stations)) if plan['cut'] & (1 << i)]
    fallback = ('<p>Используется первый доступный путь по порядку:</p><ol>' +
                ''.join(paths) + '</ol><p>Если отключить «' + text(stations[plan['switch']][0]) +
                '», будет выбран второй путь.</p><p>Все пути недоступны, если одновременно '
                'отключить: ' + ', '.join(text(stations[i][0]) for i in cut) +
                '.</p><p>Достаточно отключить любой общий узел: ' +
                ', '.join(text(stations[i][0]) for i in plan['shared']) + '.</p>')
    fields = {k: text(d[k]) for k in ('title', 'source', 'limit')}
    fields.update(payload=escape(json.dumps(plan, ensure_ascii=False, separators=(',', ':'))),
                  fallback=fallback, footer=CREDIT if d.get('brand', True) else '')
    template = (Path(__file__).resolve().parents[1]/'assets/relay.html').read_text(encoding='utf-8')
    return re.sub(r'@@([a-z]+)@@', lambda m: fields[m[1]], template)


LINK_OPS = {'add': lambda a,b:a+b, 'sub':lambda a,b:a-b, 'mul':lambda a,b:a*b,
            'min': min, 'max': max, 'pct':lambda a,b:100*a/b, 'div':lambda a,b:a/b,
            'floor': lambda a,b: math.floor(a/b)}
LINK_ICONS = {'server','coin','building','target','person','flow','alert','box','truck','document','tree','chart'}


READER_LEVELS = ('tale', 'explore', 'daily', 'work', 'lab')


def linked_plan(d):
    """Strictly ordered dependencies. No expressions, filenames or executable input."""
    def need(cond):
        if not cond:
            raise ValueError('Некорректный диапазон, поле или зависимость linked')

    def num(x):
        return type(x) in (float,int) and abs(x) <= 10**12

    def rows(key, low, high, width):
        a = d[key]
        need(isinstance(a, list) and low <= len(a) <= high)
        need(all(isinstance(r, list) and len(r) == width for r in a))
        return a

    labels = 'title source limit owner period question analogy check'.split()
    only(d, set(labels) | set('model brand controls nodes views goal guard history scenarios sites bridges'.split()))
    need(d['model'] == 'linked' and type(d.get('brand',True)) is bool)
    for key in labels:
        text(d[key])
    if 'bridges' in d:
        bridges = d['bridges']
        need(isinstance(bridges, dict) and 1 <= len(bridges) <= len(READER_LEVELS))
        for level, parts in bridges.items():
            need(level in READER_LEVELS and isinstance(parts, list) and len(parts) == 3)
            for part in parts:
                text(part)
                need(len(part) <= 360)
    controls, units, bounds = {}, {}, {}

    def field(k, label, unit):
        need(isinstance(k, str) and re.fullmatch('[a-z][a-z0-9_]{0,23}', k))
        need(k not in units and k not in ('constructor','prototype'))
        text(label); text(unit)
        need(len(label) <= 72 and len(unit) <= 24)
        units[k] = unit

    for k,label,unit,lo,hi,start in rows('controls',1,12,6):
        field(k,label,unit)
        need(all(type(v) is int and abs(v) <= 10**8 for v in (lo,hi,start)))
        need(lo <= start <= hi and lo < hi)
        bounds[k] = (lo,hi)
        controls[k] = start
    for k,label,unit,op,a,b,icon in rows('nodes',1,36,7):
        need(icon in LINK_ICONS and op in LINK_OPS)
        need(all(num(t) or isinstance(t,str) and t in units for t in (a,b)))
        if op in ('min','max','add','sub'):
            need(all(units[t] == unit for t in (a,b) if isinstance(t,str)))
        if op == 'pct':
            need(unit == '%' and (num(a) or num(b) or units[a] == units[b]))
        field(k,label,unit)
    v = d['views']
    need(isinstance(v,list) and 1 <= len(v) <= 12 and len(set(v)) == len(v))
    need(all(k in units for k in v))
    for key in ('goal','guard'):
        r = d[key]
        need(isinstance(r,list) and len(r) == 3 and r[0] in units and r[1] in ('>=','<=') and num(r[2]))
    need(d['goal'][0] != d['guard'][0])
    for a,b in rows('history',0,48,2):
        need(num(a) and num(b))
    stages = [controls]
    for name, changes in rows('scenarios',0,8,2):
        text(name); only(changes,set(controls)); need(bool(changes))
        for k,v in changes.items():
            need(type(v) is int and bounds[k][0] <= v <= bounds[k][1])
        stages.append({**controls, **changes})
    for s in stages:
        for k,_,_,op,a,b,_ in d['nodes']:
            x,y = s.get(a,a),s.get(b,b)
            need(op not in ('pct','div','floor') or y != 0)
            s[k] = LINK_OPS[op](x,y)
            need(num(s[k]))
    if 'sites' in d:
        sites = rows('sites',2,12,4)
        for name,lat,lon,k in sites:
            text(name); need(num(lat) and num(lon) and abs(lat)<=90 and abs(lon)<=180 and k in units)
            need(all(s[k] >= 0 for s in stages))
        need(len({units[s[3]] for s in sites}) == 1)
    return stages


def linked(d):
    try:
        states = linked_plan(d)
    except (TypeError, KeyError, ArithmeticError) as err:
        raise ValueError('Проверьте поля и диапазоны linked') from err
    names = {k:(text(n),text(u)) for k,n,u,*_ in d['controls']+d['nodes']}
    fallback = ''
    for name, s in zip(['База']+[n for n,_ in d['scenarios']],states):
        fallback += '<p><strong>'+text(name)+'</strong>: '+'; '.join(
            f'{names[k][0]}: {s[k]} {names[k][1]}' for k in dict.fromkeys(d['views']+[d['goal'][0],d['guard'][0]]))+'</p>'
    geometry, pos = '', []
    if 'sites' in d:
        frame = map_frame(d['sites']); pos = frame['xy']; layers = map_paths(frame)
        geometry = ('<section id="region"><h2>Где меняется нагрузка</h2>'
                    '<svg id="atlas" viewBox="-640 -640 1280 1280" role="img" aria-label="Карта, расшифровка ниже">'
                    f'<path fill="var(--land)" fill-rule="evenodd" d="{layers["land"]}"/>'
                    f'<path fill="var(--water)" d="{layers["lakes"]}"/>'
                    f'<path fill="none" stroke="var(--water)" stroke-width="3" d="{layers["rivers"]}"/>'
                    '<g id="dots"></g></svg><p id="legend"></p><div id="places"></div>'
                    '<small>Natural Earth · географический фон, не маршрут. При совпадении точек смотрите список.</small></section>')
    fields = {k:text(d[k]) for k in ('title','source','limit','question','owner','period','analogy','check')}
    raw = json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(',',':'))
    fields.update(footer=CREDIT if d.get('brand',True) else '', fallback=fallback,
                  signature=hashlib.sha256(raw.encode()).hexdigest()[:20], payload=escape(raw),
                  geometry=geometry, positions=escape(json.dumps(pos)))
    template = (Path(__file__).resolve().parents[1]/'assets/linked.html').read_text(encoding='utf-8')
    return re.sub(r'@@([a-z]+)@@',lambda m:fields[m[1]],template)


def region_input(d: dict) -> dict:
    """Only the short form selects the lesson. Never complete partial observations."""
    if type(d.get('brand', True)) is not bool:
        raise ValueError('region: brand должен быть логическим значением')
    if set(d) <= {'model', 'brand'}:
        d = dict(d, question='Куда отправить бригаду?',
                 source='Португалия · Числа учебные. Население зон, заявки и время поездки условны.',
                 periods=['Январь', 'Февраль', 'Март'], cities=[
            dict(name='Порту', lat=41.15, lon=-8.61, population=60000, minutes=25, counts=[90, 132, 108]),
            dict(name='Браганса', lat=41.81, lon=-6.76, population=10000, minutes=75, counts=[40, 35, 28]),
            dict(name='Коимбра', lat=40.21, lon=-8.43, population=30000, minutes=35, counts=[60, 66, 72]),
            dict(name='Лиссабон', lat=38.72, lon=-9.14, population=100000, minutes=15, counts=[120, 125, 140]),
            dict(name='Эвора', lat=38.57, lon=-7.91, population=20000, minutes=55, counts=[50, 62, 86]),
            dict(name='Фару', lat=37.02, lon=-7.93, population=25000, minutes=45, counts=[65, 75, 80])])
    required = {'model', 'question', 'source', 'periods', 'cities'}
    if not required <= set(d) <= required | {'brand', 'threshold'}:
        raise ValueError('region: нужны question, source, periods, cities; допустимы только brand и threshold дополнительно')

    def label(s, field, size):
        if (not isinstance(s, str) or not s.strip() or len(s) > size or
                re.search(r'[\x00-\x1f\x7f-\x9f\ud800-\udfff]', s)):
            raise ValueError(f'region: {field} — непустой текст до {size} знаков без управляющих символов')
        return ' '.join(s.casefold().split())

    def integer(v, field, low, high):
        if type(v) is not int or not low <= v <= high:
            raise ValueError(f'region: {field} — целое число от {low} до {high}')

    label(d['question'], 'question', 240)
    label(d['source'], 'source', 1600)
    threshold = d.get('threshold', 30)
    integer(threshold, 'threshold', 0, 1440)
    periods, cities = d['periods'], d['cities']
    if not isinstance(periods, list) or not 2 <= len(periods) <= 24:
        raise ValueError('region: periods — от 2 до 24 периодов')
    if len({label(p, 'periods', 80) for p in periods}) != len(periods):
        raise ValueError('region: названия периодов должны различаться')
    if not isinstance(cities, list) or not 2 <= len(cities) <= 12:
        raise ValueError('region: cities — от 2 до 12 городов')
    names = set()
    for i, city in enumerate(cities):
        key = f'cities[{i}]'
        if not isinstance(city, dict) or set(city) != {'name', 'lat', 'lon', 'population', 'minutes', 'counts'}:
            raise ValueError(f'region: {key} — нужны только name, lat, lon, population, minutes, counts')
        name = label(city['name'], key + '.name', 160)
        if name in names:
            raise ValueError(f'region: повтор названия в {key}.name')
        names.add(name)
        for field, bound in (('lat', 90), ('lon', 180)):
            v = city[field]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not -bound <= v <= bound:
                raise ValueError(f'region: {key}.{field} — число от {-bound} до {bound}')
        integer(city['population'], key + '.population', 1, 10**9)
        integer(city['minutes'], key + '.minutes', 0, 1440)
        if not isinstance(city['counts'], list) or len(city['counts']) != len(periods):
            raise ValueError(f'region: в {key}.counts нужно одно число на каждый период')
        for j, count in enumerate(city['counts']):
            integer(count, f'{key}.counts[{j}]', 0, 10**6)
    return dict(d, threshold=threshold)


def region_markers(points):
    """Keep the geography intact; displace only the numbered badges."""
    # Each earlier badge rules out at most four of 49 slots (12 cities max).
    grid = [(x, y) for x in range(-510, 511, 170) for y in range(-510, 511, 170)]
    placed = []
    for point in points:
        candidates = [point] + sorted(grid, key=lambda spot: math.dist(spot, point))
        placed.append(next(p for p in candidates if all(math.dist(p, q) >= 170 for q in placed)))
    return placed


def region_static(d):
    """Explain both first-period decisions and keep every observation readable offline."""
    from fractions import Fraction

    cities, periods, threshold = d['cities'], d['periods'], d['threshold']

    def rate(n, population):
        # Half-up at six decimals, including the smallest positive rate (0.000001).
        millionths = (2 * n * 10**9 + population) // (2 * population)
        units, decimals = divmod(millionths, 10**6)
        return f'{units},{decimals:06d}'.rstrip('0').rstrip(',')

    def leaders(relative):
        values = [Fraction(c['counts'][0], c['population'] if relative else 1) for c in cities]
        peak = max(values)
        if not peak:
            return 'нет заявок'
        names = [text(c['name']) for c, v in zip(cities, values) if v == peak]
        value = rate(peak.numerator, peak.denominator) if relative else str(peak)
        return ('поровну: ' if len(names) > 1 else '') + ', '.join(names) + ' · ' + value

    far = [c for c in cities if c['minutes'] > threshold]
    summary = (f'<p><b>{text(periods[0])} · все города.</b> Максимум по числу заявок: {leaders(False)}. '
               f'На 1 000 жителей: {leaders(True)}.</p>'
               f'<p>До {threshold} мин включительно: {len(cities)-len(far)} из {len(cities)}. '
               f'Заявок за порогом: {sum(c["counts"][0] for c in far)}.</p>')
    rows = []
    for i, c in enumerate(cities, 1):
        pop = c['population']
        entries = ''.join(f'<li>{text(p)}: {n} / {rate(n, pop)}</li>'
                          for p, n in zip(periods, c['counts']))
        rows.append(f'<section><h3>{i} · {text(c["name"])}</h3>'
                    f'Население: {pop} чел. · {c["minutes"]} мин · {c["lat"]}°, {c["lon"]}°'
                    f'<ul>{entries}</ul></section>')
    return summary, ''.join(rows)


def region(d):
    data = region_input(d)
    lesson = set(d) <= {'model', 'brand'}
    frame = map_frame([(c['name'], c['lat'], c['lon']) for c in data['cities']])
    summary, observations = region_static(data)
    fields = dict(map_paths(frame), positions=escape(json.dumps(frame['xy'])),
                  markers=escape(json.dumps(region_markers(frame['xy']))),
                  payload=escape(json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True)),
                  question=text(data['question']), source=text(data['source']), summary=summary,
                  low='10' if lesson else '0', step='5' if lesson else '1',
                  observations=observations, footer=CREDIT if data.get('brand', True) else '')
    template = (Path(__file__).resolve().parents[1] / 'assets/region.html').read_text(encoding='utf-8')
    return re.sub(r'@@([a-z]+)@@', lambda m: fields[m[1]], template)


def render(d):
    if isinstance(d, dict) and d.get('model') == 'beacon':
        only(d, {'model', 'level', 'brand'})
        level, brand = d.get('level', 'explore'), d.get('brand', True)
        if level not in READER_LEVELS or type(brand) is not bool:
            raise ValueError('Проверьте уровень и подпись урока')
        page = (Path(__file__).resolve().parents[1] / 'assets/beacon.html').read_text(encoding='utf-8')
        return page.replace('@@level@@', level).replace('@@footer@@', CREDIT if brand else '')
    if isinstance(d, dict) and d.get('model') == 'linked':
        return linked(d)
    if isinstance(d, dict) and d.get('model') == 'region':
        return region(d)
    if isinstance(d, dict) and d.get('model') in ('methods', 'attention', 'mix', 'strategy', 'shape'):
        only(d, {'model', 'brand'})
        brand = d.get('brand', True)
        if type(brand) is not bool:
            raise ValueError('brand must be boolean')
        path = Path(__file__).resolve().parents[1] / 'assets' / (d['model'] + '.html')
        page = path.read_text(encoding='utf-8')
        return page.replace('@@footer@@', CREDIT if brand else '')
    if isinstance(d, dict) and (d.get('model') == 'relay' or 'stations' in d or 'paths' in d):
        return relay(d)
    if isinstance(d, dict) and d.get('model') == 'cycles':
        return cycles(d)
    if isinstance(d, dict) and (d.get('model') == 'story' or 'chapters' in d):
        return story(d)
    if not isinstance(d, dict):
        raise ValueError('Ожидается один объект данных')
    live = bool(set(d).intersection({'stages','model',*SPECIAL.values()}))
    if live and set(d).intersection({'steps','lab','rows','people','anchors','theme','checks'}):
        raise ValueError('Не совмещайте интерактивную модель с другим шаблоном')
    if 'stages' in d and ('flow' != d.get('model', 'flow') or any(k in d for k in SPECIAL.values())):
        raise ValueError('Для этапов нужна отдельная модель')
    try:
        return dispatch(d)
    except (TypeError, KeyError, OverflowError) as err:
        raise ValueError('Неверные поля или формат входных данных') from err


def dispatch(d):
    if type(d.get('brand', True)) is not bool:
        raise ValueError('brand must be boolean')
    kinds = [name for name, field in SPECIAL.items() if field in d]
    if len(kinds) > 1:
        raise ValueError('Choose one model')
    if kinds:
        if d.get('model', kinds[0]) != kinds[0]:
            raise ValueError('Model mismatch')
        return special(d, kinds[0])
    if 'model' in d or 'stages' in d:
        return studio(d)
    raw = classic(d)
    return decorate(d, raw) if d.get('edition') == 'studio' or 'theme' in d else raw


def classic(d):
    only(d, set('lang result source limit brand edition theme steps rows caption unit '
                'anchors concept people legend checks lab'.split()))
    lang = text(d['lang'])
    body = [f'<h1>{text(d["result"])}</h1>', f'<p>{text(d["source"])}</p>']
    if 'lab' in d:
        body.append(lab(d['lab'], lang))
    if 'anchors' in d:
        if len(d['anchors']) != 3:
            raise ValueError('Three familiar anchors required')
        body.append('<section>' + ''.join('<p>✓ ' + text(s) + '</p>' for s in d['anchors'])
                    + '<aside>→ ' + text(d['concept']) + '</aside></section>')
    if not d.get('steps') and not d.get('rows') and not d.get('lab'):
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
    try:
        raw = sys.stdin.buffer.read(524289)
        if len(raw) > 524288:
            raise ValueError('Лимит входного файла: 512 КиБ')
        sys.stdout.buffer.write((render(json.loads(raw.decode('utf-8-sig'))) + '\n').encode('utf-8'))
    except (ValueError, RecursionError, UnicodeError) as err:
        sys.exit('Проверьте входные данные: ' + str(err)[:160])
