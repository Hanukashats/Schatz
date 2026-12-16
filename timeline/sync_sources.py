"""Read one pass over the configured pilot objects using their owners' interfaces."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from work_timeline_memory import NativeMemory, NoRedirect, observe
from work_timeline_sources import sync_board, sync_goal_set, sync_hermes, sync_runtime
from work_timeline_store import IDENTIFIER, Ref, Store, Stream


class Loopback:
    def __init__(self, base, credential):
        parts = urlsplit(base)
        if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port
                or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment):
            raise ValueError("Expected a loopback source address")
        self.base = base.rstrip("/")
        self.credential = Path(credential)
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path, body=None, headers=None):
        token = self.credential.read_text(encoding="utf-8").strip()
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                   **(headers or {})})
        with self.opener.open(request, timeout=5) as response:
            data = response.read(2_097_153)
        if len(data) > 2_097_152:
            raise ValueError("Owner response exceeded the size limit")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise TypeError("Malformed owner response")
        return result

    def goal(self, goal_id, **query):
        if not IDENTIFIER.fullmatch(goal_id):
            raise ValueError("Invalid goal ID")
        return self.request("/v1/goals/" + goal_id + "/revisions?" + urlencode(query))

    def board(self, tool, args):
        reply = self.request("/mcp", {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": {k: v for k, v in args.items() if v is not None}},
        }, {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"})
        result = reply.get("result") or {}
        if result.get("isError") or not isinstance(result.get("structuredContent"), dict):
            raise OSError("Unable to read a scoped Agent Teams object")
        return result["structuredContent"]


def codex_page(database, chat, *, after, through, limit):
    try:
        with closing(sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            latest = db.execute(
                "SELECT coalesce(max(seq),0) FROM attempt_events WHERE chat=?", (chat,),
            ).fetchone()[0]
            head = latest if through is None else through
            if not after <= head <= latest:
                return None
            rows = db.execute(
                "SELECT seq,payload FROM attempt_events WHERE chat=? AND seq>? AND seq<=? ORDER BY seq LIMIT ?",
                (chat, after, head, limit + 1),
            ).fetchall()
    except sqlite3.Error:
        return None
    return {"through": head, "next_after": rows[limit - 1][0] if len(rows) > limit else None,
            "events": [{**json.loads(raw), "receipt_sequence": seq} for seq, raw in rows[:limit]]}


def sync(store, config):
    project = config["project"]
    results = {}
    if board := config.get("board"):
        source = Loopback(board["endpoint"], board["credential_file"])
        for task in dict.fromkeys(board["cards"]):
            sync_board(store, project, board["instance"], task,
                       lambda **args: source.board("board_history", args),
                       snapshot=lambda **args: source.board("board_as_of", args),
                       restored_generation=board.get("restored_generation"))
        results["board_cards_checked"] = len(set(board["cards"]))
    if goal := config.get("goal"):
        source = Loopback(goal["endpoint"], goal["credential_file"])
        results["goals_checked"] = len(sync_goal_set(store, project, goal["instance"], goal["ids"], source.goal))
    if codex := config.get("codex"):
        sync_runtime(store, project, codex["instance"], codex["generation"],
                     lambda **args: codex_page(codex["database"], codex["chat"], **args))
        stream = Stream(project, "runtime", codex["instance"], codex["generation"], "receipts")
        results["codex_position"] = store.position(stream)
    if hermes := config.get("hermes"):
        sync_hermes(store, project, hermes["instance"], hermes["generation"], hermes["database"], hermes["session"])
        stream = Stream(project, "runtime", hermes["instance"], hermes["generation"], hermes["session"])
        results["hermes_position"] = store.position(stream)
    if memory := config.get("memory"):
        reader = NativeMemory(memory["endpoint"], memory["credential_file"])
        refs = {Ref(project, "memory", **row) for row in memory["records"]}
        results["memory_confirmed"] = sum(
            observe(store, reader, ref, instance=memory["instance"], generation=memory["generation"]) is not None
            for ref in sorted(refs, key=lambda ref: (ref.kind, ref.id))
        )
        results["memory_configured"] = len(refs)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    if args.config.is_symlink() or args.config.stat().st_mode & 0o077:
        parser.error("Use a private source configuration")
    try:
        results = sync(Store(args.db), json.loads(args.config.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Upstream errors can include private object identifiers and transport URLs.
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 1
    print(json.dumps({"ok": True, **results}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
