# GOAL kernel

Сервис хранит цели, критерии, доказательства и историю ревизий в отдельном каталоге проекта. Команды используют ожидаемую версию и ключ повтора. Успешная проверка критерия и независимое подтверждение результата выполняются разными ролями.

## Запуск

Нужен Python 3.11 или новее со стандартной библиотекой. Команды приведены для директории goal.

```sh
python3 -B -m unittest discover -s tests
python3 -IB scripts/goal_constructor.py validate examples/software-change.json
python3 -IB init.py --project demo
HOH_HOME=.state/objects HOH_CHRONOLOGY_AUTH_FILE=.state/principals.json \
  HOH_CHRONOLOGY_PROJECT=demo HOH_HTTP_HOST=127.0.0.1 HOH_HTTP_PORT=8766 \
  python3 -IB server.py
```

При первом запуске init.py создаёт защищённый каталог .state. Три независимых токена принадлежат исполнителю writer, наблюдателю observer и проверяющему reviewer. Реестр хранит SHA-256 и права. Его сервер перечитывает на каждом запросе. Доступ к /health открыт на локальном порту. Остальные операции требуют Bearer. Один процесс и один каталог обслуживают один проект.

## Создание и контрольная точка

Во втором терминале в той же директории запустите команды.

```sh
python3 -IB client.py --token-file .state/writer.token --agent writer --revision 0 --key example-create \
  /v1/goals '{"goal":"Проверить сборку","project":"demo","agent":"writer","criteria":[{"id":"T","description":"Тесты прошли","required":true}]}'
```

Запишите receipt.id как GOAL_ID. После первой команды receipt.revision равна 1. В примере ниже замените значение в угловых скобках полученным ID.

```sh
GOAL_ID='<receipt.id>'
python3 -IB client.py --token-file .state/writer.token --agent writer --revision 1 --key example-check \
  "/v1/goals/$GOAL_ID/checkpoint" '{"note":"Есть отчёт о запуске","functional_evidence":["suite passed"]}'
python3 -IB client.py --token-file .state/observer.token "/v1/goals/$GOAL_ID/revisions"
```

Клиент передаёт X-Agent, Idempotency-Key и X-Goal-Revision. Повтор принятой команды с исходным телом и ревизией возвращает сохранённую квитанцию. При конфликте версии HTTP 409 прочитайте историю и проверьте текущее состояние. Для новой команды используйте новый ключ и актуальную ревизию. Контрольная точка фиксирует продвижение. Статус критерия меняется отдельной командой.

```sh
python3 -IB client.py --token-file .state/writer.token --agent writer --revision 2 --key example-evidence \
  "/v1/goals/$GOAL_ID/criteria/T" '{"status":"PASS","evidence":["suite passed"]}'
```

После независимой проверки результата проверяющий может отправить собственную оценку.

```sh
python3 -IB client.py --token-file .state/reviewer.token --agent reviewer --revision 3 --key example-review \
  "/v1/goals/$GOAL_ID/verify" '{"passed":true,"note":"Проверка воспроизведена"}'
```

Для связи с Agent Teams передаются ID цели, критерий и номер конкретной ревизии. Параметры after, through и generation позволяют читать страницы одного среза истории. Наблюдателю не нужны права записи или экспорта. Сервер не назначает автоматических исполнителей и не включает продолжение задач по умолчанию.

## Контейнер

После init.py можно запустить сервер с теми же данными в Docker. Остановите нативный экземпляр перед повторным открытием каталога.

```sh
docker build -t brain-goal .
mkdir -p .state/objects
docker run --rm --user "$(id -u):$(id -g)" -p 127.0.0.1:8766:8766 \
  -v "$PWD/.state/objects:/data" -v "$PWD/.state/principals.json:/config/principals.json:ro" \
  -e HOH_CHRONOLOGY_PROJECT=demo brain-goal
```
