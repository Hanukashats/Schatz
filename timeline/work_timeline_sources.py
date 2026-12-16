"""Adapters for the owner's existing paginated read contracts."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from work_timeline_store import Record, Ref, Stream


def millis(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(value * 1000)
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Source time has no offset")
    return round(parsed.timestamp() * 1000)


def goal_records(project, goal_id, page):
    ref = Ref(project, "goal", "goal", goal_id)
    for row in page["records"]:
        if row["project"] != project:
            raise ValueError("GOAL revision crossed the project boundary")
        revision = row["revision"]
        fields = {name: change["after"] for name, change in row["changes"].items()}
        if row.get("actor"):
            fields["decision_actor"] = row["actor"]
        if "status" in fields or row.get("reason"):
            fields["decision_reason"] = row.get("reason")
        yield Record(ref, f"revision-{revision}", 1, revision, millis(row["at"]), row["action"], fields)


def sync_goal_set(store, project, instance, ids, fetch):
    """Freeze discovery for this pass and page each goal on its own revision."""
    snapshot = tuple(dict.fromkeys(ids))
    for goal_id in snapshot:
        page = fetch(goal_id, after=0, limit=1)
        if not page.get("generation"):
            continue
        stream = Stream(project, "goal", instance, page["generation"], goal_id)
        position = store.position(stream)
        through = page["through"]
        if through < position or page.get("current_gap"):
            store.note_gap(stream, "source_gap")
            continue
        if position == through:
            store.note_read(stream, through)
        while position < through:
            page = fetch(goal_id, after=position, through=through, generation=stream.generation, limit=20)
            if page.get("generation") != stream.generation or page.get("through") != through:
                raise ValueError("GOAL head changed during a frozen page")
            if page.get("current_gap"):
                store.note_gap(stream, "source_gap")
                break
            end = page["next_after"] if page["next_after"] is not None else through
            if not position < end <= through:
                raise ValueError("GOAL cursor did not advance")
            store.accept(stream, position, end, list(goal_records(project, goal_id, page)))
            position = end
    return snapshot


def board_records(project, task_id, page, snapshots=None):
    ref = Ref(project, "teams", "card", task_id)
    if page["task_id"] != task_id:
        raise ValueError("Board page crossed a card boundary")
    for row in page["events"]:
        seq = row["seq"]
        fields, links = {}, []
        snapshot = (snapshots or {}).get(seq)
        if snapshot and snapshot["task_id"] == task_id and snapshot["resolved_seq"] == seq:
            for name, value in snapshot["fields"].items():
                if value["quality"] == "known":
                    field_value = value["value"]
                    if name == "teams.active_or_last_attempt" and isinstance(field_value, dict):
                        field_value = {key: item for key, item in field_value.items() if key != "references"}
                    fields[name] = field_value
            fields["existence"] = snapshot["existence"]
            if "core.assignee" in fields:
                fields["assignee"] = fields["core.assignee"]
        if row.get("actor"):
            fields["actor"] = row["actor"]
        if row.get("kind") == "deleted":
            fields["existence"] = "absent"
        if row.get("payload_quality"):
            fields["payload_quality"] = row["payload_quality"]
        if page.get("stream") == "changes" and row.get("field") in {"lease_until", "state_override"}:
            fields["teams." + row["field"]] = row.get("after")
        if page.get("stream") == "teams":
            recorded_status = {"claimed": "running", "promoted": "ready", "completed": "done",
                               "blocked": "blocked", "gave_up": "blocked", "block_loop_detected": "triage"}
            if row.get("kind") in recorded_status:
                fields["status"] = recorded_status[row["kind"]]
            if row.get("kind") == "claimed" and row.get("actor"):
                fields["assignee"] = row["actor"]
            if row.get("kind") in {"completed", "blocked", "reclaimed", "gave_up", "block_loop_detected"}:
                fields["assignee"] = None
        attempt = row.get("after")
        if row.get("field") == "attempt" and isinstance(attempt, dict):
            fields["attempt"] = {name: attempt.get(name) for name in
                                 ("run_id", "owner", "status", "outcome")}
            references = attempt.get("references") or {}
            goal = references.get("goal") or {}
            memory = references.get("agentMemory") or {}
            if goal.get("goal_id"):
                links.append(Ref(project, "goal", "goal", goal["goal_id"]))
            if memory.get("project") == project and memory.get("sessionId"):
                links.append(Ref(project, "memory", "session", memory["sessionId"]))
            if memory.get("project") == project and memory.get("memoryId"):
                links.append(Ref(project, "memory", "episode", memory["memoryId"]))
            git = references.get("git")
            if isinstance(git, dict) and re.fullmatch(r"[a-f0-9]{40}", str(git.get("sha", ""))):
                links.append(Ref(project, "git", "commit", git["sha"]))
        yield Record(ref, f"event-{seq}", 1, seq,
                     row["at_ms"] if "at_ms" in row else millis(row.get("at")),
                     row.get("kind", "observed"), fields, tuple(links))


def runtime_records(project, page):
    for row in page["events"]:
        seq = row["receipt_sequence"]
        ref = Ref(project, "runtime", "attempt", row["bridge_attempt_id"])
        fields = {name: row[name] for name in (
            "agent", "framework", "request_id", "session_id", "native_turn_id", "status", "model",
            "reported_model", "started_at", "process_started_at", "finished_at",
        ) if name in row}
        links = (Ref(project, "goal", "goal", row["goal_id"]),) if row.get("goal_id") else ()
        yield Record(ref, f"receipt-{seq}", 1, seq,
                     millis(row.get("finished_at") or row.get("process_started_at") or row["started_at"]),
                     "receipt", fields, links)


def sync_board(store, project, instance, task, fetch, selected=("core", "teams", "attempts", "changes", "comments"),
               *, snapshot=None, restored_generation=None):
    for kind in selected:
        cursor = None
        generation = None
        previous = 0
        advanced = False
        while True:
            page = fetch(task_id=task, stream=kind, cursor=cursor, limit=30)
            coverage = page["coverage"]
            current = (coverage["generation"], coverage["storage_generation"])
            if generation is not None and generation != current:
                raise ValueError("Board generation changed during pagination")
            generation = current
            storage = restored_generation or current[1]
            stream = Stream(project, "teams", instance, storage, f"{task}.{kind}")
            snapshots = {}
            saved = store.position(stream)
            if snapshot and kind == "core" and not coverage.get("removal_only"):
                for event in page["events"]:
                    seq = event["seq"]
                    if seq <= saved:
                        continue
                    state = snapshot(task_id=task, at={"seq": seq})
                    if state["coverage"]["storage_generation"] != current[1]:
                        raise ValueError("Board snapshot generation changed")
                    snapshots[seq] = state
            rows = list(board_records(project, task, page, snapshots))
            if rows:
                last = rows[-1].position
                if last <= previous:
                    raise ValueError("Board cursor did not advance")
                if last > saved:
                    store.accept(stream, saved, last, [row for row in rows if row.position > saved])
                    advanced = True
                previous = last
            cursor = page["next_cursor"]
            if not cursor:
                if previous < store.position(stream):
                    store.note_gap(stream, "source_rewind")
                elif kind == "core" and coverage["retained_from"] > 1:
                    store.note_gap(stream, "history_pruned")
                elif not advanced:
                    store.note_read(stream, previous)
                break


def sync_runtime(store, project, instance, generation, receipt_page):
    stream = Stream(project, "runtime", instance, generation, "receipts")
    position = store.position(stream)
    through = None
    while True:
        page = receipt_page(after=position, through=through, limit=30)
        if page is None:
            store.note_gap(stream, "receipt_source_unavailable")
            return
        if through is not None and page["through"] != through:
            raise ValueError("Runtime head changed during pagination")
        through = page["through"]
        end = page["next_after"] if page["next_after"] is not None else through
        if page["next_after"] is None and end == position and not page["events"]:
            store.note_read(stream, position)
            return
        if not position < end <= through:
            raise ValueError("Runtime cursor did not advance")
        store.accept(stream, position, end, list(runtime_records(project, page)))
        if page["next_after"] is None:
            return
        position = end


def sync_hermes(store, project, instance, generation, database, session):
    source = Stream(project, "runtime", instance, generation, session)
    position = store.position(source)
    try:
        db_uri = Path(database).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(db_uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            through = db.execute(
                "SELECT COALESCE(MAX(seq),0) FROM native_receipts WHERE project=? AND session=?", (project, session),
            ).fetchone()[0]
            if through < position:
                store.note_gap(source, "source_rewind")
                return
            if position == through:
                store.note_read(source, through)
            while position < through:
                rows = db.execute(
                    "SELECT * FROM native_receipts WHERE project=? AND session=? AND seq>? AND seq<=? "
                    "ORDER BY seq LIMIT 30", (project, session, position, through),
                ).fetchall()
                if not rows:
                    raise ValueError("Hermes receipt interval is incomplete")
                records = []
                for row in rows:
                    ref = Ref(project, "runtime", "attempt", row["attempt"])
                    records.append(Record(
                        ref, f"receipt-{row['seq']}", 1, row["seq"], millis(row["at"]), "receipt",
                        {"agent": "hermes", "framework": "Hermes", "session_id": row["session"],
                         "native_turn_id": row["turn"], "request_id": row["request"], "status": row["status"]},
                    ))
                end = rows[-1]["seq"]
                store.accept(source, position, end, records)
                position = end
    except sqlite3.Error:
        store.note_gap(source, "receipt_source_unavailable")


def memory_record(project, event):
    """Accept only a versioned projection from a source owner."""
    ref = Ref(project, "memory", event["kind"], event["id"])
    fields = {name: event[name] for name in ("verification_state", "record_state", "native_session_id")
              if name in event}
    action = "retracted" if event.get("record_state") in {"retracted", "deleted"} else "observed"
    return Record(ref, event["id"], event["version"], event["position"], millis(event.get("effective_at")),
                  action, fields)
