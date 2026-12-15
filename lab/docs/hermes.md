# Hermes Agent · проверка интеграции / Integration check

[Русский обзор](../README.md) · [English overview](../README.en.md) · [Результаты / Evidence](results.md)

**Две роли.** Чтобы Hermes помог составить экзамен, ему достаточно [навыка наставника](../../skills/sgr-evolution-lab/SKILL.md). Чтобы проверить путь ответа через Hermes, нужен описанный ниже изолированный стенд. Стенд не загружает навык наставника испытуемому.

**Two roles.** The [coach skill](../../skills/sgr-evolution-lab/SKILL.md) helps design an exam. The optional harness below tests the response path through Hermes. The subject does not receive the coach skill or the answer key.

## 1 · Навык / Skill

Из корня архива подготовьте новый профиль. Скрипт проверяет контрольные суммы и не объединяет каталоги. / From the extracted root, stage a new test profile. The helper checks file digests and refuses existing paths.

```bash
python3 -IB lab/sgr_skill.py --new-profile ./sgr-training-profile
```

Для уже установленного клиента выберите этот профиль только для тестового процесса. В каталоге должен появиться `sgr-evolution-lab`. Проверьте открытие `references/task-card.md`. Для возврата выберите старый профиль. / Select the new directory as `HERMES_HOME` only for a test process. Confirm discovery of `sgr-evolution-lab` and open `references/task-card.md`. Switch back to your previous profile to revert.

## 2 · Чистая установка для контрольного прогона / Clean test setup

Проверено: Linux x86-64, непривилегированный пользователь, Python 3.14.4, uv 0.13.6, Git, util-linux `setpriv` 2.41.3 с Landlock (на стенде ABI 8, для сетевых правил нужен ABI ≥4). В примере Bash загрузка исходников и зависимостей использует интернет. Сама проверка выполняется без провайдера модели. Если изоляция недоступна, используйте обычное автономное демо.

Tested on non-root x86-64 Linux, Python 3.14.4, uv 0.13.6, Git, util-linux `setpriv` 2.41.3 with Landlock (ABI 8 tested; network rules require ABI ≥4). The Bash setup uses the network for source and wheels. The test itself uses no model provider. Use the plain offline demo if isolation is unavailable.

```bash
set -euo pipefail
umask 077
work=$(mktemp -d)
src="$work/hermes"
venv="$work/venv"
git clone --branch v0.22.4 --depth 1 --single-branch https://github.com/NousResearch/hermes-agent.git "$src"
test "$(git -C "$src" rev-parse HEAD)" = '4d04303818b61bf3aa09278af48356315515965b'
printf '97367c6bf21aa3711bae5aa0d0662d9a68585a03a2a9d11cd9b17393435c4f91  %s/uv.lock\n' "$src" | sha256sum --check
uv --no-config venv --python /usr/bin/python3 "$venv"
uv --no-config export --project "$src" --frozen --no-default-groups --no-emit-project \
  --no-header --no-annotate --offline | grep -v "^psutil @ git.*sys_platform == 'android'$" > "$work/linux.txt"
uv --no-config pip install --python "$venv/bin/python" --only-binary=:all: --require-hashes --no-deps -r "$work/linux.txt"
uv --no-config pip check --python "$venv/bin/python"
```

Исключена только Android-зависимость psutil из Git. Виртуальное окружение и отчёты находятся за пределами исходников Hermes. / Only the Android-specific Git dependency for psutil is filtered out. Keep the environment and reports outside the Hermes checkout.

## 3 · Экзамен / Exam

```bash
python3 -IB lab/sgr_adapter.py hermes-control --src "$src" --venv "$venv" \
  --task retry --out "$work/short.json" --stop "$work/STOP"
python3 -IB tests/evolution-lab/check_sgr_hermes.py --src "$src" --venv "$venv" --out "$work/check"
```

Ожидайте 40 совпадений в короткой проверке, затем `check.json` с `matches_per_path=120`, `socket_requests=120`, `stopped_after_requests=2`, `model_calls=0`, `remaining_profiles=0`. Второй сценарий сравнивает прямой контроль и два пути через `AIAgent`: имитатор в родительском процессе, затем имитатор за временным Unix-сокетом. Оба используют реальные классы Hermes, но не реальную генерацию. Остановка: создайте `STOP` рядом с соответствующим отчётом. Нужен **новый** каталог при каждом повторе.

Expect 40 matching grades for the focused check. The full check writes `check.json` with the fields above. It compares a direct reference with two paths through a real `AIAgent`: a parent-side simulator and the same simulator over a temporary Unix socket. Create `STOP` next to the relevant report to interrupt between requests. Choose a **new** output directory each time. The worker starts a fresh agent for each question in a disposable process profile and disables tools and memory. This isolates an inspected upstream version; it is not a general sandbox for unknown code.

## 4 · Своя инфраструктура / Bring your own connector

Для реальной модели проще начать с [Ollama или OpenAI](connect.ru.md). Отдельный режим `hermes-model` требует **собственного** доверенного шлюза: абсолютный путь к `sgr-model.sock`, без символьных ссылок, сокет и закрытый каталог (0700) принадлежат текущему пользователю. Добавьте к параметрам Hermes `--socket` с этим путём и задайте новый `--out`. Клиент передаёт по локальному HTTP только два синтетических сообщения. Шлюз сам отвечает за выбор модели, бюджет, запрет повторов и ключи. Без него запуск прекращается. Проверяйте версию модели по независимому журналу.

Direct [Ollama or OpenAI](connect.md) is the simpler first live path. `hermes-model` additionally requires **your own** trusted connector. Supply `--socket` with an absolute, non-symlink path to `sgr-model.sock`, owned by you under your own private directory (0700), and set a new `--out`. The connector must enforce route, budget, identity and no retries. The adapter sends HTTP `POST /v1/chat/completions` with model alias `lab-model`, two synthetic messages, `temperature=0`, `max_tokens=128`, `stream=false`, `reasoning_effort=none`. Return HTTP 200, at most 65,536 bytes, same alias, one complete assistant text with `finish_reason=stop`. It sends no provider credential. A missing connector fails closed. Use independent logs to identify actual inference. No live connector is included or claimed as tested.
