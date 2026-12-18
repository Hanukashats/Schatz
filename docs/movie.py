"""Offline linked storyboards -> captioned MP4."""
import argparse
from array import array
from functools import lru_cache
import json
from math import ceil
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import wave

SKILL = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
sys.path.insert(0, str(SKILL / 'scripts'))
from render import linked_plan

FPS, RATE = 20, 24000
STEP = RATE // FPS
FF = ['ffmpeg', '-v', 'error', '-nostdin', '-y']
SIZES = {'horizontal': (1280, 720), 'vertical': (720, 1280)}


def model(path):
    raw = path.read_text(encoding='utf-8-sig')
    if path.suffix == '.md':
        raw = raw.partition('```json')[2].partition('```')[0]
    return json.loads(raw)


def request_split(data, states):
    """Only a known partition can be animated as conserved quantities."""
    if data['goal'][0] != 'total' or data['guard'][0] != 'rate':
        return False
    example = model(SKILL / 'references/linked.md')
    # Match labels, units and the actual graph, not the title or scenario names.
    # Ranges, initial settings, thresholds and scenarios may all differ.
    return ([r[:3] for r in data['controls']] == [r[:3] for r in example['controls']]
            and data['nodes'] == example['nodes']
            and all(min(s.values()) >= 0 and s['load'] > 0 and
                    s['first'] + s['second'] + s['miss'] == s['load'] for s in states))


def display_number(n, reference, fmt='.6g'):
    # Don't round a change (especially a missed threshold) into equality.
    short = format(n, fmt)
    rounded = float(short)
    if ((n != reference and short == format(reference, fmt)) or
            (rounded < reference) != (n < reference) or (rounded > reference) != (n > reference)):
        return str(n)
    return short


def intermediates(data, changes):
    """Trace both tests backwards; prefer affected, visible intermediate nodes."""
    outputs = {data['goal'][0], data['guard'][0]}
    needed = outputs.copy()
    for k, _, _, _, a, b, _ in reversed(data['nodes']):
        if k in needed:
            needed.update(x for x in (a, b) if isinstance(x, str))
    affected = set(changes)
    candidates = []
    for k, _, _, _, a, b, _ in data['nodes']:
        if a in affected or b in affected:
            affected.add(k)
        if k in needed and k not in outputs:
            candidates.append(k)
    if not candidates:  # Direct checks on inputs, or one-step calculations.
        candidates = [data['goal'][0], data['guard'][0]]
    top = sorted(candidates, key=lambda k: (k not in affected, k not in data['views']))[:3]
    return [k for k in candidates if k in top], bool(changes and not affected & outputs)


def formula(row, names):
    _, _, _, op, a, b, _ = row
    x, y = (names[v][0] if isinstance(v, str) else str(v) for v in (a, b))
    if op in ('min', 'max'):
        return f'{"мин" if op == "min" else "макс"}({x}; {y})'
    if op == 'floor':
        return f'Округляем вниз: {x} / {y}'
    if op == 'pct':
        return f'{x} / {y} × 100 %'
    sign = {'add': '+', 'sub': '−', 'mul': '×', 'div': '/'}[op]
    return f'{x} {sign} {y}'


