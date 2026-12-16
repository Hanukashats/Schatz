use std::{collections::HashMap, path::Path};

use bd_core::{CloseOptions, DepType, Error, NewIssue, Result, Status};
use rusqlite::{OptionalExtension, params};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::{
    board::{Board, TaskView, project},
    history::{self, Comment, Event, Run},
};

#[derive(Deserialize)]
struct Snapshot {
    schema: u8,
    project: String,
    tasks: Vec<SnapshotTask>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct SnapshotTask {
    #[serde(flatten)]
    card: TaskView,
    details: Option<String>,
    result: Option<String>,
    request_key: Option<String>,
    failures: i64,
    block_kind: Option<String>,
    block_recurrences: i64,
    events: Vec<Event>,
    runs: Vec<Run>,
    comments: Vec<Comment>,
}

#[derive(Serialize)]
pub struct ImportReceipt {
    tasks: usize,
    edges: usize,
    runs: usize,
    events: usize,
    comments: usize,
    reused: bool,
    source_sha256: String,
}

fn legacy_state(value: &str, blocked_by_parent: bool) -> Result<(Status, Option<&str>)> {
    Ok(match value {
        "done" | "ready" => (Status::Open, None),
        "todo" if blocked_by_parent => (Status::Open, None),
        "blocked" => (Status::Blocked, None),
        // These Hermes lanes are visible but require their native operator actions.
        "todo" | "scheduled" | "review" | "triage" | "archived" => (Status::Deferred, Some(value)),
        _ => {
            return Err(Error::invalid(
                "Snapshot contains an active or unsupported task state",
            ));
        }
    })
}

pub fn load(board: &Board, path: &Path) -> Result<ImportReceipt> {
    let bytes = std::fs::read(path).map_err(|_| Error::invalid("Cannot read Hermes snapshot"))?;
    let digest: String = Sha256::digest(&bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let snapshot: Snapshot = serde_json::from_slice(&bytes)?;
    if snapshot.schema != 1 || snapshot.project != project() {
        return Err(Error::invalid(
            "Snapshot schema or project does not match this board",
        ));
    }
    let tasks = snapshot.tasks;
    let mut receipt = ImportReceipt {
        tasks: tasks.len(),
        edges: 0,
        runs: 0,
        events: 0,
        comments: 0,
        reused: false,
        source_sha256: digest,
    };
    let statuses = tasks
        .iter()
        .map(|task| (task.card.id.clone(), task.card.status.clone()))
        .collect::<HashMap<_, _>>();
    if statuses.len() != tasks.len() {
        return Err(Error::invalid("Snapshot contains duplicate task IDs"));
    }
    for task in &tasks {
        receipt.edges += task.card.parents.len();
        receipt.runs += task.runs.len();
        receipt.events += task.events.len();
        receipt.comments += task.comments.len();
        if task.card.run_id.is_some()
            || task.card.lease_until.is_some()
            || task.runs.iter().any(|run| run.ended_at.is_none())
        {
            return Err(Error::invalid(
                "Drain active Hermes attempts before importing",
            ));
        }
        if task
            .card
            .parents
            .iter()
            .any(|parent| !statuses.contains_key(parent))
        {
            return Err(Error::invalid(
                "Snapshot contains a dependency outside the board",
            ));
        }
    }
    board.write("import-hermes", "agent-teams-import", |tx| {
        let last: Option<String> = tx
            .conn()
            .query_row("SELECT json_sha256 FROM teams_import WHERE id=1", [], |r| {
                r.get(0)
            })
            .optional()?;
        if last.as_deref() == Some(receipt.source_sha256.as_str()) {
            receipt.reused = true;
            return Ok(());
        }
        if last.is_some()
            || tx
                .conn()
                .query_row("SELECT EXISTS(SELECT 1 FROM issues)", [], |r| {
                    r.get::<_, bool>(0)
                })?
        {
            return Err(Error::invalid(
                "A different snapshot requires a fresh workspace",
            ));
        }
        for task in &tasks {
            let blocked_by_parent = task.card.parents.iter().any(|id| statuses[id] != "done");
            if task.card.status == "ready" && blocked_by_parent {
                return Err(Error::invalid(
                    "A ready task has an unfinished Hermes parent",
                ));
            }
            let (native, fixed) = legacy_state(&task.card.status, blocked_by_parent)?;
            let created = tx.create_issue(NewIssue {
                id: Some(task.card.id.clone()),
                title: task.card.title.clone(),
                description: task.details.clone().unwrap_or_default(),
                status: Some(native),
                ..Default::default()
            })?;
            if created.title != task.card.title {
                return Err(Error::invalid("bd-sync would normalize a legacy title"));
            }
            tx.conn().execute(
                "INSERT INTO teams_tasks
                 (id,created_by,created_at,legacy_assignee,state_override,has_details,result,request_key,failures,block_kind,block_recurrences)
                 VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
                params![task.card.id,task.card.created_by,task.card.created_at,task.card.assignee,fixed,
                    task.details.is_some(),task.result,task.request_key,task.failures,task.block_kind,task.block_recurrences],
            )?;
            if task.card.status == "done" {
                tx.close_issue(
                    &task.card.id,
                    &CloseOptions {
                        reason: Some("Imported from Hermes Kanban".into()),
                        ..Default::default()
                    },
                )?;
            }
        }
        for task in tasks {
            let id = &task.card.id;
            for parent in &task.card.parents {
                tx.add_dependency(id, parent, DepType::Blocks, None)?;
            }
            for run in task.runs {
                history::import_run(tx.conn(), id, run)?;
            }
            for event in task.events {
                history::event(tx.conn(), id, event)?;
            }
            for comment in task.comments {
                history::append_comment(tx.conn(), id, comment)?;
            }
        }
        history::observe_existing_attempts(tx)?;
        tx.conn().execute(
            "INSERT INTO teams_import(id,json_sha256) VALUES(1,?1)",
            [&receipt.source_sha256],
        )?;
        Ok(())
    })?;
    Ok(receipt)
}
