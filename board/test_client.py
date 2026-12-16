"""Exercise a fresh loopback-only board. Pass the binary via BOARD_BIN, or build debug."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parent
BIN = Path(os.environ.get("BOARD_BIN", ROOT / "target/debug/agent-teams-rust")).resolve()


class CommandLine(unittest.TestCase):
    def test_board_lifecycle(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "fixture"
            subprocess.run([sys.executable, "-IB", str(ROOT / "init.py"), str(folder)], check=True)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                host = "127.0.0.1:" + str(sock.getsockname()[1])
            env = {"TEAMS_PROJECT": "demo", "TEAMS_BIND": host, "TEAMS_DB": str(folder / "board.db"),
                   "TEAMS_PRINCIPALS": str(folder / "principals.json")}

            def call(tool, args, actor="writer", *, expected=0):
                result = subprocess.run(
                    [sys.executable, "-IB", str(ROOT / "client.py"), "--token-file",
                     str(folder / (actor + ".token")), "--url", "http://" + host + "/mcp",
                     tool, json.dumps(args)], capture_output=True, timeout=10, check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                return json.loads(result.stdout)

            process = subprocess.Popen([str(BIN)], env=env)
            try:
                for _ in range(50):
                    if process.poll() is not None:
                        self.fail("Server failed to start")
                    ready = subprocess.run([str(BIN), "probe", host], capture_output=True, timeout=3, check=False)
                    if ready.returncode == 0:
                        break
                    time.sleep(.05)
                self.assertEqual(ready.returncode, 0)
                data = {"request_key": "sample", "title": "Sample", "details": "Check history"}
                task = call("board_create", data)["id"]
                self.assertEqual(call("board_create", data)["id"], task)
                run = call("board_claim", {"task_id": task})["runId"]
                complete = {"task_id": task, "run_id": run, "action": "complete", "summary": "Checked",
                            "memory_id": "mem_example",
                            "goal": {"goal_id": "g-0123456789ab", "criterion_id": "T", "revision": 2}}
                self.assertTrue(call("board_update", complete, "reviewer", expected=1)["isError"])
                self.assertEqual(call("board_update", complete)["status"], "done")
                page = call("board_history", {"task_id": task, "stream": "attempts"})
                links = page["events"][-1]["after"]["references"]
                self.assertEqual(links["agentMemory"], {"project": "demo", "memoryId": "mem_example"})
                self.assertEqual(links["goal"], complete["goal"])
            finally:
                process.terminate()
                process.wait(timeout=5)
            changed = subprocess.run([str(BIN)], env={**env, "TEAMS_PROJECT": "other"},
                                     capture_output=True, timeout=5, check=False)
            self.assertNotEqual(changed.returncode, 0)


if __name__ == "__main__":
    unittest.main()
