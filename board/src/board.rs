use std::{
    path::Path,
    sync::{Arc, Mutex},
    time::Duration,
};

use bd_core::{
    ClaimOptions, CloseOptions, DepType, Error, Guard, InitOptions, Issue, IssuePatch, NewIssue,
    OpenOptions, Queries, ReclaimOptions, ReleaseOptions, Result, Status, Store, Timestamp,
    WriteCtx,
};
use rusqlite::{OptionalExtension, params};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use crate::history::{self, Event};

mod chronology;
pub use chronology::{AsOfArgs, HistoryArgs};

pub fn project() -> &'static str {
    static NAME: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    NAME.get_or_init(|| std::env::var("TEAMS_PROJECT").unwrap_or_else(|_| "demo".into()))
}
const SERVICE_ACTOR: &str = "agent-teams";
const LEASE: Duration = Duration::from_secs(900);
const FAILURE_LIMIT: i64 = 2;
const STATUSES: [&str; 9] = [
    "archived",
    "blocked",
    "done",
    "ready",
    "review",
    "running",
    "scheduled",
    "todo",
    "triage",
];

#[derive(Clone)]
pub struct Board {
    store: Arc<Mutex<Store>>,
    chronology: Arc<chronology::Chronology>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TaskView {
    pub id: String,
    pub title: String,
    pub status: String,
    pub created_by: Option<String>,
    pub created_at: i64,
    pub assignee: Option<String>,
    pub lease_until: Option<i64>,
    pub run_id: Option<i64>,
    pub parents: Vec<String>,
}

#[derive(Deserialize, JsonSchema)]
pub struct ListArgs {
    pub status: Option<String>,
    #[serde(default = "default_limit")]
    pub limit: i64,
}

const fn default_limit() -> i64 {
    30
}

#[derive(Deserialize, JsonSchema)]
pub struct TaskArgs {
    pub task_id: String,
}

#[derive(Deserialize, JsonSchema)]
pub struct CreateArgs {
    pub title: String,
    pub details: String,
    pub request_key: String,
    pub parents: Option<Vec<String>>,
}

#[derive(Clone, Copy, Deserialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum Action {
    Heartbeat,
    Complete,
    Block,
}

#[derive(Deserialize, JsonSchema)]
pub struct UpdateArgs {
    pub task_id: String,
    pub run_id: i64,
    pub action: Action,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub memory_session: String,
    #[serde(default)]
    pub memory_id: String,
    #[serde(default)]
    pub git_commit: String,
    pub goal: Option<GoalReference>,
}

#[derive(Deserialize, JsonSchema, Serialize)]
#[serde(deny_unknown_fields)]
pub struct GoalReference {
    goal_id: String,
    criterion_id: String,
    revision: u64,
}

struct Card {
    issue: Issue,
    created_by: Option<String>,
    created_at: i64,
    legacy_assignee: Option<String>,
    state_override: Option<String>,
    has_details: bool,
    result: Option<String>,
}

pub fn seconds(t: Timestamp) -> i64 {
    t.millis().div_euclid(1000)
}

fn unavailable() -> Error {
    Error::invalid("Task is unavailable on this board")
}

fn shared_text(s: &str, limit: usize) -> Result<&str> {
    let trimmed = s.trim();
    if trimmed.is_empty() || trimmed.chars().count() > limit {
        return Err(Error::invalid(format!(
            "Expected 1–{limit} characters of shared text"
        )));
    }
    Ok(trimmed)
}

fn identifier(s: &str) -> Result<&str> {
    if s.len() <= 128
        && s.starts_with(|c: char| c.is_ascii_alphanumeric())
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._:-".contains(&c))
    {
        Ok(s)
    } else {
        Err(Error::invalid("Invalid identifier"))
    }
}

