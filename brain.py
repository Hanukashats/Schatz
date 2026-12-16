#!/usr/bin/env python3
"""Run the public integration in disposable local services, optionally with demo AgentMemory."""

import argparse
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "timeline"))
from server import build_server
from sync_sources import sync
from work_timeline_graph import ingest_graph
from work_timeline_memory import NativeMemory
from work_timeline_store import Ref, Store

from examples.ledger import total
from graph.repository import extract, git
from integration.services import (
    PROJECT,
    import_code,
    key,
    memory,
    owners,
    private,
    remember,
)


def require(test, message):
    if not test:
        raise RuntimeError(message)


def command(goal, path, operation, revision, body):
    headers = {
        "X-Agent": "writer",
        "Idempotency-Key": operation,
        "X-Goal-Revision": str(revision),
    }
    return goal.request("/v1/goals" + path, body, headers)["receipt"]


def source(client, **selected):
    return {
        "instance": "local",
        "endpoint": client.base,
        "credential_file": str(client.credential),
        **selected,
    }


def workflow(work, board, goal, graph, with_memory, native_graph=None):
    sha = graph["source_sha"]
    criterion = {
        "id": "T",
        "description": "Повтор события не меняет итог",
        "required": True,
    }
    created = command(
        goal,
        "",
        "create-demo",
        0,
        {
            "agent": "writer",
            "project": PROJECT,
            "goal": "Сверить итог поставки",
            "criteria": [criterion],
        },
    )
    goal_id = created["id"]
    task = {
        "title": "Проверить повтор события поставки",
        "request_key": "ledger-once",
        "details": "Повторить событие на 12 единиц. После второй поставки ожидается 15.",
    }
    card = board.board("board_create", task)["id"]
    require(board.board("board_create", task)["id"] == card, "Duplicate card on retry")
    run = board.board("board_claim", {"task_id": card})
    require(run["status"] == "running", "Task not claimed")
    require(total([("a", 12), ("a", 12), ("b", 3)]) == 15, "Ledger replay failed")
    checkpoint = {
        "note": "Сумма после повтора равна 15.",
        "changed_files": ["examples/ledger.py"],
        "functional_evidence": ["total([a=12, a=12, b=3]) == 15"],
    }
    path = f"/{goal_id}/checkpoint"
    receipt = command(goal, path, "replay-test", created["revision"], checkpoint)
    replayed = command(goal, path, "replay-test", created["revision"], checkpoint)
    require(receipt == replayed, "GOAL receipt changed on retry")
    config = {
        "project": PROJECT,
        "board": source(board, cards=[card]),
        "goal": source(goal, ids=[goal_id]),
    }
    args = {
        "task_id": card,
        "run_id": run["runId"],
        "action": "complete",
        "summary": "Повтор подтверждён без двойного учёта.",
        "git_commit": sha,
        "goal": {
            "goal_id": goal_id,
            "criterion_id": "T",
            "revision": receipt["revision"],
        },
    }
    grants = [
        {"source": "goal", "kind": "goal", "id": goal_id},
        {"source": "teams", "kind": "card", "id": card},
    ]
    if with_memory:
        writer, reader = memory(work)
        if native_graph is not None:
            loaded = import_code(native_graph, reader)
            print(
                f"AgentMemory нашла apply_event(). Новых узлов {loaded['newNodes']}, связей {loaded['newEdges']}."
            )
        episode = remember(writer, card, sha)
        args["memory_id"] = episode
        record = {"kind": "episode", "id": episode}
        config["memory"] = source(reader, generation="demo", records=[record])
        grants.append({"source": "memory", **record})
    updated = board.board("board_update", args)
    require(updated["status"] == "done", "Task did not reach done")
    print(f"Карточка {card} завершена. GOAL {goal_id}, ревизия {receipt['revision']}.")
    return config, grants


def revision_count(store):
    with closing(sqlite3.connect(store.path)) as db:
        return db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]


def index(work, graph, config, grants):
    store = Store(work / "timeline.db")
    grants = grants + ingest_graph(store, PROJECT, graph)
    stats = sync(store, config)
    count = revision_count(store)
    require(count > 0, "Empty index")
    sync(store, config)
    ingest_graph(store, PROJECT, graph)
    require(count == revision_count(store), "Duplicate revisions after replay")
    allowed = {Ref(PROJECT, **item) for item in grants}
    reader = settings = None
    if "memory" in config:
        require(
            stats["memory_confirmed"] == 1,
            "Memory owner did not confirm the project record",
        )
        spec = config["memory"]
        reader = NativeMemory(spec["endpoint"], spec["credential_file"])
        settings = {
            "project": PROJECT,
            "instance": spec["instance"],
            "generation": spec["generation"],
            "records": {Ref(PROJECT, "memory", **item) for item in spec["records"]},
        }

    def permit(ref):
        if ref not in allowed:
            return False
        return reader.lookup(ref) if ref.source == "memory" and reader else True

    now = time.time_ns() // 1_000_000
    item = Ref(PROJECT, "teams", "card", config["board"]["cards"][0])
    state = store.state_at(item, now, now, permit=permit)
    require(state and state["fields"].get("status") == "done", "Missing card status")
    links = {link["source"] for link in state["links"]}
    expected = {"goal", "git"} | ({"memory"} if reader else set())
    require(expected <= links, f"Missing card links: {expected - links}")
    commit = Ref(PROJECT, "git", "commit", graph["source_sha"])
    code = store.state_at(commit, now, now, permit=permit)
    require(
        code and any(link["source"] == "graphify" for link in code["links"]),
        "Missing code links",
    )
    print(
        f"Повторный импорт сохранил {count} ревизий. Связи карточки: {', '.join(sorted(links))}."
    )
    print(f"Git {graph['source_sha'][:12]} → Graphify, узлов: {len(graph['symbols'])}.")
    return store, grants, reader, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--board", type=Path, default=ROOT / "board/target/debug/agent-teams-rust"
    )
    parser.add_argument("--graphify", default="graphify")
    parser.add_argument(
        "--memory",
        action="store_true",
        help="Write one synthetic record to the demo Compose volume",
    )
    parser.add_argument(
        "--import-graph",
        action="store_true",
        help="Import the example code graph into demo memory",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run the integration assertions without starting a UI",
    )
    args = parser.parse_args()
    if not args.board.is_file():
        parser.error(
            "Build the board with cargo build --locked --manifest-path board/Cargo.toml"
        )
    os.umask(0o077)
    if args.import_graph and not args.memory:
        parser.error("--import-graph requires --memory")
    graph, native = extract(
        ROOT, ["examples/ledger.py"], executable=args.graphify, include_native=True
    )
    require(
        (ROOT / "examples/ledger.py").read_bytes()
        == git(ROOT, "show", graph["source_sha"] + ":examples/ledger.py"),
        "Local example differs from its Git commit",
    )
    with tempfile.TemporaryDirectory(prefix="brain-") as tmp:
        work = Path(tmp)
        with owners(work, args.board) as (board, goal):
            config, grants = workflow(
                work,
                board,
                goal,
                graph,
                args.memory,
                native if args.import_graph else None,
            )
            store, grants, reader, settings = index(work, graph, config, grants)
            if args.check:
                print("OK")
                return
            token, digest = key()
            registry = private(
                work / "readers.json", {digest: {"project": PROJECT, "objects": grants}}
            )
            with build_server(store, registry, 0, reader, settings) as http:
                print(f"http://127.0.0.1:{http.server_port}/", flush=True)
                print(
                    "Вставьте этот одноразово показанный токен в поле доступа:",
                    token,
                    flush=True,
                )
                http.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
