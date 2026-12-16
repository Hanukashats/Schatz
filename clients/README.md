# Подключение агентов по MCP

Для памяти нужен работающий контейнер из корневого Compose и Node.js 22. Из корня репозитория подготовьте отдельный доступ на чтение. На POSIX-системах можно использовать следующие команды.

```sh
umask 077
private_dir=$(mktemp -d)
docker compose exec -T --user node memory node issue-token.mjs demo reader --read-only > "$private_dir/reader.token"
python3 -IB clients/memory.py --token-file "$private_dir/reader.token"
```

Процесс читает JSON-RPC из stdin. Завершите проверку через Ctrl+D. В клиенте MCP укажите тип stdio, исполняемый файл python3 и аргументы `-IB`, абсолютный путь к `clients/memory.py`, `--token-file` и абсолютный путь к файлу токена. По умолчанию используется порт 13111 на loopback. Если порт изменился, добавьте `--port` и номер. Для записи выпустите отдельный токен писателя по [инструкции](../memory/README.md). Не давайте агенту доступ к Docker или к серверному ключу подписи.

Мост основан на штатном клиенте AgentMemory 0.9.30. Из него убран неявный поиск ключей в домашнем каталоге. В вызове `memory_save` пропустите поля `recordState` и `verificationState`. Допустимая начальная пара значений — `active` и `unverified`. HTTP 401 означает ошибку аутентификации. При HTTP 403 проверьте доступ, проект и допустимые аргументы. Если ответ на запись не получен, сначала проверьте, сохранилась ли она. Клиент не повторяет запись автоматически.

Доска использует собственные токены. После [инициализации](../board/README.md) запустите `python3 -IB board/client.py --token-file board/.state/writer.token` без имени инструмента. Появится второй stdio-сервер. GOAL предоставляет [версионированный HTTP API и CLI](../goal/README.md). Для чтения связей кода используйте [Graphify](../graph/README.md).
