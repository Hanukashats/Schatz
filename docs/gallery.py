"""Build the Russian offline gallery from the actual skill. Writes HTML to stdout."""
from html import escape
import json
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
RENDER = runpy.run_path(str(ROOT / 'scripts/render.py'))['render']
LESSONS = [
    ('beacon', '01  /  Ночная вахта', 'Хватит ли восьми огней на пять лодок?', 'Уберите туман. Есть ли в море лодка, которую никто не заметил?'),
    ('linked', '02  /  Инфраструктура ИИ', 'Сколько стоит отключить резерв?', 'Уберите вторую площадку. Сравните сэкономленную аренду со стоимостью пропущенных запросов.'),
    ('attention', '03  /  Язык', 'Замок на холме или на двери?', 'Сместите фокус с ключа на башни. Что меняет внимание, а что — температура выбора слова?'),
    ('quality', '04  /  Распознавание', 'Камера находит 95 % брака. Верить ли тревоге?', 'Проследите путь партии из 10 000 деталей. Посмотрите, что меняется, когда дефект становится редкостью.'),
    ('mix', '05  /  Маркетинг', 'Лидер проиграл в каждом сегменте', 'Перераспределите миллион рублей. Почему сводный отчёт и контролируемый эксперимент дают разные ответы?'),
    ('strategy', '06  /  Производство', 'Вдвое больше обращений. Где прибыль?', 'Проверьте, как реклама, качество спроса, загрузка цеха и отмены меняют маржу мебельной сети.'),
    ('region', '07  /  Карта', 'Кому не хватает доступа?', 'Сравните территории в разные периоды. Проверьте, как вывод зависит от знаменателя.'),
    ('shape', '08  /  Геометрия', 'Что скрыто внутри?', 'Раздвиньте венцы лотоса или откройте свою трёхмерную модель. У подходящих моделей можно увидеть и скелет.'),
    ('methods', '09  /  Выбор подхода', 'Как проверить решение?', 'Подберите методы под задачу. Проверьте на примере недели, почему достижения одной цели может не хватить.'),
]


BAY = '<svg aria-hidden="true" viewBox="0 0 360 112" width="100%" style="border-radius:12px;background:#1a2c50"><circle cx="287" cy="40" r="24" fill="#ffdead"/><path fill="#3b6284" d="M0 64L61 33 92 62 130 40 170 63 240 45 279 60 334 34 360 42V80H0Z"/><path d="M0 69H360V112H0Z" fill="#17616d"/><path d="M54 32L315 10 332 66Z" fill="#ffe09a" opacity=".33"/><path d="M42 79L48 35H58L65 79Z" fill="#ffedcf"/><path d="M45 51H61L63 63H44Z" fill="#ee7757"/><path d="M0 92L46 72 77 76 107 92ZM37 29L53 15 69 29Z" fill="#142a40"/><path d="M45 33H61" stroke="#ffdf8d" stroke-width="6"/><path d="M160 17h4m-23 23h3m81-21h3m112 2h3M107 74h42m18 18h55m70-15h45M60 99h44m157 6h25" stroke="#bae9dd" opacity=".65" stroke-width="2"/><path d="M117 83l5 -6 5 6-5 6ZM145 99l5-6 5 6-5 6ZM171 76l5-6 5 6-5 6ZM204 86l5-6 5 6-5 6ZM240 99l5-6 5 6-5 6ZM260 75l5-6 5 6-5 6ZM291 87l5-6 5 6-5 6ZM329 97l5-6 5 6-5 6Z" fill="#ffde8a" stroke="#ffefcd"/></svg>'


def gallery():
    buttons, sources = [], []
    for key, label, title, lead in LESSONS:
        data = {'model': key}
        if key in ('linked', 'quality'):
            doc = (ROOT / 'references' / (key + '.md')).read_text(encoding='utf-8')
            data = json.loads(doc.split('```json\n', 1)[1].split('```', 1)[0])
        page = RENDER(data) + '\n'
        art = BAY if key == 'beacon' else ''
        buttons.append(f'<button data-open="{key}"><small>{label}</small>{art}<strong>{title}</strong><span>{lead}</span><b>Открыть опыт →</b></button>')
        sources.append(f'<template id="src-{key}">{escape(page)}</template>')
    return '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Девять опытов · Лаборатория решений</title><style>