def storyboard(path, script):
    data = model(path)
    states = linked_plan(data)
    names = {k: (n, u) for k, n, u, *_ in data['controls'] + data['nodes']}
    inputs = [r[0] for r in data['controls']]
    formulas = {r[0]: formula(r, names) for r in data['nodes']}
    split = request_split(data, states)
    constants = {r[0]: r[5] for r in data['nodes']}
    base = states[0]

    def metric(k, state):
        values = [0] + [s[k] for s in states]
        return dict(key=k, name=names[k][0], unit=names[k][1], base=base[k], value=state[k],
                    range=[min(values), max(values)], formula=formulas.get(k, 'Ввод'))

    titles = ['Базовый сценарий'] + [n for n, _ in data['scenarios']]
    lines = script.read_text(encoding='utf8').splitlines() if script else None
    if lines is not None and len(lines) != len(states):
        raise ValueError('Нужна одна строка на каждую сцену, включая базу')
    scenes = []
    for i, (title, state) in enumerate(zip(titles, states)):
        cards, speech = [], [title]
        for role, key in [('Цель', 'goal'), ('Ограничение', 'guard')]:
            k, op, threshold = data[key]
            label, unit = names[k]
            value = state[k]
            ok = value <= threshold if op == '<=' else value >= threshold
            status = 'норма' if ok else 'нарушение'
            shown = f'{display_number(value, threshold)} {unit}'
            cards.append([label, shown, f'{role} {op} {threshold} {unit} · {status}', ok])
            speech.append(f'{label}: {shown}, {status}')
        caption = ' '.join((lines[i] if lines else '. '.join(speech) + '.').split())
        if not caption or len(caption) > 220:
            raise ValueError('Реплика: от 1 до 220 знаков')
        changes = [k for k in inputs if state[k] != base[k]]
        keys, unrelated = intermediates(data, changes)
        distribution = None
        if split:
            keys = ['first', 'second', 'miss']
            distribution = dict(values=[state[k] for k in keys], scale=max(s['load'] for s in states),
                                per_slot=constants['spare'], rent_per_slot=constants['rent'],
                                fixed_rent=constants['plan'])
        # Keep the control positions stable when they all fit.
        visible = inputs if len(inputs) <= 4 else sorted(inputs, key=lambda k: k not in changes)[:4]
        scenes.append(dict(title=title, caption=caption, cards=cards, state=state,
                           changes=changes, controls=[metric(k, state) for k in visible],
                           omitted=len(inputs)-len(visible), unrelated=unrelated,
                           distribution=distribution, metrics=[metric(k, state) for k in keys],
                           results=[dict(metric(data[key][0], state), op=data[key][1],
                                         threshold=data[key][2]) for key in ('goal', 'guard')]))
    return data['title'], scenes


def voice(args, i, caption, tmp):
    if args.mute:
        return b'', 'mute'
    if args.audio:
        src = args.audio / f'{i:02}.wav'
        if not src.is_file():
            raise ValueError(f'Нет записи: {src}')
        mode = src.name
    else:
        mode = shutil.which('espeak-ng') or shutil.which('espeak')
        if not mode:
            raise ValueError('Нет eSpeak NG: укажите --audio или --mute')
        src = tmp / 'tts.wav'
        sp.run([mode, '-v', 'ru', '-s', '150', '-w', src, '--stdin'],
               input=caption.encode(), check=True)
    pcm = sp.check_output(FF + ['-protocol_whitelist', 'file', '-f', 'wav', '-i', src.resolve(),
                               '-t', '61', '-ar', str(RATE), '-ac', '1', '-f', 's16le', '-'])
    if not any(pcm) or len(pcm) > 120 * RATE:
        raise ValueError(f'Пустая запись или больше минуты: {src}')
    return pcm, mode


