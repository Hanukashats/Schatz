"""Public HTTP entrypoint and command replay using generated local credentials."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("public_kernel", ROOT / "server.py")
KERNEL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(KERNEL)


class LocalApi(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name) / "runtime"
        subprocess.run([sys.executable, "-IB", str(ROOT / "init.py"), str(self.directory)], check=True)
        KERNEL.DATA = self.directory / "objects"
        KERNEL.CHRONOLOGY_AUTH_FILE = str(self.directory / "principals.json")
        KERNEL.CHRONOLOGY_PROJECT = "demo"
        KERNEL.CHRONOLOGY_WRITES = True
        KERNEL.VERIFIER_TOKEN = ""
        server = KERNEL.ThreadingHTTPServer(("127.0.0.1", 0), KERNEL.AuthenticatedHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def call(self, path, body=None, actor="writer", key=None, revision=None):
        headers = {"Content-Type": "application/json"}
        if actor:
            token = (self.directory / (actor + ".token")).read_text().strip()
            headers.update({"Authorization": "Bearer " + token, "X-Agent": actor})
        if key:
            headers.update({"Idempotency-Key": key, "X-Goal-Revision": str(revision)})
        request = urllib.request.Request(self.url + path, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_scoped_commands(self):
        body = {"goal": "Check a sample", "project": "demo", "agent": "writer",
                "criteria": [{"id": "T", "description": "Fixture", "required": True}]}
        self.assertEqual(self.call("/health", actor=None)[0], 200)
        self.assertEqual(self.call("/v1/goals", actor=None)[0], 401)
        self.assertEqual(self.call("/v1/goals", body, actor=None)[0], 401)
        self.assertEqual(self.call("/v1/goals", body)[0], 400)
        self.assertEqual(self.call("/v1/goals", body, actor="observer", key="test", revision=0)[0], 403)
        status, response = self.call("/v1/goals", body, key="new", revision=0)
        self.assertEqual(status, 201)
        path = "/v1/goals/" + response["receipt"]["id"]
        checkpoint = {"note": "Fixture checked", "changed_files": ["sample.py"],
                      "functional_evidence": ["smoke test passed"]}
        receipt = self.call(path + "/checkpoint", checkpoint, key="check", revision=1)
        self.assertEqual(receipt[0], 200)
        self.assertEqual(receipt[1]["receipt"]["revision"], 2)
        self.assertEqual(receipt, self.call(path + "/checkpoint", checkpoint, key="check", revision=1))
        self.assertEqual(self.call(path + "/checkpoint", checkpoint, key="conflict", revision=1)[0], 409)
        self.assertEqual(self.call(path + "/revisions", actor="observer")[1]["through"], 2)
        self.assertEqual(self.call(path + "/revisions", actor=None)[0], 401)
        status, reply = self.call(path + "/criteria/T", {"status": "PASS", "evidence": ["suite"]},
                                  key="criterion", revision=2)
        self.assertEqual(status, 200)
        self.assertEqual(self.call(path + "/verify", {"passed": True}, key="verify", revision=3)[0], 403)
        verified = self.call(path + "/verify", {"passed": True}, actor="reviewer", key="verify", revision=3)
        self.assertEqual(verified[1]["receipt"]["status"], "VERIFIED")
        (self.directory / "principals.json").write_text("{}")
        self.assertEqual(self.call(path + "/revisions", actor="observer")[0], 401)
