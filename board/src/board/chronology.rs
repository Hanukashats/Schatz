use std::{collections::VecDeque, time::Instant};

use bd_core::{
    Point,
    asof::{History, IssueAsOf},
    events::{self, EventQuery},
};
use rusqlite::Connection;
use uuid::Uuid;

use super::*;
use crate::history::Stream;

const CURSOR_LIFETIME: Duration = Duration::from_secs(900);
const MAX_CURSORS: usize = 1024;
const MAX_PAGE: usize = 30;

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct HistoryArgs {
    pub task_id: String,
    #[serde(default = "default_page")]
    pub limit: usize,
    pub cursor: Option<String>,
    #[serde(default)]
    pub stream: Stream,
}

const fn default_page() -> usize {
    10
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct AsOfArgs {
    pub task_id: String,
    at: AsOfPoint,
}

#[derive(Deserialize, JsonSchema)]
#[serde(untagged, deny_unknown_fields)]
enum AsOfPoint {
    Seq { seq: i64 },
    Time { time: String },
}

#[derive(Clone, Copy)]
struct Window {
    since: i64,
    floor: i64,
    head: i64,
    created: Option<i64>,
    stream: Stream,
}

struct Cursor {
    id: Uuid,
    viewer: String,
    task: String,
    issued: Instant,
    window: Window,
}

pub(super) struct Chronology {
    generation: Uuid,
    storage_generation: String,
    cursors: Mutex<VecDeque<Cursor>>,
}

fn expired_cursor() -> Error {
    Error::invalid("History cursor is unavailable. Restart the history request without a cursor")
}

impl Chronology {
    pub(super) fn new(storage_generation: String) -> Self {
        Self {
            generation: Uuid::new_v4(),
            storage_generation,
            cursors: Mutex::new(VecDeque::new()),
        }
    }

    fn resume(&self, token: &str, viewer: &str, task: &str) -> Result<Window> {
        let id = Uuid::try_parse(token).map_err(|_| expired_cursor())?;
        self.cursors
            .lock()
            .map_err(|_| expired_cursor())?
            .iter()
            .find(|cursor| {
                cursor.id == id
                    && cursor.viewer == viewer
                    && cursor.task == task
                    && cursor.issued.elapsed() < CURSOR_LIFETIME
            })
            .map(|cursor| cursor.window)
            .ok_or_else(expired_cursor)
    }

    fn issue(&self, viewer: &str, task: &str, window: Window) -> Result<String> {
        let mut cursors = self.cursors.lock().map_err(|_| expired_cursor())?;
        if cursors.len() == MAX_CURSORS {
            cursors.pop_front();
        }
        let id = Uuid::new_v4();
        cursors.push_back(Cursor {
            id,
            viewer: viewer.into(),
            task: task.into(),
            issued: Instant::now(),
            window,
        });
        Ok(id.simple().to_string())
    }
}

fn member(conn: &Connection, id: &str) -> Result<bool> {
    Ok(conn.query_row(
        "SELECT EXISTS(SELECT 1 FROM teams_tasks WHERE id=?1)",
        [id],
        |row| row.get(0),
    )?)
}

struct Removal {
    seq: i64,
    tx: i64,
    at: Timestamp,
}

enum Membership {
    Current { created: Option<i64> },
    Removed(Removal),
}

fn require_member(conn: &Connection, id: &str) -> Result<Membership> {
    if identifier(id).is_err() {
        return Err(unavailable());
    }
    if member(conn, id)? {
        let created = conn.query_row(
            "SELECT MAX(seq) FROM events WHERE issue_id=?1 AND op='created'",
            [id],
            |row| row.get(0),
        )?;
        return Ok(Membership::Current { created });
    }
    let removal = conn
        .query_row(
            "SELECT e.seq,e.tx,e.ts FROM teams_history_removals r JOIN events e ON e.seq=r.seq
         WHERE r.task_id=?1 AND NOT EXISTS (SELECT 1 FROM issues WHERE id=?1)
           AND ((e.op='deleted' AND e.issue_id=?1)
             OR (e.op IN ('purged','run_compacted') AND EXISTS (
                 SELECT 1 FROM json_each(e.data,'$.ids') WHERE type='text' AND value=?1
             )))",
            [id],
            |row| {
                Ok(Removal {
                    seq: row.get(0)?,
                    tx: row.get(1)?,
                    at: row.get(2)?,
                })
            },
        )
        .optional()?
        .ok_or_else(unavailable)?;
    Ok(Membership::Removed(removal))
}

fn recorded_event(event: &bd_core::Event) -> Value {
    let kind = match event.op.as_str() {
        "created" if event.actor == "agent-teams-import" => "imported",
        "created" | "imported" | "updated" | "claimed" | "closed" | "reopened" | "released"
        | "reclaimed" | "blocked" | "unblocked" | "dep_added" | "dep_removed" | "dep_updated"
        | "deleted" | "lease_granted" => &event.op,
        _ => "other",
    };
    let mut row = json!({
        "seq": event.seq,
        "transaction": event.tx,
        "at": event.ts,
        "kind": kind
    });
    let expiry = match kind {
        "claimed" => event.data.get("expires_at"),
        "reclaimed" => event.data.get("expired_at"),
        _ => None,
    };
    if let Some(time) = expiry
        .and_then(Value::as_str)
        .and_then(|value| Timestamp::parse_rfc3339(value).ok())
    {
        row["lease_expires_at"] = json!(time);
    }
    row
}

impl Board {
    pub fn history(&self, viewer: &str, args: HistoryArgs) -> Result<Value> {
        if !(1..=MAX_PAGE).contains(&args.limit) {
            return Err(Error::invalid("limit must be 1–30"));
        }
        self.read(|db| {
            let conn = db.conn();
            let membership = require_member(conn, &args.task_id)?;
            let floor = if args.stream == Stream::Core { events::floor(conn)? } else { 1 };
            let created = match membership {
                Membership::Current { created } => created,
                Membership::Removed(removal) => {
                    if args.cursor.is_some() {
                        return Err(expired_cursor());
                    }
                    let mut coverage = self.coverage(floor);
                    coverage["removal_only"] = json!(true);
                    let events = if args.stream == Stream::Core {
                        vec![json!({"seq":removal.seq,"transaction":removal.tx,"at":removal.at,"kind":"deleted"})]
                    } else { Vec::new() };
                    return Ok(json!({
                        "task_id": args.task_id,
                        "stream": args.stream,
                        "events": events,
                        "next_cursor": null,
                        "coverage": coverage
                    }));
                }
            };
            let head = args.stream.head(conn)?;
            let window = if let Some(token) = args.cursor.as_deref() {
                let window = self.chronology.resume(token, viewer, &args.task_id)?;
                if window.floor != floor || window.head > head || window.created != created
                    || window.stream != args.stream {
                    return Err(expired_cursor());
                }
                window
            } else {
                Window {
                    since: if args.stream == Stream::Core { created.unwrap_or(floor) - 1 } else { 0 },
                    floor,
                    head,
                    created,
                    stream: args.stream,
                }
            };
            let rows = if args.stream == Stream::Core {
                db.events(&EventQuery {
                    since: Some(window.since),
                    limit: Some(args.limit + 1),
                    issue_id: Some(args.task_id.clone()),
                    ..Default::default()
                })?.events.iter().take_while(|row| row.seq <= window.head)
                    .map(recorded_event).collect()
            } else {
                args.stream.page(conn,&args.task_id,window.since,window.head,args.limit+1)?
            };
            let count = rows.len();
            let mut bytes = 0;
            let mut events = Vec::new();
            for mut row in rows.into_iter().take(args.limit) {
                let mut size = serde_json::to_vec(&row)?.len();
                if size > 6000 {
                    row = json!({"seq":row["seq"],"at_ms":row["at_ms"],"at":row["at"],"payload_quality":"over_limit"});
                    size = serde_json::to_vec(&row)?.len();
                }
                if bytes + size > 12000 { break; }
                bytes += size + 1;
                events.push(row);
            }
            let next_cursor = if events.len() < count {
                let since = events.last().and_then(|row|row["seq"].as_i64()).ok_or_else(unavailable)?;
                Some(
                    self.chronology
                        .issue(viewer, &args.task_id, Window { since, ..window })?,
                )
            } else {
                None
            };
            let mut coverage = self.coverage(floor);
            if args.stream != Stream::Core {
                coverage["source"] = json!("agent-teams");
            }
            Ok(json!({
                "task_id": args.task_id,
                "stream": args.stream,
                "events": events,
                "next_cursor": next_cursor,
                "coverage": coverage
            }))
        })
    }

    pub fn as_of(&self, args: AsOfArgs) -> Result<Value> {
        self.read(|db| {
            let conn = db.conn();
            let membership = require_member(conn, &args.task_id)?;
            let history = History::load(conn)?;
            let (point, requested) = match &args.at {
                AsOfPoint::Seq { seq } => {
                    if *seq < 0 || *seq > history.head() {
                        return Err(Error::invalid("seq is outside the board history"));
                    }
                    (Point::Seq(*seq), json!({"seq": seq}))
                }
                AsOfPoint::Time { time } => {
                    if time.len() > 64 {
                        return Err(Error::invalid("time must be RFC 3339 with a time zone"));
                    }
                    let parsed = Timestamp::parse_rfc3339(time)
                        .map_err(|_| Error::invalid("time must be RFC 3339 with a time zone"))?;
                    (Point::Time(parsed), json!({"time": time}))
                }
            };
            let at = history.at(conn, point)?;
            let committed = committed_cut(conn, at.cut(), history.floor())?;
            let mut result = json!({
                "task_id": args.task_id,
                "requested_at": requested,
                "resolved_seq": committed,
                "existence": "unknown",
                "fields": {},
                "coverage": self.coverage(history.floor())
            });
            let Some(committed) = committed else {
                return Ok(result);
            };
            let created = match membership {
                Membership::Current { created } => created,
                Membership::Removed(removal) => {
                    result["coverage"]["removal_only"] = json!(true);
                    if committed >= removal.seq {
                        result["existence"] = json!("absent");
                    }
                    return Ok(result);
                }
            };
            let at = if committed == at.cut() {
                at
            } else {
                history.at(conn, Point::Seq(committed))?
            };
            let loaded = history.load_issue(conn, &args.task_id)?;
            if created.is_some_and(|seq| {
                committed < seq && loaded.history.first().is_some_and(|event| event.seq < seq)
            }) {
                return Ok(result);
            }
            let snapshot = match history.rebuild(conn, &loaded, at) {
                Ok(snapshot) => snapshot,
                Err(Error::HistoryPruned { .. }) => return Ok(result),
                Err(error) => return Err(error),
            };
            result["coverage"]["incomplete"] = json!(snapshot.incomplete);
            if snapshot.existence_unknown() {
                return Ok(result);
            }
            if !snapshot.exists {
                // A Hermes import's create event marks the migration, even if the
                // legacy board already knew the card at the requested time.
                let imported_later = loaded.history.iter().any(|event| {
                    event.seq > committed
                        && event.op == "created"
                        && event.actor == "agent-teams-import"
                });
                if !imported_later {
                    result["existence"] = json!("absent");
                }
                return Ok(result);
            }
            result["existence"] = json!("present");
            let mut fields = public_fields(conn, &snapshot, &loaded.history)?;
            let time = match point {
                Point::Time(time) | Point::Now(time) => Some(time),
                Point::Seq(_) => None,
            };
            if let Some((seq, expires)) =
                crate::history::field_at(conn, &args.task_id, "lease_until", committed, time)?
            {
                let expiry = if expires.is_null() {
                    known(false)
                } else if let Some(now) = time {
                    let expires: Timestamp = serde_json::from_value(expires.clone())?;
                    known(expires <= now)
                } else {
                    unknown("time_required")
                };
                fields.insert("teams.lease_expired".into(), expiry);
                fields.insert(
                    "teams.lease_until".into(),
                    json!({"quality":"known","value":expires,"teams_seq":seq}),
                );
            }
            if let Some((seq, state)) =
                crate::history::field_at(conn, &args.task_id, "state_override", committed, time)?
            {
                fields.insert(
                    "teams.state_override".into(),
                    json!({"quality":"known","value":state,"teams_seq":seq}),
                );
            }
            if let Some((seq, attempt)) =
                crate::history::field_at(conn, &args.task_id, "attempt", committed, time)?
                && serde_json::to_vec(&attempt)?.len() <= 6000
            {
                fields.insert(
                    "teams.active_or_last_attempt".into(),
                    json!({"quality":"known","value":attempt,"teams_seq":seq}),
                );
            }
            result["fields"] = json!(fields);
            Ok(result)
        })
    }

    fn coverage(&self, floor: i64) -> Value {
        json!({
            "source": "board-core",
            "generation": self.chronology.generation.to_string(),
            "storage_generation": self.chronology.storage_generation,
            "retained_from": floor
        })
    }
}

fn committed_cut(conn: &Connection, requested: i64, floor: i64) -> Result<Option<i64>> {
    // Read backwards only over the transaction immediately after the cut.
    let previous: Option<i64> = conn.query_row(
        "SELECT MAX(seq) FROM events
         WHERE seq <= ?1 AND tx IS NOT (SELECT tx FROM events WHERE seq > ?1 ORDER BY seq LIMIT 1)",
        [requested],
        |row| row.get(0),
    )?;
    // The first retained transaction may have started before the pruning boundary.
    if previous.is_none() && floor > 1 {
        return Ok(None);
    }
    Ok(Some(previous.unwrap_or(0)))
}

fn known(value: impl Serialize) -> Value {
    json!({"quality": "known", "value": value})
}

fn unknown(reason: &str) -> Value {
    json!({"quality": "unknown", "reason": reason})
}

fn public_fields(
    conn: &Connection,
    snapshot: &IssueAsOf,
    history: &[bd_core::Event],
) -> Result<Map<String, Value>> {
    let mut fields = Map::new();
    for (field, max_bytes) in [("title", 1024), ("status", 24), ("assignee", 128)] {
        let value = match snapshot.fields.get(field) {
            Some(Value::Null) => known(Value::Null),
            Some(Value::String(value)) if value.len() <= max_bytes => known(value),
            _ => unknown("history_not_captured"),
        };
        fields.insert(format!("core.{field}"), value);
    }
    let mut parents = Vec::new();
    let mut visible_parents_known = true;
    let mut all_dependencies_known = true;
    for unknown in &snapshot.unknown {
        if let Some(target) = unknown.key.strip_prefix("dep:") {
            all_dependencies_known = false;
            if member(conn, target)? {
                visible_parents_known = false;
            }
        }
    }
    for dependency in &snapshot.dependencies {
        if dependency.dep_type != "blocks" {
            continue;
        }
        if identifier(&dependency.target).is_ok() && member(conn, &dependency.target)? {
            if parents.len() < 10 {
                parents.push(&dependency.target);
            } else {
                visible_parents_known = false;
            }
        } else {
            all_dependencies_known = false;
        }
    }
    let visible_parents = if visible_parents_known {
        known(parents)
    } else {
        unknown("history_not_captured")
    };
    fields.insert("core.visible_parents".into(), visible_parents);
    let blocked = history
        .iter()
        .rev()
        .filter(|event| event.seq <= snapshot.cut)
        .find_map(|event| match event.op.as_str() {
            "blocked" => Some(true),
            "unblocked" => Some(false),
            "created" | "imported" => event.data["issue"]["is_blocked"].as_bool(),
            _ => None,
        });
    let value = match blocked {
        Some(value) if all_dependencies_known && !snapshot.incomplete => known(value),
        _ => unknown("history_not_captured"),
    };
    fields.insert("core.blocked_by_dependencies".into(), value);
    for field in ["teams.state_override", "teams.lease_until"] {
        fields.insert(field.into(), unknown("history_not_captured"));
    }
    Ok(fields)
}