*{box-sizing:border-box;min-width:0}body{margin:0;color:#e8f4ec;background:#0d2124;font:17px/1.48 system-ui,sans-serif;overflow-wrap:anywhere}main{max-width:1280px;margin:auto;padding:clamp(16px,4vw,50px)}header{display:flex;align-items:center;justify-content:space-between;gap:12px}small{font:600 13px/1.45 monospace;letter-spacing:.07em;color:#9be0ca}h1{font:normal clamp(38px,5.6vw,80px)/1.02 Georgia;letter-spacing:-.04em;margin:28px 0 16px;max-width:22ch}p{max-width:66ch;margin:0 0 26px;color:#c6dbd8}section{display:grid;grid-template-columns:repeat(6,1fr);gap:14px}button{border:1px solid #47716c;color:inherit;background:#153538;cursor:pointer;text-align:left;border-radius:20px;display:flex;flex-direction:column;gap:12px;align-items:start;padding:clamp(20px,2.1vw,30px);font:inherit;grid-column:span 2;transition:background .2s,transform .2s}section button:first-child,section button:nth-child(2),section button:nth-child(3){grid-column:span 2}section button small{color:#abeece}section button:first-child{background:linear-gradient(145deg,#29356d,#1c444f)}section button:nth-child(3){background:#302b55;border-color:#9285bf}section button:nth-child(3) small{color:#decfff}button:first-child{background:#242d52;border-color:#586198}button:first-child small{color:#bbd7ff}button:nth-child(2){background:#462e2b;border-color:#986752}button:nth-child(2) small{color:#ffc99d}button:last-child{background:#e8efe2;color:#12383a}button:last-child b,button:last-child small{color:#006556}button:hover{transform:translateY(-3px);border-color:#f8cc90}button:focus-visible{outline:3px solid #f8cc90;outline-offset:3px}strong{font:normal clamp(26px,2.6vw,36px)/1.12 Georgia;letter-spacing:-.02em}b{color:#ffdc98;font-size:15px;margin-top:auto;padding-top:8px}#bar{height:60px;display:flex;align-items:center;padding:5px 10px;gap:9px}#back{padding:10px 15px;border-radius:10px;font-size:16px;flex-shrink:0}#label{font-size:14px;line-height:1.16}#follow{display:block;flex-shrink:0;min-height:44px;font-size:15px;padding:8px 11px;background:#ffdc98;color:#10363a;border-radius:10px;margin-left:auto}@media(max-width:620px){#label{display:none}}iframe{display:block;width:100%;height:calc(100vh - 60px);height:calc(100dvh - 60px);border:0;background:#fff}[hidden]{display:none!important}@media(max-width:850px){section{grid-template-columns:1fr 1fr}section button,section button:first-child,section button:nth-child(2),section button:nth-child(3){grid-column:auto}section button:last-child{grid-column:1/-1}}@media(max-width:590px){section{display:block}section button{width:100%;margin-bottom:14px}header{flex-wrap:wrap}}@media(prefers-reduced-motion:reduce){button{transition:none}button:hover{transform:none}}
</style></head><body><main id="index"><header><small>ЛАБОРАТОРИЯ РЕШЕНИЙ</small><small>Шац · 2.1</small></header><h1>Что ускользнуло от взгляда?</h1><p>От ночной вахты — к камере на заводе. Девять опытов без интернета. Числа учебные. Смена опыта сбрасывает его настройки.</p><noscript>Для интерактивной галереи нужен браузер со сценариями. Отдельные страницы содержат текстовую версию.</noscript><section>''' + ''.join(buttons) + '''</section></main><div id="viewer" hidden><div id="bar"><button id="back">← К опытам</button><span id="label"></span><button id="follow">Дальше →</button></div><iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" title="Интерактивный опыт" referrerpolicy="no-referrer"></iframe></div>''' + ''.join(sources) + '''<script>
const $=id=>document.getElementById(id),frame=document.querySelector('iframe');let last;
const paths={beacon:['quality','К камере'],quality:['mix','К рекламе'],mix:['strategy','К прибыли'],strategy:['methods','К методам'],methods:['linked','К резерву'],linked:['region','К карте'],region:['shape','К объёму'],shape:['attention','К словам'],attention:['beacon','К маяку']};
$('follow').onclick=()=>document.querySelector('[data-open="'+paths[last.dataset.open][0]+'"]').click();
for(const b of document.querySelectorAll('[data-open]'))b.onclick=()=>{last=b;$('follow').textContent=paths[b.dataset.open][1]+' →';$('label').textContent=b.querySelector('small').textContent;frame.title=b.querySelector('strong').textContent;frame.srcdoc=$('src-'+b.dataset.open).content.textContent;$('index').hidden=true;$('viewer').hidden=false;window.scrollTo(0,0);$('back').focus()};
$('back').onclick=()=>{frame.removeAttribute('srcdoc');$('viewer').hidden=true;$('index').hidden=false;last.focus()};
</script></body></html>'''


if __name__ == '__main__':
    sys.stdout.buffer.write(gallery().encode('utf-8'))
