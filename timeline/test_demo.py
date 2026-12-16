import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

import demo
from work_timeline_graph import ingest_graph
from work_timeline_sources import board_records
from work_timeline_store import Ref, Store


class LocalTimelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.http, self.token = demo.demo_server(self.root)
        self.addCleanup(self.http.server_close)
        worker = threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": .01})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)
        self.open = build_opener(ProxyHandler({})).open

    def request(self, mode, *, auth=True, **args):
        path = f"http://127.0.0.1:{self.http.server_port}/api/{mode}?" + urlencode(args)
        headers = {"Authorization": "Bearer " + self.token} if auth else {}
        try:
            response = self.open(Request(path, headers=headers), timeout=3)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            result = json.load(response)
            self.assertNotIn(self.token, str(result))
            return response.status, result

    def test_graph_navigation_does_not_expose_ungranted_targets(self):
        self.assertEqual(self.request("objects", auth=False)[0], 401)
        _, catalog = self.request("objects")
        self.assertEqual(len(catalog["objects"]), 8)
        entry = {"source": "teams", "kind": "card", "id": demo.CARD}
        _, card = self.request("state", **entry)
        self.assertEqual(card["fields"]["status"], "done")
        self.assertEqual({r["kind"] for r in card["links"]}, {"episode", "session", "commit", "goal"})
        for obj in catalog["objects"]:
            query = {k: v for k, v in obj.items() if k != "project"}
            code, state = self.request("state", **query)
            self.assertEqual(code, 200)
            self.assertEqual(state["coverage"], "observed")
            if obj["kind"] == "commit":
                self.assertEqual([r["kind"] for r in state["links"]], ["symbol", "symbol"])
        path = self.http.registry
        registry = json.loads(path.read_text())
        next(iter(registry.values()))["objects"] = [entry]
        path.write_text(json.dumps(registry))
        self.assertEqual(len(self.request("objects")[1]["objects"]), 1)
        self.assertEqual(self.request("state", **entry)[1]["links"], [])
        self.assertEqual(self.request("history", **entry, **{"from": demo.iso(0)})[0], 200)
        self.assertEqual(self.request("state", source="git", kind="commit", id=demo.COMMIT)[0], 404)

    def test_late_receipt_history_and_demo_scenarios(self):
        for preset in demo.examples():
            args = dict(preset)
            args.pop("title")
            mode = args.pop("mode")
            if "object" in args:
                args["source"], args["kind"] = args.pop("object").split("/")
            code, body = self.request(mode, **args)
            self.assertEqual(code, 200)
            if mode == "compare":
                self.assertEqual(body["fields"]["status"]["before"], "IN_PROGRESS")
                self.assertEqual(body["fields"]["status"]["after"], "COMPLETED")
            elif mode == "history":
                self.assertEqual(len(body["events"]), 2)
            elif mode == "handoff":
                self.assertEqual(body["cards"][0]["fields"]["status"], "running")
                self.assertEqual(body["cards"][0]["related"][0]["object"]["id"], demo.GOAL)

    def test_replay_graph_and_reject_bad_revision_or_location(self):
        store = Store(self.root / "graph.db", clock=lambda: 1)
        data = {"source_sha": demo.COMMIT, "symbols": [
            {"id": "symbol-a", "label": "f", "file": "src/f.py", "line": "L10"},
        ]}
        grants = ingest_graph(store, demo.PROJECT, data)
        store.clock = lambda: 5
        self.assertEqual(grants, ingest_graph(store, demo.PROJECT, data))
        self.assertEqual(len(grants), 2)
        for obj in grants:
            ref = Ref(demo.PROJECT, **obj)
            page = store.timeline(ref, 0, 5, 5, permit=lambda _: True)
            self.assertEqual(len(page["events"]), 1)
            self.assertEqual(page["events"][0]["effective_at"], 1)
        with self.assertRaises(ValueError):
            ingest_graph(store, demo.PROJECT, {**data, "source_sha": "main"})
        data["symbols"][0]["file"] = "../outside"
        with self.assertRaises(ValueError):
            ingest_graph(store, demo.PROJECT, data)

    def test_foreign_memory_not_linked(self):
        attempt = {"references": {"agentMemory": {
            "project": "another", "memoryId": demo.EPISODE, "sessionId": demo.SESSION}}}
        page = {"task_id": demo.CARD, "events": [{"seq": 1, "field": "attempt", "after": attempt}]}
        event = next(board_records(demo.PROJECT, demo.CARD, page))
        self.assertEqual(event.links, ())
        self.assertNotIn(demo.EPISODE, str(event.fields))
