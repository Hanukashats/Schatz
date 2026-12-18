"""Build the Russian offline gallery from the actual skill. Writes HTML to stdout."""
from html import escape
import json
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1] / 'skills/native-operator-interaction'
RENDER = runpy.run_path(str(ROOT / 'scripts/render.py'))['render']
LESSONS = [
    ('linked', '01  /  Инфраструктура ИИ', 'Сколько стоит отключить резерв?', 'Уберите вторую площадку. Сравните сэкономленную аренду со стоимостью пропущенных запросов.'),
    ('attention', '02  /  Язык', 'Замок на холме или на двери?', 'Сместите фокус с ключа на башни. Что меняет внимание, а что — температура выбора слова?'),
    ('quality', '03  /  Распознавание', 'Камера находит 95 % брака. Верить ли тревоге?', 'Проследите путь партии из 10 000 деталей. Посмотрите, что меняется, когда дефект становится редкостью.'),
    ('mix', '04  /  Маркетинг', 'Лидер проиграл в каждом сегменте', 'Перераспределите миллион рублей. Почему сводный отчёт и контролируемый эксперимент дают разные ответы?'),
    ('strategy', '05  /  Производство', 'Вдвое больше обращений. Где прибыль?', 'Проверьте, как реклама, качество спроса, загрузка цеха и отмены меняют маржу мебельной сети.'),
    ('region', '06  /  Карта', 'Кому не хватает доступа?', 'Сравните территории в разные периоды. Проверьте, как вывод зависит от знаменателя.'),
    ('shape', '07  /  Геометрия', 'Что скрыто внутри?', 'Раздвиньте венцы лотоса или откройте свою трёхмерную модель. У подходящих моделей можно увидеть и скелет.'),
    ('methods', '08  /  Выбор подхода', 'Как проверить решение?', 'Подберите методы под задачу. Проверьте на примере недели, почему достижения одной цели может не хватить.'),
]


def gallery():
    buttons, sources = [], []
    for key, label, title, lead in LESSONS:
        data = {'model': key}
        if key in ('linked', 'quality'):
            doc = (ROOT / 'references' / (key + '.md')).read_text(encoding='utf-8')
            data = json.loads(doc.split('```json\n', 1)[1].split('```', 1)[0])
        page = RENDER(data) + '\n'
        buttons.append(f'<button data-open="{key}"><small>{label}</small><strong>{title}</strong><span>{lead}</span><b>Открыть опыт →</b></button>')
        sources.append(f'<template id="src-{key}">{escape(page)}</template>')
    return '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Восемь опытов · Лаборатория решений</title><style>
*{box-sizing:border-box;min-width:0}body{margin:0;color:#e8f4ec;background:#0d2124;font:17px/1.48 system-ui,sans-serif;overflow-wrap:anywhere}main{max-width:1280px;margin:auto;padding:clamp(16px,4vw,50px)}header{display:flex;align-items:center;justify-content:space-between;gap:12px}small{font:600 13px/1.45 monospace;letter-spacing:.07em;color:#9be0ca}h1{font:normal clamp(40px,6.6vw,92px)/1.02 Georgia;letter-spacing:-.04em;margin:28px 0 16px;max-width:17ch}p{max-width:66ch;margin:0 0 26px;color:#c6dbd8}section{display:grid;grid-template-columns:repeat(6,1fr);gap:14px}button{border:1px solid #47716c;color:inherit;background:#153538;cursor:pointer;text-align:left;border-radius:20px;display:flex;flex-direction:column;gap:12px;align-items:start;padding:clamp(20px,2.1vw,30px);font:inherit;grid-column:span 2;transition:background .2s,transform .2s}button:first-child,button:nth-child(2){grid-column:span 3}button:first-child{background:#242d52;border-color:#586198}button:first-child small{color:#bbd7ff}button:nth-child(2){background:#462e2b;border-color:#986752}button:nth-child(2) small{color:#ffc99d}button:last-child{background:#e8efe2;color:#12383a}button:last-child b,button:last-child small{color:#006556}button:hover{transform:translateY(-3px);border-color:#f8cc90}button:focus-visible{outline:3px solid #f8cc90;outline-offset:3px}strong{font:normal clamp(26px,2.6vw,36px)/1.12 Georgia;letter-spacing:-.02em}b{color:#ffdc98;font-size:15px;margin-top:auto;padding-top:8px}#bar{height:60px;display:flex;align-items:center;padding:6px 12px;gap:15px}#back{padding:10px 15px;border-radius:10px;font-size:16px;flex-shrink:0}#label{font-size:14px}iframe{display:block;width:100%;height:calc(100vh - 60px);height:calc(100dvh - 60px);border:0;background:#fff}[hidden]{display:none!important}@media(max-width:850px){section{grid-template-columns:1fr 1fr}section button,section button:first-child,section button:nth-child(2){grid-column:auto}section button:last-child{grid-column:auto}}@media(max-width:590px){section{display:block}section button{width:100%;margin-bottom:14px}header{flex-wrap:wrap}}@media(prefers-reduced-motion:reduce){button{transition:none}button:hover{transform:none}}
</style></head><body><main id="index"><header><small>ЛАБОРАТОРИЯ РЕШЕНИЙ</small><small>Шац · 2.0</small></header><h1>Когда интуиция подводит</h1><p>Восемь опытов без интернета. Выберите вопрос, сделайте прогноз и поменяйте одно условие. Все данные учебные. При возврате в каталог опыт сбрасывается.</p><noscript>Для интерактивной галереи нужен браузер со сценариями. Отдельные страницы содержат текстовую версию.</noscript><section>''' + ''.join(buttons) + '''</section></main><div id="viewer" hidden><div id="bar"><button id="back">← К опытам</button><span id="label"></span></div><iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" title="Интерактивный опыт" referrerpolicy="no-referrer"></iframe></div>''' + ''.join(sources) + '''<script>
const $=id=>document.getElementById(id),frame=document.querySelector('iframe');let last;
for(const b of document.querySelectorAll('[data-open]'))b.onclick=()=>{last=b;$('label').textContent=b.querySelector('small').textContent;frame.title=b.querySelector('strong').textContent;frame.srcdoc=$('src-'+b.dataset.open).content.textContent;$('index').hidden=true;$('viewer').hidden=false;window.scrollTo(0,0);$('back').focus()};
$('back').onclick=()=>{frame.removeAttribute('srcdoc');$('viewer').hidden=true;$('index').hidden=false;last.focus()};
</script></body></html>'''


if __name__ == '__main__':
    sys.stdout.buffer.write(gallery().encode('utf-8'))
