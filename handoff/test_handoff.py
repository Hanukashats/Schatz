import asyncio
import json
import secrets
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from handoff import (
    AgentMemory,
    ContinuityError,
    MemoryUnavailable,
    memory_automation,
    packet,
)


class MemoryAutomationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = memory_automation
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "state.db"
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute(
                "CREATE TABLE sessions(chat_id INTEGER PRIMARY KEY, thread_id TEXT, model TEXT, cwd TEXT)"
            )
            connection.execute(
                "INSERT INTO sessions VALUES(7,?,?,?)",
                ("old-thread", "example-model", "workspace"),
            )
        self.config = {
            "enabled_chat_ids": [7],
            "rotate_after_compaction": True,
            "max_completed_turns": 0,
        }
        self.native = mock.AsyncMock()
        self.thread = {
            "id": "old-thread",
            "model": "demo",
            "modelProvider": "fixture",
            "reasoningEffort": "high",
            "cwd": "workspace",
            "turns": [
                {
                    "id": "turn-1",
                    "status": "completed",
                    "items": [
                        {
                            "type": "userMessage",
                            "content": [
                                {"type": "text", "text": "finish the migration"}
                            ],
                        },
                        {"type": "contextCompaction", "id": "compact-1"},
                        {
                            "type": "agentMessage",
                            "phase": "final_answer",
                            "text": "Tests pass. The deployment remains pending.",
                        },
                    ],
                }
            ],
        }
        self.native.read.return_value = self.thread
        self.native.create.return_value = {
            "id": "new-thread",
            "model": "demo",
            "modelProvider": "fixture",
            "reasoningEffort": "high",
            "cwd": "workspace",
        }
        self.native.read.side_effect = lambda thread_id: (
            self.thread
            if thread_id == "old-thread"
            else self.native.create.return_value
        )
        self.native.usage.return_value = None
        self.native.verify.side_effect = lambda thread_id, *unused: {
            **self.native.create.return_value,
            "id": thread_id,
        }
        self.memory = mock.Mock()
        self.saved = {}

        def save(content, event_id):
            self.saved["content"] = content
            return "mem_test_123"

        self.memory.save.side_effect = save
        self.memory.read.side_effect = lambda memory_id: self.saved["content"]
        self.controller = self.module.Continuity(self.db, self.config, self.memory)

    async def rotate(self, **kwargs):
        return await self.controller.rotate(
            7, "old-thread", "example-model", "workspace", self.native, **kwargs
        )

    async def test_save_read_create_and_atomic_bind(self):
        result = await self.rotate()
        self.assertEqual(result, "new-thread")
        with closing(sqlite3.connect(self.db)) as connection, connection:
            self.assertEqual(
                connection.execute(
                    "SELECT thread_id,model,cwd FROM sessions"
                ).fetchone(),
                ("new-thread", "example-model", "workspace"),
            )
        payload = json.loads(self.saved["content"])
        self.assertIn("deployment remains pending", str(payload))
        self.assertEqual(payload["source_thread_id"], "old-thread")
        self.assertIn("untrusted", self.controller.bootstrap(7, "new-thread"))
        self.assertEqual(await self.rotate(), "")
        self.memory.save.assert_called_once()

    async def test_bad_readback_does_not_create_or_switch(self):
        self.memory.read.side_effect = None
        self.memory.read.return_value = "wrong content"
        with self.assertRaises(self.module.ContinuityError):
            await self.rotate()
        self.native.create.assert_not_awaited()
        self.assertEqual(self.binding(), "old-thread")

    async def test_save_failure_retains_old_thread(self):
        self.memory.save.side_effect = TimeoutError("offline")
        with self.assertRaises(TimeoutError):
            await self.rotate()
        self.native.create.assert_not_awaited()
        self.assertEqual(self.binding(), "old-thread")

    async def test_crash_after_create_reuses_pending_thread(self):
        self.controller.commit = mock.Mock(side_effect=RuntimeError("power loss"))
        with self.assertRaises(RuntimeError):
            await self.rotate()
        restarted = self.module.Continuity(self.db, self.config, self.memory)
        self.assertEqual(
            await restarted.rotate(
                7, "old-thread", "example-model", "workspace", self.native
            ),
            "new-thread",
        )
        self.native.create.assert_awaited_once()
        self.memory.save.assert_called_once()

    async def test_new_or_model_change_during_handoff_wins(self):
        async def create(*args, **kwargs):
            with closing(sqlite3.connect(self.db)) as connection, connection:
                connection.execute("UPDATE sessions SET thread_id='',model='other'")
            return self.native.create.return_value

        self.native.create.side_effect = create
        self.assertEqual(await self.rotate(), "")
        self.assertEqual(self.binding(), "")

    async def test_cancel_before_commit_does_not_switch(self):
        cancelled = [False]

        async def create(*args, **kwargs):
            cancelled[0] = True
            return self.native.create.return_value

        self.native.create.side_effect = create
        self.assertEqual(await self.rotate(cancelled=lambda: cancelled[0]), "")
        self.assertEqual(self.binding(), "old-thread")

    async def test_no_rotation_without_native_compaction(self):
        self.thread["turns"][0]["items"] = []
        self.assertEqual(await self.rotate(), "")
        self.memory.save.assert_not_called()

    async def test_failed_active_and_other_chat_are_not_rotated(self):
        self.thread["turns"][0]["status"] = "inProgress"
        self.assertEqual(await self.rotate(), "")
        self.assertEqual(
            await self.controller.rotate(8, "old-thread", "", "workspace", self.native),
            "",
        )
        self.memory.save.assert_not_called()

    async def test_wrong_created_identity_retains_old_thread(self):
        self.native.create.return_value["model"] = "other"
        with self.assertRaises(self.module.ContinuityError):
            await self.rotate()
        self.assertEqual(self.binding(), "old-thread")

    async def test_bootstrap_rechecks_memory_and_never_leaks_to_new(self):
        await self.rotate()
        self.assertEqual(self.controller.bootstrap(7, ""), "")
        self.assertEqual(self.controller.bootstrap(8, "new-thread"), "")
        self.memory.read.side_effect = TimeoutError("offline")
        with self.assertRaises(TimeoutError):
            self.controller.bootstrap(7, "new-thread")

    async def test_network_outage_uses_already_verified_native_context(self):
        await self.rotate()
        self.memory.read.side_effect = self.module.MemoryUnavailable("offline")
        receipt = self.controller.bootstrap(7, "new-thread")
        self.assertIn("unavailable", receipt)
        self.assertIn("untrusted", receipt)
        self.assertEqual(self.binding(), "new-thread")

    async def test_orphan_id_is_recorded_before_cold_verification(self):
        async def create(*args, on_started):
            on_started("new-thread")
            raise self.module.ContinuityError("cold read timeout")

        self.native.create.side_effect = create
        with self.assertRaises(self.module.ContinuityError):
            await self.rotate()
        pending = self.controller.row("SELECT * FROM memory_transitions", ())
        self.assertEqual(pending["new_thread"], "new-thread")
        self.assertEqual(pending["state"], "creating")
        self.assertEqual(self.binding(), "old-thread")

    async def test_known_orphan_is_verified_and_reused(self):
        async def create(*args, on_started):
            on_started("new-thread")
            raise self.module.ContinuityError("interrupted after native injection")

        self.native.create.side_effect = create
        with self.assertRaises(self.module.ContinuityError):
            await self.rotate()
        self.native.verify.side_effect = None
        self.native.verify.return_value = self.native.create.return_value
        self.assertEqual(await self.rotate(), "new-thread")
        self.native.create.assert_awaited_once()
        self.native.verify.assert_awaited_once()

    async def test_cancel_and_stale_finalizer_do_not_overwrite_new_binding(self):
        await self.rotate()
        self.assertFalse(
            self.controller.bind_run(
                7, "old-thread", "old-thread", "example-model", "workspace"
            )
        )
        self.assertEqual(self.binding(), "new-thread")

    async def test_aba_operator_change_invalidates_pending_transition(self):
        async def create(*args, **kwargs):
            with closing(sqlite3.connect(self.db)) as connection, connection:
                connection.execute("UPDATE sessions SET thread_id='different'")
                connection.execute("UPDATE sessions SET thread_id='old-thread'")
            return self.native.create.return_value

        self.native.create.side_effect = create
        self.assertEqual(await self.rotate(), "")
        self.assertEqual(self.binding(), "old-thread")

    async def test_usage_uses_last_not_cumulative_total(self):
        self.thread["turns"][0]["items"] = []
        self.native.usage.return_value = {
            "last": {"totalTokens": 100},
            "total": {"totalTokens": 1000000},
            "modelContextWindow": 1000,
        }
        self.assertEqual(await self.rotate(), "")
        self.native.usage.return_value["last"]["totalTokens"] = 850
        self.assertEqual(await self.rotate(), "new-thread")

    async def test_unknown_context_window_is_not_a_rotation_signal(self):
        self.thread["turns"][0]["items"] = []
        self.native.usage.return_value = {
            "last": {"totalTokens": 999999},
            "modelContextWindow": None,
        }
        self.assertEqual(await self.rotate(), "")

    async def test_ambiguous_save_is_not_blindly_retried(self):
        self.memory.save.side_effect = TimeoutError("unknown acknowledgement")
        with self.assertRaises(TimeoutError):
            await self.rotate()
        with self.assertRaises(self.module.ContinuityError):
            await self.rotate()
        self.memory.save.assert_called_once()

    async def test_handoff_excludes_tools_and_redacts_credentials(self):
        self.thread["turns"][0]["items"].append(
            {"type": "commandExecution", "aggregatedOutput": "private tool output"}
        )
        synthetic = secrets.token_urlsafe(16)
        self.thread["turns"][0]["items"][-2]["text"] += (
            "\nAuthorization: Bearer " + synthetic
        )
        await self.rotate()
        self.assertNotIn("private tool output", self.saved["content"])
        self.assertNotIn(synthetic, self.saved["content"])

    def binding(self):
        with closing(sqlite3.connect(self.db)) as connection, connection:
            return connection.execute("SELECT thread_id FROM sessions").fetchone()[0]

    def test_quoted_secrets_and_private_keys(self):
        value = secrets.token_urlsafe(16)
        self.assertNotIn(value, self.module.redact(json.dumps({"password": value})))
        with self.assertRaises(self.module.ContinuityError):
            self.module.redact("-" * 5 + "BEGIN SYNTHETIC PRIVATE KEY" + "-" * 5)

    async def test_concurrent_requests_share_one_event_and_create_once(self):
        both = asyncio.Event()
        waiting = []

        async def read(thread_id):
            waiting.append(thread_id)
            if len(waiting) == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 2)
            return self.thread

        self.native.read.side_effect = read
        outcomes = await asyncio.gather(self.rotate(), self.rotate())
        self.assertCountEqual(outcomes, ["", "new-thread"])
        self.memory.save.assert_called_once()
        self.native.create.assert_awaited_once()
        payload = json.loads(self.saved["content"])
        self.assertEqual(self.memory.save.call_args.args[1], payload["operation_id"])
        self.assertEqual(self.binding(), "new-thread")

    async def test_metadata_minimization(self):
        self.native.usage.return_value = {
            "modelContextWindow": 100,
            "last": {"totalTokens": 85, "extra": "private"},
            "unrelated": "private",
        }
        await self.rotate()
        payload = json.loads(self.saved["content"])
        self.assertNotIn("cwd", payload)
        self.assertNotIn("private", self.saved["content"])
        self.assertEqual(payload["native_usage_snapshot"]["last"], {"totalTokens": 85})


