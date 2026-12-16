use bd_core::{Error, Queries, Reclaimed, Result, Timestamp, WriteCtx};
use rusqlite::{Connection, OptionalExtension, params};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Event {
    pub kind: String,
    pub at: i64,
    pub run_id: Option<i64>,
    pub actor: Option<String>,
}

impl Event {
    pub fn new(kind: &str, at: i64, run_id: Option<i64>, actor: Option<&str>) -> Self {
        Self {
            kind: kind.into(),
            at,
            run_id,
            actor: actor.map(str::to_owned),
        }
    }
}

#[derive(Deserialize, Serialize)]
pub struct Comment {
    pub author: Option<String>,
    pub at: i64,
    pub body: String,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Run {
    pub id: i64,
    pub owner: Option<String>,
    pub status: String,
    pub started_at: i64,
    pub ended_at: Option<i64>,
    pub outcome: Option<String>,
    pub summary: Option<String>,
    pub references: Value,
}

pub fn event(conn: &Connection, id: &str, row: Event) -> Result<()> {
    conn.execute(
        "INSERT INTO teams_events(task_id,kind,at,run_id,actor) VALUES(?1,?2,?3,?4,?5)",
        params![id, row.kind, row.at, row.run_id, row.actor],
    )?;
    Ok(())
}

pub fn events(conn: &Connection, id: &str) -> Result<Vec<Event>> {
    let mut stmt = conn.prepare(
        "SELECT kind,at,run_id,actor FROM teams_events WHERE task_id=?1 ORDER BY id DESC LIMIT 30",
    )?;
    let mut rows = stmt
        .query_map([id], |r| {
            Ok(Event {
                kind: r.get(0)?,
                at: r.get(1)?,
                run_id: r.get(2)?,
                actor: r.get(3)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    rows.reverse();
    Ok(rows)
}

pub fn append_comment(conn: &Connection, id: &str, row: Comment) -> Result<()> {
    conn.execute(
        "INSERT INTO teams_comments(task_id,author,at,body) VALUES(?1,?2,?3,?4)",
        params![id, row.author, row.at, row.body],
    )?;
    Ok(())
}

pub fn handoff_comment(
    conn: &Connection,
    id: &str,
    actor: &str,
    at: i64,
    note: &str,
    mut links: Map<String, Value>,
) -> Result<()> {
    links.insert("summary".into(), json!(note));
    append_comment(
        conn,
        id,
        Comment {
            author: Some(actor.into()),
            at,
            body: Value::Object(links).to_string(),
        },
    )
}

pub fn comments(conn: &Connection, id: &str) -> Result<Vec<Comment>> {
    let mut stmt = conn.prepare("SELECT author,at,body FROM teams_comments WHERE task_id=?1 ORDER BY at DESC,id DESC LIMIT 15")?;
    let mut rows = stmt
        .query_map([id], |r| {
            Ok(Comment {
                author: r.get(0)?,
                at: r.get(1)?,
                body: r.get(2)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    rows.reverse();
    Ok(rows)
}

pub fn import_run(conn: &Connection, id: &str, run: Run) -> Result<()> {
    conn.execute(
        "INSERT INTO teams_runs(id,task_id,owner,status,started_at,ended_at,outcome,summary,links)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)",
        params![
            run.id,
            id,
            run.owner,
            run.status,
            run.started_at,
            run.ended_at,
            run.outcome,
            run.summary,
            run.references.to_string()
        ],
    )?;
    Ok(())
}

pub fn runs(conn: &Connection, id: &str) -> Result<Vec<Run>> {
    let mut stmt = conn.prepare(
        "SELECT id,owner,status,started_at,ended_at,outcome,summary,links FROM teams_runs WHERE task_id=?1 ORDER BY started_at,id LIMIT 15"
    )?;
    let mut rows = stmt.query([id])?;
    let mut found = Vec::new();
    while let Some(r) = rows.next()? {
        found.push(Run {
            id: r.get(0)?,
            owner: r.get(1)?,
            status: r.get(2)?,
            started_at: r.get(3)?,
            ended_at: r.get(4)?,
            outcome: r.get(5)?,
            summary: r.get(6)?,
            references: serde_json::from_str(&r.get::<_, String>(7)?)?,
        });
    }
    Ok(found)
}

pub fn start(conn: &Connection, id: &str, actor: &str, token: i64, at: i64) -> Result<i64> {
    conn.execute("INSERT INTO teams_runs(task_id,lease_token,owner,status,started_at) VALUES(?1,?2,?3,'running',?4)",params![id,token,actor,at])?;
    Ok(conn.last_insert_rowid())
}

pub fn active_run(conn: &Connection, id: &str, token: i64) -> Result<i64> {
    conn.query_row(
        "SELECT id FROM teams_runs WHERE task_id=?1 AND lease_token=?2 AND ended_at IS NULL",
        params![id, token],
        |r| r.get(0),
    )
    .optional()?
    .ok_or_else(|| Error::invalid("No matching live claim for this client"))
}

pub fn end(
    conn: &Connection,
    run: i64,
    status: &str,
    outcome: &str,
    at: i64,
    summary: Option<&str>,
    references: Value,
) -> Result<()> {
    let changed = conn.execute("UPDATE teams_runs SET status=?2,outcome=?3,ended_at=?4,summary=?5,links=?6 WHERE id=?1 AND ended_at IS NULL",
        params![run,status,outcome,at,summary,references.to_string()])?;
    if changed != 1 {
        return Err(Error::invalid("Run changed before the update was applied"));
    }
    Ok(())
}

pub fn reclaimed(conn: &Connection, previous: &Reclaimed, at: i64) -> Result<i64> {
    let run = active_run(conn, &previous.issue_id, previous.token)?;
    end(conn, run, "reclaimed", "reclaimed", at, None, Value::Null)?;
    event(
        conn,
        &previous.issue_id,
        Event::new("reclaimed", at, Some(run), None),
    )?;
    Ok(run)
}

pub struct Transition<'a> {
    pub kind: &'a str,
    pub field: &'a str,
    pub before: Value,
    pub after: Value,
    pub run_id: Option<i64>,
}

pub fn transition(
    tx: &WriteCtx<'_>,
    task: &str,
    core_before: i64,
    row: Transition<'_>,
) -> Result<()> {
    let head = tx.event_head()?;
    let native: Option<i64> = if head > core_before {
        Some(
            tx.conn()
                .query_row("SELECT tx FROM events WHERE seq=?1", [head], |r| r.get(0))?,
        )
    } else {
        None
    };
    tx.conn().execute(
        "INSERT INTO teams_transitions(task_id,at_ms,actor,kind,field,before_json,after_json,run_id,core_head,core_transaction)
         VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10)",
        params![
            task,tx.now(),tx.actor(),row.kind,row.field,row.before.to_string(),row.after.to_string(),
            row.run_id,head,native
        ],
    )?;
    Ok(())
}

pub fn lease_transition(
    tx: &WriteCtx<'_>,
    task: &str,
    core_before: i64,
    kind: &str,
    run_id: Option<i64>,
    before: Option<Timestamp>,
    after: Option<Timestamp>,
) -> Result<()> {
    transition(
        tx,
        task,
        core_before,
        Transition {
            kind,
            field: "lease_until",
            before: json!(before),
            after: json!(after),
            run_id,
        },
    )
}

pub fn field_at(
    conn: &Connection,
    task: &str,
    field: &str,
    core_cut: i64,
    time: Option<Timestamp>,
) -> Result<Option<(i64, Value)>> {
    // At a core sequence, a later heartbeat sharing that core head has not happened yet.
    // With a wall time, select a prefix of each journal even if the clocks moved back.
    let row: Option<(i64, String)> = conn
        .query_row(
            "SELECT id,after_json FROM teams_transitions
         WHERE task_id=?1 AND field=?2 AND core_head<=?3
           AND ((?4 IS NULL AND (core_head<?3 OR core_transaction IS NOT NULL))
             OR (?4 IS NOT NULL AND id < coalesce(
                  (SELECT MIN(id) FROM teams_transitions WHERE at_ms>?4),9223372036854775807
             )))
         ORDER BY id DESC LIMIT 1",
            params![task, field, core_cut, time],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    row.map(|(seq, data)| Ok((seq, serde_json::from_str(&data)?)))
        .transpose()
}

pub fn attempt_transition(
    tx: &WriteCtx<'_>,
    task: &str,
    core_before: i64,
    run: i64,
    kind: &str,
    before: Option<&str>,
) -> Result<()> {
    let data: String = tx.conn().query_row(
        "SELECT json_object('run_id',id,'owner',owner,'status',status,'started_at',started_at,
                            'ended_at',ended_at,'outcome',outcome,'summary',summary,'references',json(links))
         FROM teams_runs WHERE id=?1 AND task_id=?2",
        params![run, task],
        |r| r.get(0),
    )?;
    transition(
        tx,
        task,
        core_before,
        Transition {
            kind,
            field: "attempt",
            before: json!(before),
            after: serde_json::from_str(&data)?,
            run_id: Some(run),
        },
    )
}

pub fn observe_existing_attempts(tx: &WriteCtx<'_>) -> Result<()> {
    let head = tx.event_head()?;
    tx.conn().execute(
        "INSERT INTO teams_transitions(task_id,at_ms,actor,kind,field,before_json,after_json,run_id,core_head,core_transaction)
         SELECT r.task_id,?1,?2,'observed','attempt','null',
                json_object('run_id',r.id,'owner',r.owner,'status',r.status,'started_at',r.started_at,
                            'ended_at',r.ended_at,'outcome',r.outcome,'summary',r.summary,'references',json(r.links)),
                r.id,?3,NULL
         FROM teams_runs r WHERE NOT EXISTS (
             SELECT 1 FROM teams_transitions t WHERE t.task_id=r.task_id AND t.field='attempt' AND t.run_id=r.id
         ) ORDER BY r.id",
        params![tx.now(),tx.actor(),head],
    )?;
    Ok(())
}

#[derive(Clone, Copy, PartialEq, Eq, Default, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum Stream {
    #[default]
    Core,
    Teams,
    Comments,
    Attempts,
    Changes,
}

impl Stream {
    pub fn head(self, conn: &Connection) -> Result<i64> {
        let table = match self {
            Self::Core => return bd_core::events::head(conn),
            Self::Teams => "teams_events",
            Self::Comments => "teams_comments",
            Self::Attempts | Self::Changes => "teams_transitions",
        };
        Ok(conn.query_row(
            "SELECT COALESCE(MAX(seq),0) FROM sqlite_sequence WHERE name=?1",
            [table],
            |r| r.get(0),
        )?)
    }

    pub fn page(
        self,
        conn: &Connection,
        task: &str,
        since: i64,
        head: i64,
        limit: usize,
    ) -> Result<Vec<Value>> {
        let (table, filter, columns) = match self {
            Self::Core => return Err(Error::invalid("Use the core event reader")),
            Self::Teams => ("teams_events", "1",
                "'seq',id,'kind',substr(kind,1,80),'at',at,'actor',substr(actor,1,128),'run_id',run_id"),
            Self::Comments => ("teams_comments", "1",
                "'seq',id,'at',at,'author',substr(author,1,128),'body',CASE WHEN length(CAST(body AS BLOB))<=3072 THEN body END"),
            Self::Attempts | Self::Changes => (
                "teams_transitions",
                if self == Self::Attempts {"field='attempt'"} else {"field<>'attempt'"},
                "'seq',id,'at_ms',at_ms,'actor',actor,'kind',kind,'field',field,'run_id',run_id,
                 'core_transaction',core_transaction,'before',json(before_json),'after',json(after_json)"
            ),
        };
        let sql = format!(
            "SELECT json_object({columns}) FROM {table}
             WHERE task_id=?1 AND id>?2 AND id<=?3 AND {filter}
             ORDER BY id LIMIT ?4"
        );
        let mut stmt = conn.prepare_cached(&sql)?;
        let rows = stmt.query_map(params![task, since, head, limit as i64], |r| {
            r.get::<_, String>(0)
        })?;
        rows.map(|row| Ok(serde_json::from_str(&row?)?)).collect()
    }
}
