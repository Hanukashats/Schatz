# Agent Teams

Одна доска обслуживает один проект. Карточка связывает ответственного, зависимости, историю попыток, ревизию цели, запись памяти и коммит. Данные хранятся в SQLite. Ядро [bd-core](https://github.com/quanghle/bd-sync) управляет задачами и арендой, rmcp предоставляет Streamable HTTP. Версии закреплены в Cargo.lock.

## Запуск на Linux

Нужны Rust 1.99.1, Cargo, компилятор C, Git и Python 3.11+. При первой сборке Cargo загружает пакеты и исходный код bd-core. Команды выполняются из директории board.

```sh
cargo build --locked
cargo test --locked
python3 -IB test_client.py
python3 -IB init.py
TEAMS_PROJECT=demo TEAMS_DB=.state/board.db TEAMS_PRINCIPALS=.state/principals.json \
  TEAMS_BIND=127.0.0.1:18473 target/debug/agent-teams-rust
```

Инициализация нужна один раз. Она создаёт отдельные случайные токены для writer и reviewer и реестр их SHA-256. Оба клиента могут читать доску и брать свободные задачи. Записывает результат только текущий исполнитель. Файл базы запоминает проект при первом открытии. Для другого проекта укажите другую базу и выпустите отдельные токены. Обновлённый реестр читается при перезапуске.

## Проверка одной карточки

Во втором терминале из той же директории запустите команды для пустой доски.

```sh
target/debug/agent-teams-rust probe
python3 -IB client.py --token-file .state/writer.token board_create \
  '{"title":"Проверить сборку","details":"Запустить тесты","request_key":"build-1"}'
python3 -IB client.py --token-file .state/writer.token board_list
```

Повтор с тем же ключом и теми же данными вернёт исходную карточку. Для дочерней карточки передайте массив ID в parents. Полученный id используйте как task_id в board_claim. Полученный runId передайте как run_id в board_update. Поле action принимает heartbeat, complete или block. Для завершения или блокировки заполните summary. Аренда действует 15 минут. Два последовательных истечения требуют разбора оператором.

| Поле board_update | Что сохраняется в истории попытки |
|---|---|
| memory_id | agentMemory.memoryId, идентификатор конкретной записи |
| memory_session | agentMemory.sessionId, идентификатор сессии |
| git_commit | git.sha, полная контрольная сумма коммита из 40 строчных шестнадцатеричных цифр |
| goal | Объект с полями goal_id, criterion_id, revision. Ревизия начинается с 1 |

Поля ссылок необязательны. Идентификаторы сессии и записи независимы. Ссылка не подтверждает наличие объекта или права доступа к нему. Результат с сохранёнными ссылками доступен через board_get и board_history с параметром stream, равным attempts. Вызов board_history также поддерживает core, teams, comments и changes. Передавайте next_cursor как cursor с теми же task_id и stream, пока next_cursor не станет null. board_as_of принимает поле at с ключом seq или time в формате RFC 3339 и показывает последнюю полностью завершённую транзакцию.

Без имени инструмента client.py обслуживает MCP по stdio. Опция --socket позволяет подключаться к локальному посреднику, который уже передаёт запросы stdio от имени отдельного клиента. Не передавайте содержимое токена в аргументах.

## Контейнер

Команда `docker build -t brain-board .` собирает программу из исходников. Для локального запуска на Linux после init.py используйте отдельное хранилище. В контейнер передаётся только реестр хешей.

```sh
mkdir -p .state/data
docker run --rm --user "$(id -u):$(id -g)" -p 127.0.0.1:18473:18473 \
  -v "$PWD/.state/data:/data" -v "$PWD/.state/principals.json:/config/principals.json:ro" \
  -e TEAMS_PROJECT=demo brain-board
```

Не запускайте два сервера на одной базе. Для копии работающей доски используйте резервное копирование SQLite. Импорт прежней доски возможен через TEAMS_IMPORT на новой изолированной базе в формате src/import.rs.
