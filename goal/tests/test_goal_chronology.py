import hashlib
import secrets
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("chronology_kernel", ROOT / "server.py")
KERNEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(KERNEL)
OWNER_TOKEN = secrets.token_urlsafe(32)
OTHER_TOKEN = secrets.token_urlsafe(32)
VERIFIER_TOKEN = secrets.token_urlsafe(32)


REVIEW_KEY = secrets.token_urlsafe(32)


class GoalChronologyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        KERNEL.DATA = Path(directory.name)
        registry = KERNEL.DATA / "readers.json"
        registry.write_text(json.dumps({
            hashlib.sha256(OWNER_TOKEN.encode()).hexdigest(): {"project": "test", "agent": "writer", "write": True, "export": True},
            hashlib.sha256(OTHER_TOKEN.encode()).hexdigest(): {"project": "other", "agent": "writer", "write": True},
            hashlib.sha256(VERIFIER_TOKEN.encode()).hexdigest(): {"project": "test", "agent": "reviewer", "verify": True, "project_read": True},
        }))
        KERNEL.CHRONOLOGY_AUTH_FILE = str(registry)
        KERNEL.CHRONOLOGY_PROJECT = "test"
        KERNEL.CHRONOLOGY_WRITES = True
        KERNEL.VERIFIER_TOKEN = REVIEW_KEY
        server = KERNEL.ThreadingHTTPServer(("127.0.0.1", 0), KERNEL.Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.endpoint = f"http://127.0.0.1:{server.server_port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path, body=None, token=OWNER_TOKEN, headers=None):
        all_headers = {"Content-Type": "application/json", "X-Agent": "writer"}
        if token:
            all_headers["Authorization"] = "Bearer " + token
        all_headers.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.endpoint + path, data=data, headers=all_headers)
        try:
            response = self.opener.open(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def create(self):
        code, reply = self.request("/v1/goals", {
            "goal": "Synthetic chronology", "agent": "writer", "project": "test",
            "criteria": [{"id": "T", "description": "Fixture", "required": True}],
        })
        self.assertEqual(code, 201)
        self.assertNotIn("_chronology", reply["goal"])
        return f"/v1/goals/{reply['goal']['id']}"

    @staticmethod
    def command(key, revision):
        return {"Idempotency-Key": key, "X-Goal-Revision": str(revision)}

    def test_scoped_revisions_freeze_the_page_and_distinguish_rejected_actions(self):
        path = self.create()
        self.assertEqual(self.request(path + "/revisions", token=None)[0], 404)
        self.assertEqual(self.request(path + "/revisions", token=OTHER_TOKEN)[0], 404)
        self.assertEqual(self.request(path + "/increment", {})[0], 400)
        self.assertEqual(self.request(path + "/revisions")[1]["through"], 1)
        self.assertEqual(self.request(path + "/fail", {"reason": "Synthetic reason"})[0], 200)
        code, page = self.request(path + "/revisions?limit=1")
        self.assertEqual(code, 200)
        self.assertEqual(page["through"], 2)
        self.assertEqual(page["next_after"], 1)
        self.assertEqual(self.request(path + "/fail", {"reason": "Synthetic reason"})[0], 200)
        frozen = self.request(path + f"/revisions?after=1&through=2&generation={page['generation']}")[1]
        self.assertEqual(len(frozen["records"]), 1)
        self.assertEqual(frozen["records"][0]["changes"]["status"]["after"], "BLOCKED")
        self.assertEqual(frozen["records"][0]["reason"], "Synthetic reason")
        self.assertNotIn("_chronology", self.request(path)[1]["goal"])

    def test_old_file_get_is_observation_and_failed_replace_preserves_previous_file(self):
        raw = KERNEL._new_goal({"goal": "Legacy fixture", "project": "test", "agent": "writer"})
        KERNEL._persist(raw)
        original = KERNEL._path(raw["id"]).read_bytes()
        path = f"/v1/goals/{raw['id']}"
        self.assertEqual(self.request(path + "/revisions")[1]["revision"], 0)
        self.assertEqual(KERNEL._path(raw["id"]).read_bytes(), original)
        raw["status"] = "IN_PROGRESS"
        with patch.object(KERNEL.os, "replace", side_effect=OSError("synthetic disk fault")):
            with self.assertRaises(OSError):
                KERNEL._save(raw, action="increment")
        self.assertEqual(KERNEL._path(raw["id"]).read_bytes(), original)
        self.assertEqual(self.request(path + "/fail", {"reason": "Fixture"})[0], 200)
        page = self.request(path + "/revisions")[1]
        self.assertEqual(page["observation"]["action"], "observed")
        self.assertEqual(page["records"][0]["revision"], 1)

    def test_revision_writer_hashes_each_snapshot_once_without_losing_observation(self):
        path = self.create()
        goal_id = path.rsplit("/", 1)[-1]
        initial = self.request(path + "/revisions")[1]
        # A writer outside the chronology did real work without recording a revision.
        stored = KERNEL._load(goal_id)
        stored["status"] = "IN_PROGRESS"
        KERNEL._persist(stored)
        with patch.object(KERNEL, "_domain_digest", wraps=KERNEL._domain_digest) as digest:
            code, _ = self.request(path + "/fail", {"reason": "Fixture"})
        self.assertEqual(code, 200)
        page = self.request(path + "/revisions")[1]
        self.assertNotEqual(page["generation"], initial["generation"])
        self.assertEqual(page["observation"]["state"]["status"], "IN_PROGRESS")
        self.assertEqual(page["records"][-1]["changes"]["status"], {
            "before": "IN_PROGRESS", "after": "BLOCKED",
        })
        self.assertEqual(page["through"], initial["through"] + 1)
        self.assertEqual(digest.call_count, 2)

    def test_revision_writer_does_not_append_on_unchanged_domain(self):
        path = self.create()
        goal_id = path.rsplit("/", 1)[-1]
        old_page = self.request(path + "/revisions")[1]
        stored = KERNEL._load(goal_id)
        KERNEL._save(stored, action="unchanged")
        new_page = self.request(path + "/revisions")[1]
        for field in ("generation", "through", "records"):
            self.assertEqual(new_page[field], old_page[field])
        self.assertEqual(new_page.get("observation"), old_page.get("observation"))

    def test_create_and_import_replay_persisted_receipts(self):
        for route in ["/v1/goals", "/v1/goals/import"]:
            args = {"goal": "Synthetic", "agent": "writer", "project": "test",
                    "criteria": [{"id": "T", "description": "Fixture", "required": True}]}
            headers = self.command("create", 0)
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: self.request(route, args, headers=headers), range(2)))
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0][0], 201)
            id_ = results[0][1]["receipt"]["id"]
            self.assertEqual(json.loads(KERNEL._path(id_).read_text())["_chronology"]["revision"], 1)
            self.assertEqual(self.request(route, {**args, "goal": "Changed"}, headers=headers)[0], 409)
            self.assertEqual(self.request(route, args, token=OTHER_TOKEN, headers=headers)[0], 403)
        self.assertEqual(len(list((KERNEL.DATA / "goals").glob("*.json"))), 2)

    def test_verify_replays_after_terminal_state_and_checks_current_permission(self):
        path = self.create()
        code, reply = self.request(path + "/criteria/T", {"status": "PASS", "evidence": ["fixture"]},
                                   headers=self.command("criterion", 1))
        self.assertEqual(code, 200)
        self.assertEqual(reply["receipt"]["revision"], 2)
        headers = {**self.command("verify", 2), "X-Agent": "reviewer", "X-Verifier-Token": REVIEW_KEY}
        first = self.request(path + "/verify", {"passed": True}, token=VERIFIER_TOKEN, headers=headers)
        self.assertEqual(first[0], 200)
        self.assertEqual(first[1]["receipt"]["status"], "VERIFIED")
        self.assertEqual(self.request(path + "/verify", {"passed": True}, token=VERIFIER_TOKEN, headers=headers), first)
        self.assertEqual(self.request(path + "/verify", {"passed": False}, token=VERIFIER_TOKEN, headers=headers)[0], 409)
        self.assertEqual(
            self.request(path + "/verify", {"passed": True}, token=VERIFIER_TOKEN,
                         headers={**headers, "X-Verifier-Token": "invalid"})[0], 403
        )

    def test_guard_rejection_is_a_revision_and_maintenance_is_technical(self):
        args = {"goal": "Guard fixture", "agent": "writer", "project": "test", "policy": {"max_replans": 1}}
        path = "/v1/goals/" + self.request("/v1/goals", args)[1]["goal"]["id"]
        initial = self.request(path + "/replan", {"reason": "first"}, headers=self.command("first", 1))
        self.assertEqual(initial[1]["receipt"]["revision"], 2)
        headers = self.command("second", 2)
        stopped = self.request(path + "/replan", {"reason": "second"}, headers=headers)
        self.assertEqual(stopped[0], 409)
        self.assertEqual(stopped[1]["receipt"]["result"]["stop"], "REPLAN_LIMIT_EXCEEDED")
        self.assertEqual(stopped[1]["receipt"]["revision"], 3)
        self.assertEqual(self.request(path + "/replan", {"reason": "second"}, headers=headers), stopped)
        updated = self.request(path)[1]["goal"]["updated_at"]
        with patch.object(KERNEL, "_now", return_value=updated + 63):
            for operation in ["archive", "ack"]:
                first = self.request(path + "/revisions/" + operation, {"through": 3})
                self.assertEqual(first[0], 200)
                self.assertEqual(self.request(path + "/revisions/" + operation, {"through": 3}), first)
        self.assertEqual(self.request(path + "/revisions")[1]["through"], 3)
        self.assertEqual(self.request(path)[1]["goal"]["updated_at"], updated)

    def test_writer_rollback_retains_new_goals_and_replayable_receipts(self):
        first = self.create()
        headers = self.command("r-plus-one", 1)
        accepted = self.request(first + "/fail", {"reason": "after backup"}, headers=headers)
        self.assertEqual(accepted[1]["receipt"]["revision"], 2)
        second = self.create()
        before = self.request(first + "/revisions")[1]
        with patch.object(KERNEL, "CHRONOLOGY_WRITES", False):
            self.assertEqual(self.request(first + "/fail", {"reason": "after backup"}, headers=headers), accepted)
            self.assertEqual(self.request(second)[0], 200)
            self.assertEqual(self.request(first + "/revisions")[1], before)
            self.assertEqual(self.request(first + "/fail", {"reason": "new"}, headers=self.command("new", 2))[0], 503)
            self.assertEqual(self.request(first + "/fail", {"reason": "legacy write"})[0], 200)
            self.assertTrue(self.request(first + "/revisions")[1]["current_gap"])
        self.assertEqual(self.request(first + "/fail", {"reason": "new"}, headers=self.command("new", 2))[0], 409)