def stamp(frame):
    mins, ms = divmod(frame * 1000 // FPS, 60000)
    return f'00:{mins:02}:{ms // 1000:02},{ms % 1000:03}'


def caption_beats(text, pcm):
    """Snap likely sentence breaks to pauses, not estimates of individual words."""
    boundaries = list(re.finditer(r'(?<=[.!?]) (?=[А-ЯЁA-Z])', text))
    if not pcm or not boundaries:
        return [(0, text)]
    samples = array('h', pcm)
    if sys.byteorder == 'big':
        samples.byteswap()
    # 10 ms windows. Ignore leading/trailing silence and brief dips inside words.
    hop = RATE//100
    energy = [sum(x*x for x in samples[i:i+hop]) for i in range(0, len(samples), hop)]
    threshold = max(energy)*.0005
    quiet = ''.join('1' if e < threshold else '0' for e in energy)
    pauses = [round((p.start()+p.end())*FPS/200) for p in re.finditer(r'(?<=0)1{8,}(?=0)', quiet)]
    frames = len(samples)/STEP
    beats = []
    start, offset = 0, 0
    for boundary in boundaries:
        estimate = boundary.end()*frames/len(text)
        nearby = [f for f in pauses if start+FPS <= f <= frames-FPS and abs(f-estimate) <= .5*FPS]
        if nearby:
            beats.append((start, text[offset:boundary.start()]))
            start = min(nearby, key=lambda f: abs(f-estimate))
            offset = boundary.end()
    return beats + [(start, text[offset:])]


def timeline(args, scenes, tmp):
    pos, cues, phrases = 0, [], []
    with wave.open(str(tmp / 'mix.wav'), 'wb') as out:
        out.setparams((1, 2, RATE, 0, 'NONE', ''))
        for i, scene in enumerate(scenes, 1):
            text = scene['caption']
            pcm, mode = voice(args, i, text, tmp)
            count = max(4 * FPS, len(text) * FPS // 16, (len(pcm)//2 + STEP-1)//STEP + 10)
            out.writeframes(pcm.ljust(count * STEP * 2, b'\0'))
            scene.update(start=pos, frames=count, audio=mode, samples=len(pcm)//2)
            cues.append(f'{i}\n{stamp(pos)} --> {stamp(pos+count)}\n{text}\n\n')
            beats = scene['beats'] = caption_beats(text, pcm)
            for j, (start, phrase) in enumerate(beats):
                end = beats[j+1][0] if j+1 < len(beats) else count
                phrases.append(f'{len(phrases)+1}\n{stamp(pos+start)} --> {stamp(pos+end)}\n{phrase}\n\n')
            pos += count
    (tmp / 'movie.srt').write_text(''.join(cues), encoding='utf8')
    (tmp / 'movie.phrases.srt').write_text(''.join(phrases), encoding='utf8')


INK, MUTED, GOLD = '#f6f9ff', '#bdcee5', '#ffcf77'
PANEL, RAIL = '#142941', '#354c66'
BLUE, MINT, CORAL = '#79bdff', '#5ce3bf', '#ff977e'


def ease(t, start=0., end=1.):
    u = max(0, min(1, (t-start)/(end-start)))
    return u*u*(3-2*u)


def number(n):
    # Keep groups of digits together even when wrapping the surrounding text.
    if isinstance(n, int):
        return f'{n:,}'.replace(',', '\u202f')
    return str(n).replace('.', ',')


def pair(row):
    a, b = row['base'], row['value']
    if a == b:
        return number(b if isinstance(b, int) else f'{b:.6g}')
    left = number(a if isinstance(a, int) else display_number(a, b))
    right = number(b if isinstance(b, int) else display_number(b, a))
    return f'{left} → {right}'


def lettering(font):
    """Fit each distinct caption once; don't lay it out on every video frame."""
    from PIL import Image, ImageDraw, ImageFont

    @lru_cache(None)
    def face(px, bold):
        if bold and font == 'DejaVuSans.ttf':
            try:
                return ImageFont.truetype('DejaVuSans-Bold.ttf', px)
            except OSError:
                pass
        return ImageFont.truetype(font, px)

    @lru_cache(128)
    def label(text, width, height, maximum, color, bold):
        probe = ImageDraw.Draw(Image.new('L', (1, 1)))
        words = text.replace('\n', ' ').split(' ')
        for px in range(maximum, 15, -1):
            f = face(px, bold)
            lines = ['']
            for word in words:
                candidate = (lines[-1] + ' ' + word).strip()
                if lines[-1] and f.getlength(candidate) > width:
                    lines.append(word)
                else:
                    lines[-1] = candidate
            body = '\n'.join(lines)
            a, b, c, d = probe.multiline_textbbox((0, 0), body, font=f, align='center')
            if c-a <= width and d-b <= height:
                tile = Image.new('RGBA', (ceil(c-a), ceil(d-b)))
                ImageDraw.Draw(tile).multiline_text((-a, -b), body, color, f, align='center')
                return tile
        raise ValueError('Сократите текст: ' + text[:60])
    return label


def grid(box, count, cols, gap=10):
    x, y, w, h = box
    rows = (count + cols-1)//cols
    dx, dy = (w+gap)/cols, (h+gap)/rows
    for i in range(count):
        # A lone input on the last portrait row can use both columns.
        width = w if i == count-1 and i % cols == 0 else dx-gap
        yield x+i%cols*dx, y+i//cols*dy, width, dy-gap


def gauge(draw, x, y, w, row, progress, color, height=10, from_base=False):
    """Common range across scenes, signed quantities, white tick at the base."""
    lo, hi = row['range']
    unit = w/(hi-lo or 1)
    zero = x-lo*unit
    base = zero+row['base']*unit
    origin = base if from_base else zero
    v = origin+(zero+row['value']*unit-origin)*progress
    draw.rounded_rectangle((x, y-height/2, x+w, y+height/2), height/2, RAIL)
    if abs(v-zero) >= 1:
        draw.rectangle((min(v, zero), y-height/2, max(v, zero), y+height/2), color)
    if lo < 0 < hi:
        draw.line((zero, y-height/2-3, zero, y+height/2+3), MUTED, 2)
    draw.line((base, y-height/2-4, base, y+height/2+4), INK, 3)


def routes(draw, text, box, scene, t):
    """Travel along the real split only. No packets to a zero-volume lane."""
    x, y, w, h = box
    s = scene['state']
    source = x+w*.15
    cy = y+h/2
    left = x+w*.40
    width = x+w-left-18
    draw.rounded_rectangle((x, y, x+w, y+h), 20, PANEL)
    labels = ['Казань', 'Резерв', 'Без ответа']
    scale = scene['distribution']['scale']
    module = scene['distribution']['per_slot']
    limits = [f"Лимит: {number(s['main'])}",
              f"Лимит: {s['slots']} × {number(module)} = {number(s['spare'])}",
              f"По {number(s['price'])} ₽ за пропуск"]
    for i, row in enumerate(scene['metrics']):
        color = (BLUE, MINT, CORAL)[i]
        dest = y+(i+.5)*h/3
        start = .15 + .11*i
        progress = ease(t, start+.07, start+.18)

        def point(u):
            edge = 2*source-x-11
            return (edge+(left-edge-12)*u, cy+(dest-cy)*ease(u))

        if row['value']:
            path = [point(k/48) for k in range(49)]
            thickness = 3 + round(12*row['value']/scale)
            draw.line(path, RAIL, thickness)
            end = ease(t, start, start+.07)
            if end:
                draw.line(path[:1+round(end*48)], color, thickness, joint='curve')
            if end == 1:
                draw.polygon([(left-17, dest-9), (left-4, dest), (left-17, dest+9)], color)
            for j in range(3):
                u = (t-start-.05*j)/.07
                if 0 < u < 1:
                    px, py = point(u)
                    draw.ellipse((px-6, py-6, px+6, py+6), color, INK, 2)
        # The guide is the same in all three lanes and all scenarios.
        gauge(draw, left, dest, width, dict(row, range=[0, scale]), progress, color, 20)
        text(labels[i], left, dest-31, width*.56, 27, 25, INK, True, 'left')
        value = number(row['value']) if progress == 1 or not row['value'] else '—'
        text(value, left+width, dest-31, width*.43, 29, 30, color, True, 'right')
        detail = limits[i]
        if progress == 1 and i == 0:
            detail = f"Остаток: {number(s['tail'])}"
        if progress == 1 and i == 2:
            detail = f"{number(s['miss'])} × {number(s['price'])} ₽ = {number(s['loss'])} ₽"
        text(detail, left, dest+31, width, 25, 22, MUTED, False, 'left')
    draw.rounded_rectangle((x+10, cy-49, 2*source-x-10, cy+49), 16, '#223e59', BLUE, 2)
    text('Спрос', source, cy-19, w*.3-28, 24, 23, MUTED)
    text(number(s['load']), source, cy+17, w*.3-28, 33, 30, INK, True)


def inputs(draw, text, box, scene, t, tall):
    rows = scene['controls']
    labels = ['Спрос, запр./ч', 'Лимит Казани, запр./ч', 'Модули резерва', 'Цена пропуска, ₽']
    for i, (row, cell) in enumerate(zip(rows, grid(box, len(rows), 2 if tall else 1))):
        x, y, w, h = cell
        changed = row['key'] in scene['changes']
        color = GOLD if changed else BLUE
        draw.rounded_rectangle((x, y, x+w, y+h), 15, '#392f22' if changed else PANEL,
                               GOLD if changed else None, 3)
        name = labels[i] if scene['distribution'] else f"{row['name']}, {row['unit']}"
        text(name, x+w/2, y+h*.235, w-20, h*.39, 24, color if changed else MUTED)
        text(pair(row), x+w/2, y+h*.57, w-20, h*.27, 30, color if changed else INK, True)
        gauge(draw, x+18, y+h*.83, w-36, row, ease(t, .01, .17), color,
              from_base=bool(scene['changes']))


def calculations(draw, text, box, scene, t):
    rows = scene['metrics']
    for i, (row, cell) in enumerate(zip(rows, grid(box, len(rows), 1))):
        x, y, w, h = cell
        progress = ease(t, .18+.07*i, .42+.07*i)
        color = GOLD if row['base'] != row['value'] else BLUE
        draw.rounded_rectangle((x, y, x+w, y+h), 16, PANEL)
        text(row['name'], x+14, y+h*.22, w*.45, h*.33, 24, INK, True, 'left')
        value = f"{pair(row)} {row['unit']}" if progress == 1 else '—'
        text(value, x+w-14, y+h*.22, w*.49, h*.33, 25, color, True, 'right')
        text(row['formula'], x+w/2, y+h*.565, w-26, h*.33, 22, MUTED)
        gauge(draw, x+18, y+h*.84, w-36, row, progress, color, 12,
              from_base=bool(scene['changes']))


def outcomes(draw, text, box, scene, t, tall):
    s = scene['state']
    for i, cell in enumerate(grid(box, 2, 2 if tall else 1)):
        x, y, w, h = cell
        cx = x+w/2
        row = scene['results'][i]
        name, _, _, passed = scene['cards'][i]
        color = MINT if passed else CORAL
        sign = '≤' if row['op'] == '<=' else '≥'
        bound = row['threshold']
        role = 'Цель' if i == 0 else ('Ограничение' if len(str(bound)) < 10 else 'Порог')
        unit = row['unit']
        p = ease(t, .56+.03*i, .66+.03*i)
        draw.rounded_rectangle((x, y, x+w, y+h), 18, PANEL, color if p == 1 else None, 3)
        verdict = 'Норма' if passed else 'Нарушение'
        split = scene['distribution']
        if split:
            if i == 0:
                name = 'Аренда + потери'
                rent = f"{number(split['fixed_rent'])} + {s['slots']} × {number(split['rent_per_slot'])} ₽"
                text_before = f'Аренда: {rent}'
                formula_text = f"{number(s['plan'])} + {number(s['loss'])} ₽"
                if not passed and sign == '≤' and isinstance(bound, int):
                    verdict = f"Выше на {number(s['total']-bound)} ₽"
            else:
                text_before = 'Ответы / спрос × 100 %'
                formula_text = f"Ответы: {number(s['served'])} из {number(s['load'])}"
        else:
            text_before = ''
            formula_text = row['formula']
        text(name, cx, y+h*.12, w-20, 32, 26, INK, True)
        text(f'{role} {sign} {number(bound)} {unit}', cx, y+h*.305, w-22, 32, 23, MUTED)
        detail = formula_text if t >= .56 else text_before
        if detail:
            text(detail, cx, y+h*.48, w-22, 36, 24, INK)
        if p > 0:
            n = row['value']
            if split and i == 1:
                shown = number(int(n) if n.is_integer() else display_number(n, bound, '.2f'))
            else:
                shown = number(n if isinstance(n, int) else display_number(n, bound))
            # Reveal the exact verdict together with its value, never count up through a limit.
            text(f'{shown} {unit}', cx, y+h*.68+8*(1-p), w-24, 42, 42, color, True, alpha=p)
            text(verdict, cx, y+h*.89, w-24, 26, 23, color, True, alpha=p)


def poster(size, font, title, scene, index, total):
    """Compile a random-access scene. Only geometry moves between solved states."""
    from PIL import Image, ImageDraw
    w, h = size
    tall = h > w
    if tall:
        boxes = [(32, 163, 656, 200), (32, 420, 656, 322), (32, 805, 656, 202)]
    else:
        boxes = [(34, 155, 300, 398), (366, 155, 510, 398), (908, 155, 338, 398)]
    first = 'База → сценарий' if scene['changes'] else ('Как в базе' if index > 1 else 'Условия')
    if scene['omitted']:
        first += f" (+{scene['omitted']})"
    middle = 'Расчёт'
    result = 'Результат'
    if scene['distribution']:
        middle = f"Запросы за час · 0–{number(scene['distribution']['scale'])}"
        result = 'Итог за час'
    if scene['unrelated']:
        middle = 'Ввод не влияет на итог'
    label = lettering(font)
    beats = scene.get('beats', [(0, scene['caption'])])

    def frame(f):
        t = f/(scene['frames']-1)
        image = Image.new('RGB', size, '#0b1528')
        draw = ImageDraw.Draw(image)

        def text(value, x, y, width, height, maximum, color=INK, bold=False, align='center', alpha=1.):
            tile = label(value, width, height, maximum, color, bold)
            shift = {'left': 0, 'center': .5, 'right': 1}[align]
            mask = tile if alpha == 1 else tile.getchannel('A').point(lambda a: a*alpha)
            image.paste(tile, (round(x-shift*tile.width), round(y-tile.height/2)), mask)

        text(f'{index:02} / {total:02}   ·   {title}', w/2, 30, w-64, 42, 25, MUTED)
        text(scene['title'], w/2, 82 if tall else 78, w-64, 54, 43, INK, True)
        active = 0 if t < .16 else 1 if t < .56 else 2
        for i, (heading, box) in enumerate(zip([first, middle, result], boxes)):
            x, y, width, _ = box
            color = GOLD if i == active else MUTED
            text(f'{i+1}  ·  {heading}', x+width/2, y-28, width, 34, 26, color, True)
        inputs(draw, text, boxes[0], scene, t, tall)
        (routes if scene['distribution'] else calculations)(draw, text, boxes[1], scene, t)
        outcomes(draw, text, boxes[2], scene, t, tall)
        text('Модель   ·   белая метка — база', w/2, 1037 if tall else 579, w-64, 28, 24, MUTED)
        phrase = next(body for start, body in reversed(beats) if f >= start)
        text(phrase, w/2, 1150 if tall else 649, w-80, 180 if tall else 96, 34)
        return image
    return frame


def encode(tmp, layout, args, title, scenes):
    size = w, h = SIZES[layout]
    dest = tmp / (layout + '.mp4')
    cmd = FF + ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-r', str(FPS),
                '-i', '-', '-i', tmp / 'mix.wav', '-c:v', 'libx264', '-preset', 'veryfast',
                '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags', '+faststart', dest]
    with sp.Popen(cmd, stdin=sp.PIPE) as proc:
        assert proc.stdin is not None
        for i, scene in enumerate(scenes, 1):
            frame = poster(size, args.font, title, scene, i, len(scenes))
            for f in range(scene['frames']):
                proc.stdin.write(frame(f).tobytes())
    if proc.returncode:
        raise sp.CalledProcessError(proc.returncode, cmd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', nargs='?', type=Path, default=SKILL / 'references/linked.md')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--layout', choices=[*SIZES, 'both'], default='both')
    p.add_argument('--font', default='DejaVuSans.ttf')
    p.add_argument('--script', type=Path)
    group = p.add_mutually_exclusive_group()
    group.add_argument('--audio', type=Path)
    group.add_argument('--mute', action='store_true')
    group.add_argument('--texts', action='store_true')
    args = p.parse_args()
    title, scenes = storyboard(args.input, args.script)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.texts:
        (args.out / 'script.txt').write_text(''.join(s['caption']+'\n' for s in scenes), encoding='utf8')
        return
    with tempfile.TemporaryDirectory(dir=args.out) as folder:
        tmp = Path(folder)
        timeline(args, scenes, tmp)
        layouts = list(SIZES) if args.layout == 'both' else [args.layout]
        for layout in layouts:
            encode(tmp, layout, args, title, scenes)
        report = dict(title=title, fps=FPS, sample_rate=RATE, layouts=layouts, scenes=scenes)
        (tmp / 'movie.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
        for file in tmp.iterdir():
            if file.suffix != '.wav':
                file.replace(args.out / file.name)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, sp.SubprocessError) as err:
        sys.exit(f'movie: {err}')
