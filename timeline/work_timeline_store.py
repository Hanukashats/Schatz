"""Private revision index for the board, GOAL, runtime receipts and memory."""

import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z")


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_encoded(value).encode("utf-8")).hexdigest()


def _id(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid timeline identifier")


@dataclass(frozen=True)
class Ref:
    project: str
    source: str
    kind: str
    id: str

    def __post_init__(self):
        for value in (self.project, self.source, self.kind, self.id):
            _id(value)


@dataclass(frozen=True)
class Stream:
    project: str
    source: str
    instance: str
    generation: str
    name: str

    def __post_init__(self):
        for value in asdict(self).values():
            _id(value)

    @property
    def key(self):
        return _encoded(asdict(self))


@dataclass(frozen=True)
class Proof:
    ref: Ref
    event: str
    version: int

    def __post_init__(self):
        _id(self.event)
        if type(self.version) is not int or self.version < 1:
            raise ValueError("Invalid evidence version")


@dataclass(frozen=True)
class Record:
    ref: Ref
    event: str
    version: int
    position: int
    effective_at: int | None
    action: str
    fields: dict = field(default_factory=dict)
    links: tuple[Ref, ...] = ()
    supports: tuple[Proof, ...] = ()

    def __post_init__(self):
        _id(self.event)
        _id(self.action)
        if type(self.version) is not int or self.version < 1 or type(self.position) is not int or self.position < 1:
            raise ValueError("Invalid source revision or position")
        if self.effective_at is not None and type(self.effective_at) is not int:
            raise ValueError("Effective time must be UTC milliseconds")
        if not isinstance(self.fields, dict) or len(self.fields) > 40 or len(self.links) + len(self.supports) > 20:
            raise ValueError("Invalid timeline projection")
        if any(ref.project != self.ref.project for ref in (*self.links, *(proof.ref for proof in self.supports))):
            raise ValueError("Timeline links must be resolved within the selected project")
        if len(_encoded(asdict(self)).encode("utf-8")) > 16_000:
            raise ValueError("Timeline record is too large")


class Conflict(ValueError):
    """A source position or immutable record cannot advance."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS cursors(
    stream TEXT PRIMARY KEY, position INTEGER NOT NULL,
    last_read INTEGER, gap TEXT
);
CREATE TABLE IF NOT EXISTS deliveries(
    stream TEXT, start INTEGER, end INTEGER, digest TEXT, received INTEGER,
    PRIMARY KEY(stream,start,end)
);
CREATE TABLE IF NOT EXISTS snapshot_deliveries(
    stream TEXT, start INTEGER, end INTEGER, digest TEXT, received INTEGER,
    PRIMARY KEY(stream,start,end)
);
CREATE TABLE IF NOT EXISTS revisions(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL,
    project TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL,
    event TEXT NOT NULL, version INTEGER NOT NULL, position INTEGER NOT NULL,
    effective INTEGER, known INTEGER NOT NULL, payload TEXT NOT NULL,
    UNIQUE(stream,event,version)
);
CREATE INDEX IF NOT EXISTS revisions_known ON revisions(known);
CREATE INDEX IF NOT EXISTS revisions_object ON revisions(project,source,kind,object_id,known);
CREATE INDEX IF NOT EXISTS revisions_position ON revisions(stream,position);
CREATE INDEX IF NOT EXISTS revisions_history ON revisions(project,source,kind,object_id,seq);
CREATE INDEX IF NOT EXISTS revisions_deleted_cards ON revisions(project,source,kind,object_id)
    WHERE json_extract(payload,'$.action')='deleted';
CREATE TABLE IF NOT EXISTS withdrawals(
    project TEXT, source TEXT, kind TEXT, object_id TEXT, known INTEGER,
    PRIMARY KEY(project,source,kind,object_id)
);
CREATE TABLE IF NOT EXISTS source_checks(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL, observed INTEGER NOT NULL, gap TEXT
);
CREATE INDEX IF NOT EXISTS source_checks_observed ON source_checks(observed);
CREATE INDEX IF NOT EXISTS source_checks_time ON source_checks(stream,observed,seq);
CREATE TABLE IF NOT EXISTS memory_probe_key(
    id INTEGER PRIMARY KEY CHECK(id=1), key BLOB NOT NULL
);
INSERT OR IGNORE INTO memory_probe_key VALUES(1,randomblob(32));
CREATE TABLE IF NOT EXISTS memory_probes(
    stream TEXT, event TEXT, signature TEXT NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY(stream,event)
);
CREATE TABLE IF NOT EXISTS memory_identities(
    project TEXT, object_id TEXT, owner TEXT, instance TEXT,
    PRIMARY KEY(project,object_id)
);
CREATE TABLE IF NOT EXISTS memory_successions(
    project TEXT, predecessor TEXT, successor TEXT, observed INTEGER,
    PRIMARY KEY(project,predecessor,successor)
);
"""


class Store:
    def __init__(self, path, *, clock=lambda: time.time_ns() // 1_000_000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
                raise ValueError("Timeline database must be private")
        else:
            os.close(fd)
        self.clock = clock
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def position(self, stream):
        with self._connect() as db:
            row = db.execute("SELECT position FROM cursors WHERE stream=?", (stream.key,)).fetchone()
        return row[0] if row else 0

    def observe_memory(self, stream, ref, source_record, fields, effective_at, *, previous_time_known):
        if (ref.project, ref.source) != (stream.project, stream.source) or ref.source != "memory":
            raise ValueError("Invalid memory observation scope")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key = db.execute("SELECT key FROM memory_probe_key WHERE id=1").fetchone()[0]
            signature = hmac.new(key, _encoded(source_record).encode("utf-8"), hashlib.sha256).hexdigest()
            prior = db.execute(
                "SELECT p.version,p.signature,r.effective FROM memory_probes p JOIN revisions r "
                "ON r.stream=p.stream AND r.event=p.event AND r.version=p.version "
                "WHERE p.stream=? AND p.event=?", (stream.key, ref.id),
            ).fetchone()
            latest = db.execute("SELECT position FROM cursors WHERE stream=?", (stream.key,)).fetchone()
            position = (latest[0] if latest else 0) + 1
            known = max(self.clock(), db.execute("SELECT COALESCE(MAX(observed),0) FROM source_checks").fetchone()[0])
            if prior and hmac.compare_digest(prior["signature"], signature):
                db.execute("UPDATE cursors SET last_read=?,gap=NULL WHERE stream=?", (known, stream.key))
                db.execute("INSERT INTO source_checks(stream,observed,gap) VALUES(?,?,NULL)", (stream.key, known))
                return prior["version"]
            version = prior["version"] + 1 if prior else 1
            owner_time = effective_at is not None and (not prior or previous_time_known
                         and (prior["effective"] is None or effective_at > prior["effective"]))
            at = effective_at if owner_time else None
            record = Record(ref, ref.id, version, position, at, "observed",
                            {**fields, "effect_time": "owner_reported" if owner_time else "unknown"})
            self._accept_revision(db, stream, record, _encoded(asdict(record)), known)
            if ref.kind == "episode":
                identity = (source_record.get("agentId"), source_record.get("agentInstanceId"))
                if all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in identity):
                    db.execute("INSERT OR IGNORE INTO memory_identities VALUES(?,?,?,?)", (ref.project, ref.id, *identity))
                predecessors = source_record.get("supersedes")
                if isinstance(predecessors, list) and len(predecessors) <= 100:
                    for predecessor in predecessors:
                        if isinstance(predecessor, str) and IDENTIFIER.fullmatch(predecessor) and predecessor != ref.id:
                            db.execute("INSERT OR IGNORE INTO memory_successions VALUES(?,?,?,?)",
                                       (ref.project, predecessor, ref.id, known))
            session = fields.get("native_session_id")
            if isinstance(session, str) and IDENTIFIER.fullmatch(session):
                summary = Record(
                    Ref(ref.project, "memory", "session", session), "session-reference", version,
                    position, at, "observed", {"coverage": "linked_record"},
                    supports=(Proof(ref, ref.id, version),),
                )
                self._accept_revision(db, stream, summary, _encoded(asdict(summary)), known)
            db.execute(
                "INSERT INTO memory_probes VALUES(?,?,?,?) ON CONFLICT(stream,event) DO UPDATE SET "
                "signature=excluded.signature,version=excluded.version", (stream.key, ref.id, signature, version),
            )
            db.execute(
                "INSERT INTO cursors VALUES(?,?,?,NULL) ON CONFLICT(stream) DO UPDATE SET "
                "position=excluded.position,last_read=excluded.last_read,gap=NULL", (stream.key, position, known),
            )
            db.execute("INSERT INTO deliveries VALUES(?,?,?,?,?)", (stream.key, position - 1, position, signature, known))
            db.execute("INSERT INTO source_checks(stream,observed,gap) VALUES(?,?,NULL)", (stream.key, known))
            return version

    @staticmethod
    def _matches_memory(db, ref, source_record):
        row = db.execute(
            "SELECT p.signature,k.key FROM memory_probes p JOIN revisions r "
            "ON r.stream=p.stream AND r.event=p.event AND r.version=p.version "
            "JOIN memory_probe_key k ON k.id=1 "
            "WHERE r.project=? AND r.source=? AND r.kind=? AND r.object_id=? "
            "ORDER BY r.known DESC,r.seq DESC LIMIT 1",
            (ref.project, ref.source, ref.kind, ref.id),
        ).fetchone()
        return bool(row and hmac.compare_digest(
            row["signature"], hmac.new(row["key"], _encoded(source_record).encode("utf-8"), hashlib.sha256).hexdigest(),
        ))

    def accept(self, stream, after, through, records, *, historical=False, fault=None):
        """Commit a live page with its cursor or a historical page with its own receipt."""
        if type(after) is not int or type(through) is not int or not 0 <= after <= through:
            raise ValueError("Invalid source positions")
        if len(records) > 200 or any(
            (row.ref.project, row.ref.source) != (stream.project, stream.source)
            or not after < row.position <= through
            for row in records
        ):
            raise ValueError("Page falls outside its declared source interval")
        payloads = [asdict(row) for row in records]
        signature = _digest(payloads)
        receipts = "snapshot_deliveries" if historical else "deliveries"
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                f"SELECT digest,received FROM {receipts} WHERE stream=? AND start=? AND end=?",
                (stream.key, after, through),
            ).fetchone()
            if previous:
                if previous["digest"] != signature:
                    raise Conflict("Source page differs from the accepted page")
                return {"position": through, "received": previous["received"], "replayed": True}
            current = db.execute("SELECT position FROM cursors WHERE stream=?", (stream.key,)).fetchone()
            position = current[0] if current else 0
            if not historical and not after <= position <= through:
                raise Conflict("Source page does not follow the saved position")
            known = max(self.clock(), db.execute(
                "SELECT MAX(COALESCE((SELECT MAX(known) FROM revisions),0),"
                "COALESCE((SELECT MAX(observed) FROM source_checks),0))"
            ).fetchone()[0])
            for row, payload in zip(records, payloads, strict=True):
                if not historical and row.position <= position and not db.execute(
                    "SELECT 1 FROM revisions WHERE stream=? AND event=? AND version=? AND payload=?",
                    (stream.key, row.event, row.version, _encoded(payload)),
                ).fetchone():
                    raise Conflict("Overlapping source interval changed")
                self._accept_revision(db, stream, row, _encoded(payload), known, historical=historical)
            if fault:
                fault()
            if not historical:
                db.execute(
                    "INSERT INTO cursors VALUES(?,?,?,NULL) ON CONFLICT(stream) DO UPDATE SET "
                    "position=excluded.position,last_read=excluded.last_read,gap=NULL",
                    (stream.key, through, known),
                )
                db.execute("INSERT INTO source_checks(stream,observed,gap) VALUES(?,?,NULL)", (stream.key, known))
            db.execute(f"INSERT INTO {receipts} VALUES(?,?,?,?,?)", (stream.key, after, through, signature, known))
            return {"position": through, "received": known, "replayed": False}

    @staticmethod
    def _accept_revision(db, stream, row, payload, known, *, historical=False):
        previous = db.execute(
            "SELECT version,position,kind,object_id FROM revisions WHERE stream=? AND event=? ORDER BY version DESC LIMIT 1",
            (stream.key, row.event),
        ).fetchone()
        if previous and row.version <= previous["version"]:
            original = db.execute(
                "SELECT payload FROM revisions WHERE stream=? AND event=? AND version=?",
                (stream.key, row.event, row.version),
            ).fetchone()
            if original:
                if original[0] == payload:
                    return
                raise Conflict("Source reused a revision with different content")
            if not (historical and row.version < previous["version"] and row.position <= previous["position"]
                    and row.ref.kind == previous["kind"] and row.ref.id == previous["object_id"]):
                raise Conflict("A source returned an older revision out of sequence")
        ref = row.ref
        db.execute(
            "INSERT INTO revisions(stream,project,source,kind,object_id,event,version,position,effective,known,payload) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (stream.key, ref.project, ref.source, ref.kind, ref.id, row.event, row.version, row.position,
             row.effective_at, known, payload),
        )
        if row.action == "retracted":
            db.execute("INSERT OR IGNORE INTO withdrawals VALUES(?,?,?,?,?)",
                       (ref.project, ref.source, ref.kind, ref.id, known))

    def note_read(self, stream, position):
        """Record a fresh, unchanged head without replaying a delivery."""
        if type(position) is not int or position < 0:
            raise ValueError("Invalid source position")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT position FROM cursors WHERE stream=?", (stream.key,)).fetchone()
            if position != (current[0] if current else 0):
                raise Conflict("Source advanced during freshness check")
            observed = max(self.clock(), db.execute("SELECT COALESCE(MAX(observed),0) FROM source_checks").fetchone()[0])
            db.execute(
                "INSERT INTO cursors VALUES(?,?,?,NULL) ON CONFLICT(stream) DO UPDATE SET "
                "last_read=excluded.last_read,gap=NULL", (stream.key, position, observed),
            )
            db.execute("INSERT INTO source_checks(stream,observed,gap) VALUES(?,?,NULL)", (stream.key, observed))

    def note_gap(self, stream, reason):
        _id(reason)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            observed = max(self.clock(), db.execute("SELECT COALESCE(MAX(observed),0) FROM source_checks").fetchone()[0])
            db.execute(
                "INSERT INTO cursors VALUES(?,0,NULL,?) ON CONFLICT(stream) DO UPDATE SET gap=excluded.gap",
                (stream.key, reason),
            )
            db.execute("INSERT INTO source_checks(stream,observed,gap) VALUES(?,?,?)",
                       (stream.key, observed, reason))

    @staticmethod
    def _rows(db, ref, known):
        return db.execute(
            "SELECT * FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? AND known<=? "
            "ORDER BY known,seq",
            (ref.project, ref.source, ref.kind, ref.id, known),
        ).fetchall()

    def _allowed(self, db, permit, ref):
        try:
            decision = permit(ref)
            if ref.source == "memory" and isinstance(decision, dict):
                return self._matches_memory(db, ref, decision)
            return decision is True
        except (OSError, ValueError):
            return False

    def _link(self, db, ref, known, permit):
        if self._allowed(db, permit, ref) and self._active(db, ref):
            if ref.source != "memory" or ref.kind != "session":
                exists = db.execute(
                    "SELECT 1 FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? AND known<=? LIMIT 1",
                    (ref.project, ref.source, ref.kind, ref.id, known),
                ).fetchone()
                return ref if exists else None
            for row in self._rows(db, ref, known):
                for value in json.loads(row["payload"])["supports"]:
                    proof = Proof(Ref(**value["ref"]), value["event"], value["version"])
                    if self._proof_visible(db, proof, known, permit):
                        return ref
        if ref.source != "memory" or ref.kind != "episode":
            return None
        candidates = db.execute(
            "SELECT s.successor FROM memory_successions s "
            "JOIN memory_identities a ON a.project=s.project AND a.object_id=s.predecessor "
            "JOIN memory_identities b ON b.project=s.project AND b.object_id=s.successor "
            "AND b.owner=a.owner AND b.instance=a.instance "
            "WHERE s.project=? AND s.predecessor=? AND s.observed<=? ORDER BY s.observed DESC LIMIT 9",
            (ref.project, ref.id, known),
        ).fetchall()
        if len(candidates) > 8:
            return None
        current = [Ref(ref.project, ref.source, ref.kind, row[0]) for row in candidates]
        current = [item for item in current if self._allowed(db, permit, item) and self._active(db, item)]
        return current[0] if len(current) == 1 else None

    def _active(self, db, ref):
        parameters = (ref.project, ref.source, ref.kind, ref.id)
        if db.execute(
            "SELECT 1 FROM withdrawals WHERE project=? AND source=? AND kind=? AND object_id=?", parameters,
        ).fetchone():
            return False
        row = db.execute(
            "SELECT payload FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? "
            "ORDER BY known DESC,seq DESC LIMIT 1", parameters,
        ).fetchone()
        return bool(row and json.loads(row[0])["action"] != "retracted")

    def _visible(self, db, ref, known, permit, *, history=None):
        if not self._allowed(db, permit, ref) or not self._active(db, ref):
            return None
        identity = (ref.project, ref.source, ref.kind, ref.id)
        removed = ref.source == "teams" and ref.kind == "card" and db.execute(
            "SELECT 1 FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? "
            "AND json_extract(payload,'$.action')='deleted' LIMIT 1", identity,
        ).fetchone()
        if history is None:
            latest = {}
            for src in self._rows(db, ref, known):
                key = (src["stream"], src["event"])
                if key not in latest or src["version"] > latest[key]["version"]:
                    latest[key] = src
            sources = latest.values()
            limit = None
        else:
            lower, upper, after, limit = history
            sources = db.execute(
                "SELECT * FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? "
                "AND seq>? AND known<=? AND (effective IS NULL OR effective BETWEEN ? AND ?) "
                "ORDER BY seq", (*identity, after, known, lower, upper),
            )
        rows = []
        for item in sources:
            payload = json.loads(item["payload"])
            if payload["action"] == "retracted" or (removed and payload["action"] != "deleted"):
                continue
            supports = [Proof(Ref(**value["ref"]), value["event"], value["version"]) for value in payload["supports"]]
            accepted = [
                asdict(proof) for proof in supports
                if self._proof_visible(db, proof, known, permit)
            ]
            if supports and not accepted:
                continue
            targets = (self._link(db, Ref(**value), known, permit) for value in payload["links"])
            links = [asdict(target) for target in dict.fromkeys(targets) if target is not None]
            fields = payload["fields"]
            stream = json.loads(item["stream"])
            # Reclaims return a previously claimed card to the ready queue.
            # Project on read so existing immutable receipts also show the transition.
            if (ref.source == "teams" and ref.kind == "card" and payload["action"] == "reclaimed"
                    and stream["name"] == f"{ref.id}.teams"):
                fields = {**fields, "status": "ready"}
            parents = fields.get("core.visible_parents")
            if ref.kind == "card" and isinstance(parents, list):
                allowed = [parent for parent in parents if self._allowed(db, permit, Ref(ref.project, ref.source, "card", parent))]
                if len(allowed) != len(parents):
                    fields = {**fields, "core.visible_parents": allowed}
                    fields.pop("core.blocked_by_dependencies", None)
            rows.append({**payload, "fields": fields, "known_at": item["known"], "supports": accepted, "links": links,
                         "source_stream": stream, "_seq": item["seq"]})
            if len(rows) == limit:
                break
        return rows

    def _proof_visible(self, db, proof, known, permit):
        ref = proof.ref
        if not self._allowed(db, permit, ref) or not self._active(db, ref):
            return False
        row = db.execute(
            "SELECT version,known,payload FROM revisions WHERE project=? AND source=? AND kind=? AND object_id=? AND event=? "
            "ORDER BY version DESC,known DESC,seq DESC LIMIT 1", (ref.project, ref.source, ref.kind, ref.id, proof.event),
        ).fetchone()
        if not row or row["version"] != proof.version or row["known"] > known:
            return False
        payload = json.loads(row["payload"])
        state = payload["fields"].get("verification_state")
        return payload["action"] != "retracted" and state not in {"disputed", "stale"}

    def _state(self, db, ref, effective, known, permit, *, include_undated=False):
        rows = self._visible(db, ref, known, permit)
        if rows is None:
            return None
        fields, provenance, references = {}, {}, {}
        ordered = sorted(
            (row for row in rows if (row["effective_at"] if row["effective_at"] is not None
                                    else row["known_at"] if include_undated else 2**63 - 1) <= effective),
            key=lambda row: (row["effective_at"] if row["effective_at"] is not None else row["known_at"],
                             row["position"], row["_seq"]),
        )
        for row in ordered:
            for name, value in row["fields"].items():
                fields[name] = value
                provenance[name] = {"event": row["event"], "version": row["version"],
                                     "action": row["action"], "known_at": row["known_at"],
                                     "effective_at": row["effective_at"]}
            for link in row["links"]:
                references[_encoded(link)] = link
        # Coverage is keyed by name. Keep the last visible stream for each name
        # across generations, preserving the original first-seen key order.
        streams = {row["source_stream"]["name"]: row["source_stream"] for row in rows}
        coverage = {}
        for name, stream in streams.items():
            key = _encoded(stream)
            status = db.execute(
                "SELECT gap FROM source_checks WHERE stream=? AND observed<=? ORDER BY observed DESC,seq DESC LIMIT 1",
                (key, known),
            ).fetchone()
            last_read = db.execute(
                "SELECT MAX(observed) FROM source_checks WHERE stream=? AND observed<=? AND gap IS NULL",
                (key, known),
            ).fetchone()[0]
            coverage[name] = {"last_read": last_read, "gap": status[0] if status else None}
        return {
            "object": asdict(ref), "effective_at": effective, "known_at": known,
            "coverage": "observed" if ordered else "unknown", "fields": fields,
            "provenance": provenance, "links": list(references.values()), "sources": coverage,
        }

    def state_at(self, ref, effective, known, *, permit, follow_current=False):
        with self._connect() as db:
            db.execute("BEGIN")
            if follow_current and ref.source == "memory" and ref.kind == "episode":
                ref = self._link(db, ref, known, permit)
                if ref is None:
                    return None
            return self._state(db, ref, effective, known, permit, include_undated=follow_current)

    def timeline(self, ref, lower, upper, known, *, permit, after=0, limit=30):
        if not 1 <= limit <= 100 or lower > upper or after < 0:
            raise ValueError("Invalid history range")
        with self._connect() as db:
            db.execute("BEGIN")
            page = self._visible(db, ref, known, permit, history=(lower, upper, after, limit + 1))
            if page is None:
                return None
            return {"events": [{k: v for k, v in row.items() if k != "_seq"} for row in page[:limit]],
                    "next": page[limit - 1]["_seq"] if len(page) > limit else None}

    def diff(self, ref, lower, upper, known, *, permit, known_before=None):
        with self._connect() as db:
            db.execute("BEGIN")
            before = self._state(db, ref, lower, known if known_before is None else known_before, permit)
            after = self._state(db, ref, upper, known, permit)
            if before is None or after is None:
                return None
        left, right = before["fields"], after["fields"]
        return {key: {"before": left.get(key), "after": right.get(key),
                      "before_known": key in left, "after_known": key in right}
                for key in sorted(left.keys() | right.keys())
                if left.get(key) != right.get(key) or (key in left) != (key in right)}

    def visible_objects(self, grants, known, *, permit):
        """Show only confirmed, granted objects and recheck evidence on each request."""
        result = []
        order = {"teams": 0, "goal": 1, "runtime": 2, "memory": 3, "git": 4, "graphify": 5}
        with self._connect() as db:
            db.execute("BEGIN")
            for ref in sorted(grants, key=lambda x: (order.get(x.source, 6), x.kind, x.id)):
                if self._link(db, ref, known, permit) == ref:
                    result.append(asdict(ref))
        return result

    def handoff(self, project, agent, effective, known, *, permit):
        _id(project)
        _id(agent)
        with self._connect() as db:
            db.execute("BEGIN")
            states = []
            refs = db.execute(
                "SELECT DISTINCT source,kind,object_id FROM revisions WHERE project=? AND kind='card' AND known<=?",
                (project, known),
            )
            for row in refs:
                ref = Ref(project, row["source"], row["kind"], row["object_id"])
                result = self._state(db, ref, effective, known, permit)
                if result and result["fields"].get("assignee") == agent:
                    related = []
                    for link in result["links"]:
                        target = self._state(db, Ref(**link), effective, known, permit)
                        if target is not None:
                            related.append(target)
                    result["related"] = related
                    states.append(result)
            return states

    def withdrawals(self):
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT project,source,kind,object_id,known FROM withdrawals ORDER BY project,source,kind,object_id"
            )]

    def merge_withdrawals(self, authoritative):
        """Apply current owner withdrawals before serving a restored database."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in authoritative:
                ref = Ref(row["project"], row["source"], row["kind"], row["object_id"])
                if type(row["known"]) is not int:
                    raise ValueError("Invalid withdrawal observation")
                db.execute("INSERT OR IGNORE INTO withdrawals VALUES(?,?,?,?,?)",
                           (ref.project, ref.source, ref.kind, ref.id, row["known"]))

    def reconcile(self, stream, start, end, expected):
        """Compare immutable event/version identities and payload digests."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT event,version,payload FROM revisions WHERE stream=? AND position>? AND position<=?",
                (stream.key, start, end),
            )
            actual = {(row["event"], row["version"]): _digest(json.loads(row["payload"])) for row in rows}
        return {
            "missing": sorted(expected.keys() - actual.keys()),
            "extra": sorted(actual.keys() - expected.keys()),
            "conflicts": sorted(key for key in expected.keys() & actual.keys() if expected[key] != actual[key]),
        }
