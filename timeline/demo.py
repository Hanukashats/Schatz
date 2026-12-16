"""Run an ephemeral, offline timeline over synthetic events and owner records."""

import argparse
import hashlib
import json
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from server import build_server
from work_timeline_graph import ingest_graph
from work_timeline_memory import NativeMemory, observe
from work_timeline_sources import board_records, goal_records, runtime_records
from work_timeline_store import Ref, Store, Stream

PROJECT = "demo"
CARD = "card-example"
GOAL = "g-" + hashlib.sha256(b"example").hexdigest()[:12]
SESSION = "session-example"
EPISODE = "memory-example"
ATTEMPT = "attempt-example"
COMMIT = hashlib.sha1(b"synthetic demo revision", usedforsecurity=False).hexdigest()


def at(minute):
    return int(datetime(2025, 1, 15, 10, minute, tzinfo=UTC).timestamp() * 1000)


def iso(minute):
    return datetime.fromtimestamp(at(minute) / 1000, UTC).isoformat().replace("+00:00", "Z")


def examples():
    return [
        {"title": "Карточка сейчас", "mode": "state", "object": "teams/card", "id": CARD},
        {"title": "История цели", "mode": "history", "object": "goal/goal", "id": GOAL, "from": iso(0)},
        {"title": "Задачи в работе", "mode": "handoff", "agent": "builder", "time": iso(15)},
        {"title": "Запоздалый отчёт", "mode": "compare", "object": "goal/goal", "id": GOAL,
         "from": iso(0), "time": iso(22), "known_from": iso(22), "known": iso(35)},
    ]


def synthetic_reader():
    # The request callback is local and never connects to an AgentMemory server.
    def respond(body):
        match = body["project"] == PROJECT and body["expandIds"] == [EPISODE]
        row = {
            "obsId": EPISODE, "layer": "memory",
            "observation": {"id": EPISODE, "project": PROJECT, "agentId": "reviewer",
                            "agentInstanceId": "local", "visibility": "project", "sessionId": SESSION,
                            "recordState": "active", "verificationState": "verified"},
            "sourceBinding": {"id": EPISODE, "kind": "memory",
                              "digest": hashlib.sha256(b"synthetic verification").hexdigest()},
            "ownerVersion": {"version": 1, "updatedAt": iso(17)},
        }
        return {"mode": "expanded", "truncated": False, "currentProjectRecords": True,
                "results": [row] if match else []}

    return NativeMemory("http://127.0.0.1:1", None, request=respond)


def seed(store):
    """Replay the same deliveries twice to exercise idempotence in the local index."""
    reader = synthetic_reader()
    grants = [
        {"source": source, "kind": kind, "id": value}
        for source, kind, value in (
            ("teams", "card", CARD), ("goal", "goal", GOAL), ("runtime", "attempt", ATTEMPT),
            ("memory", "session", SESSION), ("memory", "episode", EPISODE)
        )
    ]

    def deliver(source, name, record):
        stream = Stream(PROJECT, source, "fixture", "v1", name)
        for _ in range(2):
            store.accept(stream, record.position - 1, record.position, [record])

    def goal(revision, minute, status, reason):
        row = {"project": PROJECT, "at": iso(minute), "revision": revision,
               "action": "decision", "actor": "reviewer", "reason": reason,
               "changes": {"status": {"after": status}, "title": {"after": "Проверить выгрузку отчёта"}}}
        deliver("goal", GOAL, next(goal_records(PROJECT, GOAL, {"records": [row]})))

    def board(stream, minute, seq, kind, **extra):
        page = {"task_id": CARD, "stream": stream,
                "events": [{"seq": seq, "kind": kind, "at_ms": at(minute), **extra}]}
        snapshot = {seq: {"task_id": CARD, "resolved_seq": seq, "existence": "present",
                          "fields": {"core.title": {"quality": "known", "value": "Добавить экспорт CSV"}}}}
        deliver("teams", f"{CARD}.{stream}", next(board_records(
            PROJECT, CARD, page, snapshot if stream == "core" else None,
        )))

    def runtime(seq, minute, status):
        row = {"receipt_sequence": seq, "bridge_attempt_id": ATTEMPT, "agent": "builder",
               "started_at": iso(5), "goal_id": GOAL, "status": status}
        if seq > 1:
            row["finished_at"] = iso(minute)
        deliver("runtime", "receipts", next(runtime_records(PROJECT, {"events": [row]})))

    now = 0
    store.clock = lambda: at(now)
    goal(1, 0, "IN_PROGRESS", "Нужен экспорт с заголовками для пустой выборки.")
    board("core", 0, 1, "created")
    now = 5
    board("teams", 5, 1, "claimed", actor="builder")
    runtime(1, 5, "running")
    now = 7
    board("attempts", 7, 1, "attempt", field="attempt",
          after={"run_id": 1, "owner": "builder", "status": "running", "references": {"goal": {"goal_id": GOAL}}})
    now = 12
    grants.extend(ingest_graph(store, PROJECT, {
        "source_sha": COMMIT, "committed_at_ms": at(11),
        "symbols": [
            {"id": "export", "label": "export_csv", "file": "example/report.py", "line": 8},
            {"id": "header", "label": "write_header", "file": "example/report.py", "line": 3},
        ],
        "edges": [{"source": "export", "target": "header", "relation": "calls"}],
    }))
    now = 17
    observe(store, reader, Ref(PROJECT, "memory", "episode", EPISODE), instance="fixture", generation="v1")
    now = 18
    runtime(2, 18, "completed")
    board("attempts", 18, 2, "attempt", field="attempt",
          after={"run_id": 1, "owner": "builder", "status": "completed", "outcome": "success",
                 "references": {"goal": {"goal_id": GOAL}, "agentMemory": {
                     "project": PROJECT, "sessionId": SESSION, "memoryId": EPISODE}, "git": {"sha": COMMIT}}})
    board("teams", 18, 2, "completed", actor="builder")
    now = 35
    goal(2, 20, "COMPLETED", "Тест пустой выборки прошёл. Подтверждение получено с задержкой.")
    store.clock = lambda: time.time_ns() // 1_000_000
    return reader, grants


def demo_server(folder, port=0):
    path = Path(folder)
    store = Store(path / "timeline.db")
    reader, grants = seed(store)
    token = secrets.token_urlsafe(32)
    registry = path / "readers.json"
    registry.write_text(json.dumps({hashlib.sha256(token.encode()).hexdigest():
                                   {"project": PROJECT, "objects": grants}}), encoding="utf-8")
    registry.chmod(0o600)
    http = build_server(store, registry, port, reader)
    http.demo_presets = examples()
    return http, token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="Local port, 0 chooses an available one")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="brain-timeline-") as directory:
        http, token = demo_server(directory, args.port)
        with http:
            print(f"Откройте http://127.0.0.1:{http.server_port}/")
            print("Вставьте временный токен в поле доступа и нажмите «Открыть».")
            print(token, flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