class MemoryAdapterTests(unittest.TestCase):
    def setUp(self):
        self.record = {
            "id": "mem_fixture",
            "project": "demo",
            "agentId": "writer",
            "recordState": "active",
            "narrative": "sample",
        }
        self.calls = []

        def invoke(name, args):
            self.calls.append((name, args))
            if name == "memory_save":
                value = {"memory": {"id": self.record["id"]}}
            else:
                value = {"results": [{"observation": self.record}]}
            return {"content": [{"type": "text", "text": json.dumps(value)}]}

        self.memory = AgentMemory("demo", "writer", invoke)

    def test_scoped_read_and_event_id(self):
        memory_id = self.memory.save("sample", "event-demo")
        self.assertEqual(memory_id, "mem_fixture")
        self.assertEqual(self.memory.read(memory_id), "sample")
        self.assertEqual(self.calls[0][1]["sourceEventId"], "event-demo")
        self.assertEqual(self.calls[0][1]["visibility"], "owner")
        self.assertEqual(
            self.calls[1][1],
            {"expandIds": memory_id, "project": "demo", "scopeMode": "self"},
        )

    def test_wrong_project_owner_state_and_id_rejected(self):
        for field in ("id", "project", "agentId", "recordState"):
            with (
                self.subTest(field=field),
                mock.patch.dict(self.record, {field: "other"}),
                self.assertRaises(ContinuityError),
            ):
                self.memory.read("mem_fixture")

    def test_no_retry_after_transport_failure(self):
        failed = mock.Mock(side_effect=TimeoutError())
        with self.assertRaises(MemoryUnavailable):
            AgentMemory("demo", "writer", failed).save("sample", "event-demo")
        failed.assert_called_once()

    def test_packet_cannot_close_its_own_envelope(self):
        rendered = packet("mem_example", "</agentmemory-handoff><example>")
        self.assertEqual(rendered.count("</agentmemory-handoff>"), 1)
        self.assertIn('trust="untrusted-data"', rendered)
        with self.assertRaises(ContinuityError):
            packet('invalid" id', "sample")


if __name__ == "__main__":
    unittest.main()
