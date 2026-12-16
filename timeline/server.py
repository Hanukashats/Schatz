"""Loopback reader for the pilot's explicitly granted objects."""

import argparse
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from work_timeline_memory import NativeMemory, record_verified
from work_timeline_sources import millis
from work_timeline_store import Ref, Store, Stream

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/timeline.js": ("timeline.js", "text/javascript; charset=utf-8"),
    "/timeline.css": ("timeline.css", "text/css; charset=utf-8"),
}
JSON = "application/json; charset=utf-8"


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def log_message(self, *_):
        pass

    def respond(self, code, payload, media_type=JSON):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if media_type == JSON else payload
        self.send_response(code)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def principal(self):
        auth = self.headers.get("Authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{32,128}", auth):
            return None
        digest = hashlib.sha256(auth[7:].encode("ascii")).hexdigest()
        try:
            values = json.loads(self.server.registry.read_text(encoding="utf-8"))
            for value, entry in values.items():
                if hmac.compare_digest(value.encode(), digest.encode()):
                    project = entry["project"]
                    grants = frozenset(Ref(project, **item) for item in entry["objects"])
                    return project, grants, digest
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None
        return None

    def do_GET(self):
        url = urlsplit(self.path)
        if url.scheme or url.netloc or self.headers.get("Host") not in {
            f"{self.server.server_address[0]}:{self.server.server_port}", f"localhost:{self.server.server_port}"
        }:
            return self.respond(404, {"error": "Отсутствует"})
        if url.path in ASSETS:
            name, media = ASSETS[url.path]
            return self.respond(200, (ROOT / name).read_bytes(), media)
        if url.path not in {"/api/state", "/api/history", "/api/compare", "/api/handoff", "/api/objects"}:
            return self.respond(404, {"error": "Отсутствует"})
        principal = self.principal()
        if principal is None:
            return self.respond(401, {"error": "Требуется токен доступа к хронологии"})
        project, grants, reader = principal
        try:
            params = parse_qs(url.query, strict_parsing=True, max_num_fields=12)
            if any(len(values) != 1 for values in params.values()):
                raise ValueError()
            query = {key: values[0] for key, values in params.items()}
            result = self.read_view(url.path[5:], query, project, grants, reader)
        except (ValueError, KeyError):
            return self.respond(400, {"error": "Проверьте параметры запроса и часовой пояс"})
        return self.respond(200, result) if result is not None else self.respond(404, {"error": "Отсутствует"})

    def read_view(self, mode, query, project, grants, reader):
        store = self.server.store
        confirmations = {}
        memory_available = True
        deadline = time.monotonic() + 2.5

        def permit(ref):
            nonlocal memory_available
            if ref not in grants:
                return False
            if ref.source != "memory":
                return True
            if self.server.memory_reader is None:
                return False
            if ref.kind == "session":
                return True
            if ref not in confirmations:
                try:
                    if not memory_available or len(confirmations) >= 8 or time.monotonic() >= deadline:
                        return False
                    confirmations[ref] = self.server.memory_reader.lookup(ref)
                except OSError:
                    memory_available = False
                    confirmations[ref] = False
                except ValueError:
                    confirmations[ref] = False
            return confirmations[ref]
        if "known" not in query and self.server.memory_source:
            settings = self.server.memory_source
            if settings["project"] == project:
                for ref in sorted(grants & settings["records"], key=lambda item: (item.kind, item.id)):
                    record = permit(ref)
                    if isinstance(record, dict):
                        stream = Stream(project, "memory", settings["instance"], settings["generation"], ref.id)
                        record_verified(store, stream, ref, record)
        request_time = time.time_ns() // 1_000_000
        known = millis(query["known"]) if "known" in query else request_time
        effective = millis(query["time"]) if "time" in query else request_time
        if mode == "objects":
            result = {"objects": store.visible_objects(grants, known, permit=permit)}
            if self.server.demo_presets:
                result["examples"] = self.server.demo_presets
            return result
        if mode == "handoff":
            return {"cards": store.handoff(project, query["agent"], effective, known, permit=permit)}
        ref = Ref(project, query["source"], query["kind"], query["id"])
        if mode == "state":
            if ref not in grants:
                return None
            return store.state_at(ref, effective, known, permit=permit,
                                  follow_current="known" not in query)
        lower, upper = millis(query["from"]), effective
        if lower > upper:
            raise ValueError()
        if mode == "compare":
            earlier_knowledge = millis(query.get("known_from"))
            if earlier_knowledge is not None and earlier_knowledge > known:
                raise ValueError()
            changes = store.diff(ref, upper if earlier_knowledge is not None else lower, upper, known,
                                 permit=permit, known_before=earlier_knowledge)
            return {"fields": changes} if changes is not None else None
        scope = (reader, grants, ref, lower, upper, known)
        after = self.server.cursors.read(query.get("cursor"), scope)
        page = store.timeline(ref, lower, upper, known, permit=permit, after=after, limit=20)
        if page:
            page["known_at"] = known
            page["effective_at"] = upper
            if page["next"] is not None:
                page["next"] = self.server.cursors.issue(scope, page["next"])
        return page


class Cursors:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = OrderedDict()

    def read(self, token, scope):
        if token is None:
            return 0
        with self.lock:
            saved = self.entries.get(token)
            if saved is None or saved[0] != scope or saved[2] <= time.monotonic():
                raise ValueError("Timeline cursor unavailable")
            return saved[1]

    def issue(self, scope, position):
        token = secrets.token_urlsafe(24)
        with self.lock:
            if len(self.entries) >= 512:
                self.entries.popitem(last=False)
            self.entries[token] = (scope, position, time.monotonic() + 900)
        return token


def build_server(store, registry, port, memory_reader=None, memory_source=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.store = store
    server.demo_presets = []
    server.registry = Path(registry)
    server.cursors = Cursors()
    server.memory_reader = memory_reader
    server.memory_source = memory_source
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18768)
    memory = parser.add_mutually_exclusive_group()
    memory.add_argument("--memory-reader", type=Path)
    memory.add_argument("--sources", type=Path)
    args = parser.parse_args()
    if args.registry.is_symlink() or args.registry.stat().st_mode & 0o077:
        parser.error("Use a private reader registry")
    reader = NativeMemory("http://127.0.0.1:3111", args.memory_reader) if args.memory_reader else None
    source = None
    if args.sources:
        if args.sources.is_symlink() or args.sources.stat().st_mode & 0o077:
            parser.error("Use a private source configuration")
        config = json.loads(args.sources.read_text(encoding="utf-8"))
        if settings := config.get("memory"):
            project = config["project"]
            reader = NativeMemory(settings["endpoint"], settings["credential_file"])
            source = {"project": project, "instance": settings["instance"], "generation": settings["generation"],
                      "records": {Ref(project, "memory", **row) for row in settings["records"]}}
    with build_server(Store(args.db), args.registry, args.port, reader, source) as http:
        http.serve_forever()


if __name__ == "__main__":
    main()