fn references(
    memory_session: &str,
    memory_id: &str,
    git_commit: &str,
) -> Result<Map<String, Value>> {
    let mut links = Map::new();
    if !memory_session.is_empty() || !memory_id.is_empty() {
        let mut memory = json!({"project":project()});
        if !memory_session.is_empty() {
            memory["sessionId"] = json!(identifier(memory_session)?);
        }
        if !memory_id.is_empty() {
            memory["memoryId"] = json!(identifier(memory_id)?);
        }
        links.insert("agentMemory".into(), memory);
    }
    if !git_commit.is_empty() {
        if git_commit.len() != 40
            || !git_commit
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err(Error::invalid("Git reference must be a full commit SHA"));
        }
        links.insert("git".into(), json!({"sha":git_commit}));
    }
    Ok(links)
}

impl Card {
    fn read(db: &impl Queries, id: &str) -> Result<Self> {
        let card = db.conn().query_row(
            "SELECT created_by, created_at, legacy_assignee, state_override, has_details, result FROM teams_tasks WHERE id=?1",
            [id], |row| Ok((row.get(0)?,row.get(1)?,row.get(2)?,row.get(3)?,row.get(4)?,row.get(5)?)),
        ).optional()?.ok_or_else(unavailable)?;
        Ok(Self {
            issue: db.issue(id)?,
            created_by: card.0,
            created_at: card.1,
            legacy_assignee: card.2,
            state_override: card.3,
            has_details: card.4,
            result: card.5,
        })
    }

    fn view(&self, db: &impl Queries) -> Result<TaskView> {
        let id = self.issue.id.as_str();
        let lease = db.lease(id)?;
        let run_id = lease
            .as_ref()
            .map(|lease| history::active_run(db.conn(), id, lease.token))
            .transpose()?;
        let status = self
            .state_override
            .as_deref()
            .unwrap_or(match self.issue.status {
                Status::Open if self.issue.is_blocked => "todo",
                Status::Open => "ready",
                Status::InProgress => "running",
                Status::Closed => "done",
                Status::Blocked => "blocked",
                Status::Deferred => "scheduled",
                Status::Pinned => "archived",
            });
        let mut parents: Vec<_> = db
            .dependencies(id)?
            .into_iter()
            .filter(|edge| edge.dep_type == DepType::Blocks)
            .map(|edge| edge.id)
            .collect();
        parents.sort_unstable();
        Ok(TaskView {
            id: id.into(),
            title: self.issue.title.clone(),
            status: status.into(),
            created_by: self.created_by.clone(),
            created_at: self.created_at,
            assignee: lease
                .as_ref()
                .map(|l| l.holder.clone())
                .or_else(|| self.legacy_assignee.clone()),
            lease_until: lease.map(|l| seconds(l.expires_at)),
            run_id,
            parents,
        })
    }
}

impl Board {
    pub fn open(path: &Path, options: OpenOptions) -> Result<Self> {
        let mut store = if path.exists() {
            Store::open(path, options)?
        } else {
            Store::init(
                path,
                InitOptions {
                    prefix: "teams".into(),
                    id_mode: Default::default(),
                },
                options,
            )?
        };
        let storage_generation = store.write("agent-teams-schema", SERVICE_ACTOR, |tx| {
            tx.conn().execute_batch(include_str!("schema.sql"))?;
            let name = identifier(project())?;
            tx.conn().execute(
                "INSERT OR IGNORE INTO teams_project(id, name) VALUES (1, ?1)",
                [name],
            )?;
            let saved =
                tx.conn()
                    .query_row("SELECT name FROM teams_project WHERE id=1", [], |row| {
                        row.get::<_, String>(0)
                    })?;
            if saved != name {
                return Err(Error::invalid(
                    "Use a separate board database for each project",
                ));
            }
            history::observe_existing_attempts(tx)?;
            bd_core::config::set(tx, "lease.grace", "0s")?;
            Ok(tx.conn().query_row(
                "SELECT generation FROM teams_history_generation WHERE id=1",
                [],
                |row| row.get::<_, String>(0),
            )?)
        })?;
        Ok(Self {
            store: Arc::new(Mutex::new(store)),
            chronology: Arc::new(chronology::Chronology::new(storage_generation)),
        })
    }

