import hashlib
import json
import secrets
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from import_snapshot import import_snapshot
from server import build_server
from work_timeline_memory import NativeMemory, observe
from work_timeline_sources import (
    memory_record,
    sync_board,
    sync_goal_set,
    sync_hermes,
    sync_runtime,
)
from work_timeline_store import Conflict, Proof, Record, Ref, Store, Stream, _digest


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.time = 0
        self.store = Store(Path(self.tmp.name) / "timeline.db", clock=lambda: self.time)
        self.card = Ref("pilot", "teams", "card", "A")
        self.goal = Ref("pilot", "goal", "goal", "g-abc")
        self.board = Stream("pilot", "teams", "board", "v1", "A")
        self.kernel = Stream("pilot", "goal", "server", "v1", "g-abc")
        self.permitted = {self.card, self.goal}

    def add(self, stream, ref, pos, effective, received, fields, **kwargs):
        self.time = received
        row = Record(ref, f"event-{pos}", 1, pos, effective, kwargs.pop("action", "updated"), fields, **kwargs)
        self.store.accept(stream, self.store.position(stream), pos, [row])
        return row

    def state(self, ref, t, k):
        return self.store.state_at(ref, t, k, permit=self.permitted.__contains__)

    def test_four_time_answers_and_no_future_receipt_in_coverage(self):
        self.add(self.board, self.card, 1, 1000, 1000, {"status": "running"})
        self.add(self.kernel, self.goal, 1, 1000, 1000, {"status": "IN_PROGRESS", "criterion": "UNKNOWN"})
        self.add(self.board, self.card, 2, 1004, 1004, {"status": "done"}, links=(self.goal,))
        self.add(self.kernel, self.goal, 2, 1005, 1005, {"status": "COMPLETED", "criterion": "PASS"})
        self.add(self.kernel, self.goal, 3, 1006, 1008, {"status": "BLOCKED", "decision_reason": "Check failed"})
        for t, k, expected in [
            (1003, 1009, ("running", "IN_PROGRESS", "UNKNOWN")),
            (1004, 1009, ("done", "IN_PROGRESS", "UNKNOWN")),
            (1007, 1007, ("done", "COMPLETED", "PASS")),
            (1007, 1009, ("done", "BLOCKED", "PASS")),
        ]:
            card = self.state(self.card, t, k)["fields"]
            goal = self.state(self.goal, t, k)["fields"]
            self.assertEqual((card["status"], goal["status"], goal["criterion"]), expected)
        early = self.state(self.goal, 1007, 1007)
        self.assertNotIn("decision_reason", early["fields"])
        self.assertEqual(early["sources"]["g-abc"]["last_read"], 1005)
        self.assertEqual(self.state(self.goal, 1007, 1009)["provenance"]["status"]["known_at"], 1008)
        self.assertEqual(self.state(self.goal, 1007, 999)["coverage"], "unknown")

    def test_coverage_queries_scale_with_sources_and_keep_last_visible_generation(self):
        other = Stream("pilot", "teams", "board", "v1", "A.comments")
        restored = Stream("pilot", "teams", "board", "v2", "A")
        rows = [Record(self.card, f"event-{n}", 1, n, n, "updated", {"n": n}) for n in range(1, 101)]
        self.time = 100
        self.store.accept(self.board, 0, 100, rows)
        self.add(other, self.card, 1, 101, 101, {})
        self.add(restored, self.card, 1, 102, 102, {})
        self.time = 103
        self.store.note_gap(restored, "source_gap")
        self.add(self.board, self.card, 101, 104, 104, {"n": 101})

        for known, last_read, gap in [(101, 100, None), (103, 102, "source_gap"), (104, 104, None)]:
            with self.subTest(known=known), self.store._connect() as db:
                queries = []
                db.execute("BEGIN")
                db.set_trace_callback(queries.append)
                state = self.store._state(db, self.card, 104, known, self.permitted.__contains__)
                self.assertEqual(list(state["sources"]), ["A", "A.comments"])
                self.assertEqual(state["sources"]["A"], {"last_read": last_read, "gap": gap})
                self.assertEqual(state["sources"]["A.comments"], {"last_read": 101, "gap": None})
                self.assertLessEqual(sum("source_checks" in sql for sql in queries), 4)

    def test_idempotent_position_and_import_reconciliation_after_interruption(self):
        row = Record(self.card, "A-event", 1, 1, 101, "created", {"status": "ready"})
        with self.assertRaises(RuntimeError):
            self.store.accept(self.board, 0, 1, [row], fault=lambda: self.fail_page())
        self.assertEqual(self.store.position(self.board), 0)
        self.assertIsNone(self.state(self.card, 101, 1000))
        self.time = 200
        result = self.store.accept(self.board, 0, 1, [row])
        reopened = Store(self.store.path, clock=lambda: 400)
        self.assertEqual(reopened.accept(self.board, 0, 1, [row])["received"], result["received"])
        next_row = Record(self.card, "next", 1, 2, 105, "updated", {"status": "running"})
        reopened.accept(self.board, 0, 2, [row, next_row])
        checked = reopened.reconcile(self.board, 0, 2, {
            (row.event, row.version): _digest(asdict(row)), ("wrong-event", 1): "wrong",
        })
        self.assertEqual(checked["missing"], [("wrong-event", 1)])
        self.assertEqual(checked["extra"], [("next", 1)])
        with self.assertRaises(Conflict):
            reopened.accept(self.board, 0, 1, [])

    def test_import_resumes_behind_live_cursor_and_keeps_current_version(self):
        older = Record(self.card, "first", 1, 1, 80, "created", {"status": "ready"})
        current = Record(self.card, "first", 2, 2, 90, "corrected", {"status": "running"})
        self.time = 100
        self.store.accept(self.board, 0, 2, [current])
        source = Path(self.tmp.name) / "snapshot.json"
        source.write_text(json.dumps({"stream": asdict(self.board), "after": 0, "pages": [
            {"through": 1, "records": [asdict(older)]}, {"through": 2, "records": [asdict(current)]},
        ]}))
        checksum = hashlib.sha256(source.read_bytes()).hexdigest()

        class InterruptAfterPage:
            calls = 0

            def position(inner, stream):
                return self.store.position(stream)

            def accept(inner, *args, **kwargs):
                result = self.store.accept(*args, **kwargs)
                inner.calls += 1
                if inner.calls == 1:
                    raise RuntimeError("interrupted after commit")
                return result

        self.time = 120
        with self.assertRaises(RuntimeError):
            import_snapshot(InterruptAfterPage(), source, checksum)
        reopened = Store(self.store.path, clock=lambda: 130)
        self.assertEqual(reopened.position(self.board), 2)
        receipt = import_snapshot(reopened, source, checksum)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["by_kind"], {"card": 2})
        self.assertEqual(receipt["pages"], 2)
        events = reopened.timeline(self.card, 0, 130, 130, permit=self.permitted.__contains__)["events"]
        self.assertEqual({row["version"]: row["known_at"] for row in events}, {1: 120, 2: 100})
        self.assertEqual(reopened.state_at(self.card, 130, 130, permit=self.permitted.__contains__)["fields"]["status"],
                         "running")
        self.assertEqual(import_snapshot(reopened, source, checksum), receipt)

    def test_replaying_snapshot_after_withdrawal_keeps_old_event_hidden(self):
        ref = Ref("pilot", "memory", "episode", "historical")
        self.permitted.add(ref)
        stream = Stream("pilot", "memory", "native", "v1", "episodes")
        revoked = Record(ref, "entry", 2, 2, 30, "retracted")
        self.time = 40
        self.store.accept(stream, 0, 2, [revoked])
        original = Record(ref, "entry", 1, 1, 15, "observed", {"record_state": "active"})
        source = Path(self.tmp.name) / "revoked.json"
        source.write_text(json.dumps({"stream": asdict(stream), "after": 0, "pages": [
            {"through": 1, "records": [asdict(original)]}, {"through": 2, "records": [asdict(revoked)]},
        ]}))
        checksum = hashlib.sha256(source.read_bytes()).hexdigest()
        self.time = 45
        receipt = import_snapshot(self.store, source, checksum)
        self.assertTrue(receipt["ok"])
        self.assertEqual(import_snapshot(self.store, source, checksum), receipt)
        self.assertIsNone(self.state(ref, 20, 45))
        self.assertIsNone(self.store.timeline(ref, 0, 45, 45, permit=self.permitted.__contains__))

    def test_snapshot_validation_precedes_page_writes(self):
        row = Record(self.card, "first", 1, 1, 20, "created", {"status": "ready"})
        source = Path(self.tmp.name) / "malformed.json"
        invalid = {**asdict(row), "event": "second", "position": 3}
        source.write_text(json.dumps({"stream": asdict(self.board), "after": 0, "pages": [
            {"through": 1, "records": [asdict(row)]}, {"through": 2, "records": [invalid]},
        ]}))
        with self.assertRaises(ValueError):
            import_snapshot(self.store, source, hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(self.store.position(self.board), 0)
        self.assertIsNone(self.state(self.card, 100, 100))

    @staticmethod
    def fail_page():
        raise RuntimeError("interrupted import")

    def test_withdrawal_and_current_scope_remove_supported_information(self):
        memory = Stream("pilot", "memory", "owner", "v1", "proofs")
        a = Ref("pilot", "memory", "episode", "one")
        b = Ref("pilot", "memory", "episode", "two")
        self.permitted.update({a, b})
        self.time = 110
        for pos, ref in [(1, a), (2, b)]:
            record = memory_record("pilot", {"kind": "episode", "id": ref.id, "position": pos,
                                             "version": 1, "record_state": "active", "effective_at": 0.1})
            self.store.accept(memory, pos - 1, pos, [record])
        self.add(self.board, self.card, 1, 100, 110, {"status": "running"})
        self.add(self.board, self.card, 2, 100, 110, {"diagnosis": "supported"},
                 supports=(Proof(a, "one", 1), Proof(b, "two", 1)))
        backup = Path(self.tmp.name) / "backup.db"
        shutil.copyfile(self.store.path, backup)
        backup.chmod(0o600)
        self.assertEqual(self.state(self.card, 120, 120)["fields"]["diagnosis"], "supported")
        self.time = 130
        self.store.accept(memory, 2, 3, [memory_record("pilot", {
            "kind": "episode", "id": "one", "position": 3, "version": 2, "record_state": "retracted",
        })])
        self.assertIsNone(self.state(a, 100, 120))
        page = self.store.timeline(self.card, 0, 140, 120, permit=self.permitted.__contains__)
        self.assertEqual(len(page["events"][1]["supports"]), 1)
        self.permitted.remove(b)
        self.assertNotIn("diagnosis", self.state(self.card, 120, 120)["fields"])
        self.assertEqual(len(self.store.timeline(self.card, 0, 140, 120, permit=self.permitted.__contains__)["events"]), 1)
        restored = Store(backup)
        restored.merge_withdrawals(self.store.withdrawals())
        self.assertIsNone(restored.state_at(a, 100, 120, permit=self.permitted.__contains__))
        self.assertNotIn("diagnosis", restored.state_at(
            self.card, 120, 120, permit=self.permitted.__contains__,
        )["fields"])

    def test_handoff_and_presentation_use_distinct_confirmed_layers(self):
        runtime = Stream("pilot", "runtime", "bridge", "v1", "receipts")
        memory = Stream("pilot", "memory", "owner", "v1", "proofs")
        attempt = Ref("pilot", "runtime", "attempt", "turn-A")
        other = Ref("pilot", "teams", "card", "B")
        episode = Ref("pilot", "memory", "episode", "E")
        self.permitted.update({attempt, other, episode})
        self.add(self.board, self.card, 1, 100, 100, {"core.title": "Duplicate", "assignee": "agent-a"})
        self.add(self.board, other, 2, 100, 100, {"core.title": "Duplicate", "assignee": "agent-b"})
        self.add(memory, episode, 1, 100, 101, {"record_state": "active"})
        self.add(self.board, self.card, 3, 104, 104, {"assignee": "agent-b"})
        self.add(self.board, self.card, 4, 105, 105, {"assignee": "agent-a"}, links=(attempt,))
        self.add(runtime, attempt, 1, 105, 105, {"status": "running"})
        self.add(runtime, attempt, 2, 108, 108, {"presented_to": "turn-A"}, supports=(Proof(episode, "event-1", 1),))
        old = self.state(attempt, 106, 106)
        self.assertNotIn("presented_to", old["fields"])
        self.assertEqual(self.state(episode, 106, 106)["provenance"]["record_state"]["known_at"], 101)
        results = self.store.handoff("pilot", "agent-a", 110, 110, permit=self.permitted.__contains__)
        self.assertEqual([row["object"]["id"] for row in results], ["A"])
        self.assertEqual(results[0]["related"][0]["fields"]["presented_to"], "turn-A")

    def test_current_navigation_moves_to_verified_successor_without_reusing_its_proof(self):
        old = Ref("pilot", "memory", "episode", "mem_old")
        new = Ref("pilot", "memory", "episode", "mem_new")
        visible = {}
        self.permitted.update({old, new})

        def record(ref, version, supersedes=()):
            return {
                "id": ref.id, "project": "pilot", "agentId": "author", "agentInstanceId": "native",
                "visibility": "project", "recordState": "active", "verificationState": "verified",
                "binding": "a" * 64 if version == 1 else "b" * 64,
                "version": version, "supersedes": list(supersedes), "updatedAt": "2025-01-15T10:00:00Z",
            }

        def permit(ref):
            if ref not in self.permitted:
                return False
            if ref.source == "memory":
                return visible.get(ref)
            return True

        self.time = 100
        visible[old] = record(old, 1)
        stream = Stream("pilot", "memory", "owner", "v1", old.id)
        self.store.observe_memory(stream, old, visible[old], {"verification_state": "verified"},
                                  100, previous_time_known=True)
        self.add(self.board, self.card, 1, 100, 110, {"status": "running"}, links=(old,))
        self.add(self.board, self.card, 2, 100, 110, {"diagnosis": "old proof"},
                 supports=(Proof(old, old.id, 1),))
        before = self.store.state_at(self.card, 115, 115, permit=permit)
        self.assertEqual(before["links"], [asdict(old)])
        self.assertIn("diagnosis", before["fields"])
        copy = Path(self.tmp.name) / "old.db"
        shutil.copyfile(self.store.path, copy)
        copy.chmod(0o600)
        visible.pop(old)
        self.time = 120
        visible[new] = record(new, 2, [old.id])
        stream = Stream("pilot", "memory", "owner", "v1", new.id)
        self.store.observe_memory(stream, new, visible[new], {"verification_state": "verified"},
                                  120, previous_time_known=True)
        self.assertEqual(self.store.state_at(self.card, 115, 115, permit=permit)["links"], [])
        after = self.store.state_at(self.card, 125, 125, permit=permit)
        self.assertEqual(after["links"], [asdict(new)])
        self.assertNotIn("diagnosis", after["fields"])
        restored = Store(copy).state_at(self.card, 125, 125, permit=permit)
        self.assertEqual(restored["links"], [])
        self.assertNotIn("diagnosis", restored["fields"])
        self.permitted.remove(new)
        self.assertEqual(self.store.state_at(self.card, 125, 125, permit=permit)["links"], [])

    def test_native_binding_detects_same_id_change_and_rejects_an_old_server(self):
        ref = Ref("pilot", "memory", "episode", "mem_exact")
        observation = {"id": ref.id, "project": "pilot", "visibility": "project",
                       "recordState": "active", "verificationState": "verified"}
        row = {"obsId": ref.id, "layer": "memory", "observation": observation,
               "ownerVersion": {"version": 1, "updatedAt": "2025-01-15T10:00:00Z"},
               "sourceBinding": {"id": ref.id, "kind": "memory", "digest": "a" * 64}}
        source = {"mode": "expanded", "truncated": False, "currentProjectRecords": True, "results": [row]}
        reader = NativeMemory("http://127.0.0.1:1111", None, request=lambda _: source)
        permit = reader.lookup
        self.time = 1000
        self.assertEqual(observe(self.store, reader, ref, instance="fixture", generation="v1"), 1)
        self.assertEqual(observe(self.store, reader, ref, instance="fixture", generation="v1"), 1)
        row["sourceBinding"]["digest"] = "b" * 64
        self.assertIsNone(self.store.state_at(ref, 2_000_000_000_000, 1100, permit=permit))
        self.time = 1200
        self.assertEqual(observe(self.store, reader, ref, instance="fixture", generation="v1"), 2)
        history = self.store.timeline(ref, 0, 2_000_000_000_000, 1200, permit=permit)
        self.assertEqual([event["version"] for event in history["events"]], [1, 2])
        self.assertNotIn("binding", str(history))
        source.pop("currentProjectRecords")
        with self.assertRaises(OSError):
            reader.lookup(ref)

    def test_current_http_read_refreshes_a_granted_id_and_fails_closed_after_revocation(self):
        ref = Ref("pilot", "memory", "episode", "mem_http")
        source = {
            "id": ref.id, "project": "pilot", "visibility": "project", "agentId": "owner",
            "agentInstanceId": "native", "binding": "a" * 64, "version": 1,
            "updatedAt": "2025-01-01T10:00:00Z", "recordState": "active",
        }

        class Reader:
            def lookup(self, requested):
                return source.copy() if requested == ref and source else None

        root = Path(self.tmp.name)
        store = Store(root / "http.db")
        token = secrets.token_urlsafe(32)
        registry = root / "registry.json"
        registry.write_text(json.dumps({hashlib.sha256(token.encode()).hexdigest():
                            {"project": "pilot", "objects": [{"source": "memory", "kind": "episode", "id": ref.id}]}}))
        settings = {"project": "pilot", "instance": "owner", "generation": "fixture", "records": {ref}}
        with build_server(store, registry, 0, Reader(), settings) as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}/api/"
            opener = build_opener(ProxyHandler({}))

            def get(mode="state", **parameters):
                url = base + mode + "?" + urlencode({"source": "memory", "kind": "episode", "id": ref.id, **parameters})
                req = Request(url, headers={"Authorization": "Bearer " + token})
                try:
                    response = opener.open(req, timeout=3)
                except HTTPError as error:
                    response = error
                with response:
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    return response.status, json.load(response)

            try:
                status, body = get()
                self.assertEqual(status, 200)
                self.assertEqual(body["fields"]["owner_version"], 1)
                old_knowledge = datetime.fromtimestamp(body["known_at"] / 1000, UTC).isoformat()
                source.update(binding="b" * 64, recordState="active", verificationState="disputed")
                status, body = get()
                self.assertEqual(status, 200)
                self.assertEqual(body["fields"]["verification_state"], "disputed")
                self.assertEqual(body["fields"]["effect_time"], "unknown")
                source.clear()
                self.assertEqual(get(known=old_knowledge)[0], 404)
                self.assertEqual(get()[0], 404)
            finally:
                server.shutdown()
                worker.join()

    def test_history_cursor_skips_hidden_events_without_omitting_visible_rows(self):
        missing = Ref("pilot", "memory", "episode", "ungranted")
        for position in range(1, 8):
            support = (Proof(missing, "observation", 1),) if position % 2 == 0 else ()
            self.add(self.board, self.card, position, position, 10, {"value": position},
                     supports=support)
        rows = []
        cursor = 0
        while cursor is not None:
            page = self.store.timeline(self.card, 0, 10, 10, permit=self.permitted.__contains__,
                                       after=cursor, limit=2)
            rows.extend(item["fields"]["value"] for item in page["events"])
            cursor = page["next"]
        self.assertEqual(rows, [1, 3, 5, 7])

    def test_frozen_goal_discovery_preserves_equal_timestamps(self):
        ids = ["one", "two"]
        rows = {name: {"revision": 1, "at": 1, "project": "pilot", "action": "created",
                       "changes": {"status": {"after": name}}} for name in ("one", "two", "three")}

        def fetch(goal, after, limit, **_):
            if goal == "one" and "three" not in ids:
                ids.append("three")
            return {"generation": "v1", "through": 1, "next_after": None, "records": [rows[goal]] if not after else []}

        self.time = 1001
        self.assertEqual(sync_goal_set(self.store, "pilot", "fixture", ids, fetch), ("one", "two"))
        with self.store._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0], 2)
        sync_goal_set(self.store, "pilot", "fixture", ids, fetch)
        with self.store._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0], 3)

    def test_idle_sources_recover_without_rewriting_history(self):
        hermes = Path(self.tmp.name) / "hermes.db"
        with closing(sqlite3.connect(hermes)) as db, db:
            db.execute("CREATE TABLE native_receipts(seq,project,session,attempt,at,turn,request,status)")
            db.execute("INSERT INTO native_receipts VALUES(1,'pilot','chat','H',0,'turn','r','done')")
        codex_ref = Ref("pilot", "runtime", "attempt", "C")
        hermes_ref = Ref("pilot", "runtime", "attempt", "H")
        self.permitted.update((codex_ref, hermes_ref))

        def goal_page(*args, **kwargs):
            return {"generation": "v1", "through": 1, "current_gap": offline, "next_after": None,
                    "records": [{"revision": 1, "project": "pilot", "at": 0, "action": "created", "changes": {}}]}

        def board_page(**kwargs):
            return {"task_id": "A", "stream": "core", "next_cursor": None,
                    "coverage": {"generation": "one", "storage_generation": "v1", "retained_from": 1},
                    "events": [] if offline else [{"seq": 1, "at": 0}]}

        def receipts(after, **kwargs):
            row = {"receipt_sequence": 1, "bridge_attempt_id": "C", "started_at": 0}
            return None if offline else {"through": 1, "next_after": None, "events": [] if after else [row]}

        for self.time in (10, 15, 20, 30):
            offline = self.time == 20
            sync_goal_set(self.store, "pilot", "server", [self.goal.id], goal_page)
            sync_board(self.store, "pilot", "board", "A", board_page, selected=("core",))
            sync_runtime(self.store, "pilot", "codex", "v1", receipts)
            sync_hermes(self.store, "pilot", "hermes", "v1", hermes if not offline else hermes.with_suffix(".missing"),
                        "chat")

        for ref, name, reason in [(self.goal, "g-abc", "source_gap"), (self.card, "A.core", "source_rewind"),
                                  (codex_ref, "receipts", "receipt_source_unavailable"),
                                  (hermes_ref, "chat", "receipt_source_unavailable")]:
            with self.subTest(source=name):
                self.assertEqual(self.state(ref, 30, 30)["sources"][name], {"last_read": 30, "gap": None})
                self.assertEqual(self.state(ref, 30, 20)["sources"][name], {"last_read": 15, "gap": reason})
                self.assertEqual(self.state(ref, 30, 10)["sources"][name], {"last_read": 10, "gap": None})
        with self.store._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0], 4)

    def test_idle_check_cannot_clear_a_newer_gap_or_pruned_history(self):
        self.add(self.board, self.card, 1, 1, 1, {})
        self.store.note_gap(self.board, "source_gap")
        with self.assertRaises(Conflict):
            self.store.note_read(self.board, 0)
        self.assertEqual(self.state(self.card, 1, 1)["sources"]["A"]["gap"], "source_gap")

        def board_page(**kwargs):
            return {"task_id": "A", "stream": "core", "events": [{"seq": 3, "at": 0}], "next_cursor": None,
                    "coverage": {"generation": "one", "storage_generation": "v1", "retained_from": 3}}

        for self.time in (2, 3):
            sync_board(self.store, "pilot", "board", "A", board_page, selected=("core",))
            self.assertEqual(self.state(self.card, 3, 3)["sources"]["A.core"]["gap"], "history_pruned")

    def test_gap_during_goal_fetch_and_stalled_runtime_never_advance(self):
        def fetch(goal, limit, **kwargs):
            return {"generation": "v1", "through": 1, "current_gap": limit != 1,
                    "records": [], "next_after": None}

        sync_goal_set(self.store, "pilot", "server", [self.goal.id], fetch)
        self.assertEqual(self.store.position(self.kernel), 0)
        with self.assertRaisesRegex(ValueError, "did not advance"):
            sync_runtime(self.store, "pilot", "codex", "v1",
                         lambda **kwargs: {"through": 2, "next_after": 0, "events": []})

    def test_existing_reclaim_returns_card_to_queue_until_next_transition(self):
        # The teams journal stores the release event without a projected status.
        teams = Stream("pilot", "teams", "board", "v1", "A.teams")
        self.add(teams, self.card, 1, 1, 1, {"status": "running", "assignee": "one"}, action="claimed")
        self.add(teams, self.card, 2, 2, 2, {"assignee": None}, action="reclaimed")
        self.add(teams, self.card, 3, 3, 3, {"status": "running", "assignee": "two"}, action="claimed")
        self.add(teams, self.card, 4, 4, 4, {"assignee": None}, action="reclaimed")
        self.add(teams, self.card, 5, 4, 4, {"status": "blocked"}, action="gave_up")
        for t, status in enumerate(("running", "ready", "running", "blocked"), 1):
            self.assertEqual(self.state(self.card, t, 4)["fields"]["status"], status)
        self.assertEqual(self.state(self.card, 2, 2)["provenance"]["status"]["event"], "event-2")
        self.assertEqual(self.store.handoff("pilot", "one", 2, 4, permit=self.permitted.__contains__), [])

    def test_refresh_clock_does_not_scan_prior_observations(self):
        # A re-opened older index must also get the global high-water mark indexes.
        with self.store._connect() as db:
            db.execute("DROP INDEX IF EXISTS source_checks_observed")
            db.execute("DROP INDEX IF EXISTS revisions_known")
            db.executemany("INSERT INTO source_checks(stream,observed) VALUES(?,?)",
                           ((str(i % 5), i) for i in range(5000)))
        reopened = Store(self.store.path, clock=lambda: 0)
        reopened.note_read(self.board, 0)
        with reopened._connect() as db:
            indexes = {row["name"] for row in db.execute("PRAGMA index_list(revisions)")}
            self.assertIn("revisions_known", indexes)
            db.set_progress_handler(lambda: 1, 1000)
            self.assertEqual(db.execute("SELECT MAX(observed) FROM source_checks").fetchone()[0], 4999)
            self.assertEqual(db.execute("SELECT last_read FROM cursors WHERE stream=?", (self.board.key,)).fetchone()[0],
                             4999)