    fn read<T>(&self, f: impl FnOnce(&bd_core::ReadCtx<'_>) -> Result<T>) -> Result<T> {
        self.store
            .lock()
            .map_err(|_| Error::invalid("Board unavailable"))?
            .read(f)
    }

    pub fn write<T>(
        &self,
        op: &'static str,
        actor: &str,
        f: impl FnOnce(&mut WriteCtx<'_>) -> Result<T>,
    ) -> Result<T> {
        self.store
            .lock()
            .map_err(|_| Error::invalid("Board unavailable"))?
            .write(op, actor, f)
    }

    pub fn health(&self) -> Result<()> {
        self.read(|db| {
            db.conn()
                .prepare("SELECT t.id FROM teams_tasks t JOIN issues i ON i.id=t.id LIMIT 1")?;
            Ok(())
        })
    }

    pub fn list(&self, actor: &str, args: ListArgs) -> Result<Value> {
        if !(1..=50).contains(&args.limit) {
            return Err(Error::invalid("limit must be 1–50"));
        }
        if args
            .status
            .as_deref()
            .is_some_and(|s| !STATUSES.contains(&s))
        {
            return Err(Error::invalid("Unknown task status"));
        }
        self.read(|db| {
            let mut stmt = db.conn().prepare(
                "SELECT id FROM teams_list WHERE coalesce(?1,status)=status AND (status!='archived' OR ?1='archived')
                 ORDER BY created_at DESC,id DESC LIMIT ?2"
            )?;
            let cards = stmt.query_map(params![args.status, args.limit], |r| r.get::<_, String>(0))?
                .map(|id| Card::read(db, &id?)?.view(db)).collect::<Result<Vec<_>>>()?;
            Ok(json!({"project":project(),"viewer":actor,"tasks":cards}))
        })
    }

    pub fn get(&self, id: &str) -> Result<Value> {
        self.read(|db| {
            let card = Card::read(db, id)?;
            let mut value = serde_json::to_value(card.view(db)?)?;
            value["details"] = if card.has_details {
                Value::String(card.issue.description)
            } else {
                Value::Null
            };
            value["result"] = json!(card.result);
            value["events"] = json!(history::events(db.conn(), id)?);
            value["comments"] = json!(history::comments(db.conn(), id)?);
            value["runs"] = json!(history::runs(db.conn(), id)?);
            Ok(value)
        })
    }

    pub fn create(&self, actor: &str, args: CreateArgs) -> Result<TaskView> {
        let title = shared_text(&args.title, 180)?;
        let details = shared_text(&args.details, 2000)?;
        let key = format!("{actor}:{}", identifier(&args.request_key)?);
        let mut parents = args.parents.unwrap_or_default();
        parents.sort_unstable();
        parents.dedup();
        if parents.len() > 10 {
            return Err(Error::invalid("At most 10 dependencies per task"));
        }
        self.write("board-create",actor,|tx| {
            for id in &parents { Card::read(tx,id)?; }
            if let Some(id) = tx.conn().query_row(
                "SELECT id FROM teams_tasks WHERE request_key=?1 AND state_override IS NOT 'archived'",
                [&key], |r| r.get::<_, String>(0),
            ).optional()? {
                let card = Card::read(tx,&id)?;
                let view = card.view(tx)?;
                if (card.issue.title.as_str(),card.issue.description.as_str(),&view.parents) != (title,details,&parents) {
                    return Err(Error::invalid("Request key was already used for different work"));
                }
                return Ok(view);
            }
            let mut id = new_id();
            if tx.find_issue(&id)?.is_some() { id = new_id(); }
            let core_before = tx.event_head()?;
            let issue = tx.create_issue(NewIssue {
                id: Some(id), title: title.into(), description: details.into(),
                deps: parents.into_iter().map(|p| (DepType::Blocks,p)).collect(), ..Default::default()
            })?;
            let at = seconds(tx.now());
            tx.conn().execute("INSERT INTO teams_tasks (id,created_by,created_at,request_key) VALUES (?1,?2,?3,?4)",
                params![issue.id,actor,at,key])?;
            history::event(tx.conn(), &issue.id, Event::new("created",at,None,None))?;
            history::lease_transition(tx, &issue.id, core_before, "created", None, None, None)?;
            history::transition(tx, &issue.id, core_before, history::Transition {
                kind: "created", field: "state_override", before: Value::Null, after: Value::Null, run_id: None,
            })?;
            Card::read(tx,&issue.id)?.view(tx)
        })
    }

    pub fn claim(&self, actor: &str, id: &str) -> Result<TaskView> {
        self.write("board-claim", actor, |tx| {
            reap_expired(tx)?;
            Ok(tx.savepoint(|tx| claim_task(tx, actor, id)))
        })?
    }

    pub fn update(&self, actor: &str, args: UpdateArgs) -> Result<TaskView> {
        let id = args.task_id.as_str();
        let mut links = references(&args.memory_session, &args.memory_id, &args.git_commit)?;
        if let Some(goal) = &args.goal {
            if !goal.goal_id.strip_prefix("g-").is_some_and(|id| {
                id.len() == 12
                    && id
                        .bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            }) || goal.revision == 0
            {
                return Err(Error::invalid("Invalid versioned GOAL reference"));
            }
            identifier(&goal.criterion_id)?;
            links.insert("goal".into(), serde_json::to_value(goal)?);
        }
        let note = if args.summary.is_empty() && matches!(args.action, Action::Heartbeat) {
            ""
        } else {
            shared_text(&args.summary, 1200)?
        };
        self.write("board-update",actor,|tx| {
            let card = Card::read(tx,id)?;
            let denied = || Error::invalid("No matching live claim for this client");
            let lease = tx.lease(id)?.filter(|lease| lease.holder == actor && !lease.is_expired(tx.now())).ok_or_else(denied)?;
            if history::active_run(tx.conn(),id,lease.token)? != args.run_id { return Err(denied()); }
            let at = seconds(tx.now());
            let core_before = tx.event_head()?;
            match args.action {
                Action::Heartbeat => {
                    let renewed = tx.heartbeat(id,Some(lease.token),Some(LEASE))?;
                    if renewed.expires_at != lease.expires_at {
                        history::lease_transition(tx,id,core_before,"renewed",Some(args.run_id),Some(lease.expires_at),Some(renewed.expires_at))?;
                    }
                    if !note.is_empty() || !links.is_empty() { history::handoff_comment(tx.conn(),id,actor,at,note,links)?; }
                }
                Action::Complete => {
                    let closed = tx.close_issue(id,&CloseOptions { reason: Some(note.into()), token: Some(lease.token), ..Default::default() })?;
                    tx.conn().execute("UPDATE teams_tasks SET failures=0,block_kind=NULL,block_recurrences=0 WHERE id=?1",[id])?;
                    history::end(tx.conn(),args.run_id,"done","completed",at,Some(note),json!(links))?;
                    history::attempt_transition(tx,id,core_before,args.run_id,"completed",Some("running"))?;
                    history::event(tx.conn(),id,Event::new("completed",at,Some(args.run_id),None))?;
                    history::lease_transition(tx,id,core_before,"completed",Some(args.run_id),Some(lease.expires_at),None)?;
                    for child in closed.unblocked {
                        if Card::read(tx,&child.id)?.view(tx)?.status == "ready" {
                            history::event(tx.conn(),&child.id,Event::new("promoted",at,None,None))?;
                        }
                    }
                }
                Action::Block => {
                    tx.release(id,&ReleaseOptions { token: Some(lease.token), ..Default::default() })?;
                    let recurrences: i64 = tx.conn().query_row(
                        "UPDATE teams_tasks SET block_recurrences=CASE WHEN block_kind='needs_input' THEN block_recurrences+1 ELSE 1 END,
                         block_kind='needs_input' WHERE id=?1 RETURNING block_recurrences",[id],|r|r.get(0),
                    )?;
                    let kind = if recurrences >= 2 {
                        tx.conn().execute("UPDATE teams_tasks SET state_override='triage' WHERE id=?1",[id])?;
                        history::transition(tx,id,core_before,history::Transition {
                            kind: "block_loop_detected", field: "state_override", before: json!(card.state_override),
                            after: json!("triage"), run_id: Some(args.run_id),
                        })?;
                        "block_loop_detected"
                    } else { "blocked" };
                    set_status(tx,id,Status::Blocked)?;
                    history::end(tx.conn(),args.run_id,"blocked","blocked",at,Some(note),Value::Null)?;
                    history::attempt_transition(tx,id,core_before,args.run_id,kind,Some("running"))?;
                    history::event(tx.conn(),id,Event::new(kind,at,Some(args.run_id),None))?;
                    history::lease_transition(tx,id,core_before,kind,Some(args.run_id),Some(lease.expires_at),None)?;
                    if !links.is_empty() {history::handoff_comment(tx.conn(),id,actor,at,note,links)?;}
                }
            }
            Card::read(tx,id)?.view(tx)
        })
    }

    pub fn reap(&self) -> Result<()> {
        self.write("board-reclaim", SERVICE_ACTOR, reap_expired)
    }
}

fn claim_task(tx: &mut WriteCtx<'_>, actor: &str, id: &str) -> Result<TaskView> {
    let card = Card::read(tx, id)?;
    if card.legacy_assignee.is_some() {
        return Err(Error::invalid("This task has a native Hermes assignment"));
    }
    if let Some(lease) = tx.lease(id)?
        && lease.holder == actor
        && !lease.is_expired(tx.now())
    {
        return card.view(tx);
    }
    if card.state_override.is_some() {
        return Err(Error::invalid(
            "Task is already owned or its dependencies are open",
        ));
    }
    let core_before = tx.event_head()?;
    let claim = tx.claim(
        id,
        &ClaimOptions {
            ttl: Some(LEASE),
            ..Default::default()
        },
    )?;
    let at = seconds(tx.now());
    let run_id = history::start(tx.conn(), id, actor, claim.lease.token, at)?;
    history::event(
        tx.conn(),
        id,
        Event::new("claimed", at, Some(run_id), Some(actor)),
    )?;
    history::lease_transition(
        tx,
        id,
        core_before,
        "claimed",
        Some(run_id),
        None,
        Some(claim.lease.expires_at),
    )?;
    history::attempt_transition(tx, id, core_before, run_id, "claimed", None)?;
    Card::read(tx, id)?.view(tx)
}

fn reap_expired(tx: &mut WriteCtx<'_>) -> Result<()> {
    let at = seconds(tx.now());
    let core_before = tx.event_head()?;
    for previous in tx.reclaim_expired(&ReclaimOptions::default())? {
        let id = previous.issue_id.as_str();
        let run_id = history::reclaimed(tx.conn(), &previous, at)?;
        history::attempt_transition(tx, id, core_before, run_id, "reclaimed", Some("running"))?;
        history::lease_transition(
            tx,
            id,
            core_before,
            "reclaimed",
            Some(run_id),
            Some(previous.expired_at),
            None,
        )?;
        let failures: i64 = tx.conn().query_row(
            "UPDATE teams_tasks SET failures=failures+1 WHERE id=?1 RETURNING failures",
            [id],
            |r| r.get(0),
        )?;
        if failures >= FAILURE_LIMIT {
            set_status(tx, id, Status::Blocked)?;
            history::event(tx.conn(), id, Event::new("gave_up", at, Some(run_id), None))?;
        }
    }
    Ok(())
}

fn new_id() -> String {
    format!("t_{}", &uuid::Uuid::new_v4().simple().to_string()[..8])
}

fn set_status(tx: &mut WriteCtx<'_>, id: &str, status: Status) -> Result<()> {
    tx.update_issue(
        id,
        &IssuePatch {
            status: Some(status),
            ..Default::default()
        },
        &Guard::default(),
        false,
    )?;
    Ok(())
}

#[cfg(test)]
mod tests;
