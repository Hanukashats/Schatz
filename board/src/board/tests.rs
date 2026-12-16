use super::*;
use bd_core::{Clock, ManualClock};
use std::path::PathBuf;

struct TestBoard {
    board: Board,
    root: PathBuf,
    clock: Arc<ManualClock>,
}

impl TestBoard {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!("teams-test-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir(&root).unwrap();
        let clock = Arc::new(ManualClock::new(Timestamp::from_millis(1_700_000_000_000)));
        let options = OpenOptions {
            clock: clock.clone(),
            ..OpenOptions::default()
        };
        let board = Board::open(&root.join("bd.db"), options).unwrap();
        Self { board, root, clock }
    }

    fn card(&self, key: &str, parents: Vec<String>) -> TaskView {
        self.board
            .create(
                "writer",
                CreateArgs {
                    title: key.into(),
                    details: "Example".into(),
                    request_key: key.replace(' ', "-"),
                    parents: Some(parents),
                },
            )
            .unwrap()
    }
}

impl Drop for TestBoard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn complete(id: &str, run_id: i64) -> UpdateArgs {
    UpdateArgs {
        task_id: id.into(),
        run_id,
        action: Action::Complete,
        summary: "Synthetic handoff".into(),
        memory_session: "session-example".into(),
        memory_id: String::new(),
        git_commit: "c".repeat(40),
        goal: None,
    }
}

#[test]
fn blocked_child_is_promoted_and_completion_is_atomic() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let root = fixture.card("root", vec![]);
    let child = fixture.card("child", vec![root.id.clone()]);
    assert_eq!(child.status, "todo");
    assert!(b.claim("writer", &child.id).is_err());
    let claim = b.claim("writer", &root.id).unwrap();
    let run = claim.run_id.unwrap();
    assert_eq!(b.claim("writer", &root.id).unwrap().run_id, Some(run));
    assert!(b.update("reviewer", complete(&root.id, run)).is_err());
    // Inject a transaction failure after the engine closes the issue and before the run is committed.
    b.write("fault-fixture","tester",|tx| {
        tx.conn().execute_batch("CREATE TEMP TRIGGER fail_once BEFORE UPDATE ON teams_runs BEGIN SELECT RAISE(ABORT,'fixture rollback'); END;")?;
        Ok(())
    }).unwrap();
    assert!(b.update("writer", complete(&root.id, run)).is_err());
    assert_eq!(b.get(&root.id).unwrap()["status"], "running");
    assert_eq!(b.get(&child.id).unwrap()["status"], "todo");
    b.write("remove-fault", "tester", |tx| {
        tx.conn().execute_batch("DROP TRIGGER fail_once")?;
        Ok(())
    })
    .unwrap();
    assert_eq!(
        b.update("writer", complete(&root.id, run)).unwrap().status,
        "done"
    );
    assert_eq!(b.get(&child.id).unwrap()["status"], "ready");
    assert_eq!(
        b.get(&root.id).unwrap()["runs"][0]["references"]["agentMemory"]["sessionId"],
        "session-example"
    );
}

#[test]
fn expiry_reclaims_fences_and_stops_retry_loop() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let card = fixture.card("reclaim", vec![]);
    let first = b.claim("writer", &card.id).unwrap().run_id.unwrap();
    fixture.clock.advance(LEASE);
    let new = b.claim("reviewer", &card.id).unwrap().run_id.unwrap();
    assert_ne!(first, new);
    assert!(b.update("writer", complete(&card.id, first)).is_err());
    fixture.clock.advance(LEASE);
    assert!(b.claim("writer", &card.id).is_err());
    assert_eq!(b.get(&card.id).unwrap()["status"], "blocked");
    assert_eq!(b.get(&card.id).unwrap()["runs"][1]["outcome"], "reclaimed");
}

fn history_page(
    board: &Board,
    actor: &str,
    task: &str,
    limit: usize,
    cursor: Option<String>,
) -> Result<Value> {
    board.history(
        actor,
        HistoryArgs {
            task_id: task.into(),
            limit,
            cursor,
            stream: Default::default(),
        },
    )
}

fn snapshot(board: &Board, task: &str, point: Value) -> Result<Value> {
    board.as_of(serde_json::from_value(json!({"task_id": task, "at": point})).unwrap())
}

fn rename(board: &Board, task: &str, title: &str) {
    board
        .write("rename-fixture", "tester", |tx| {
            tx.update_issue(
                task,
                &IssuePatch {
                    title: Some(title.into()),
                    ..Default::default()
                },
                &Guard::default(),
                false,
            )?;
            Ok(())
        })
        .unwrap()
}

fn head(board: &Board) -> i64 {
    board.read(|db| db.event_head()).unwrap()
}

#[test]
fn history_pages_keep_the_initial_head_and_reject_invalidated_cursors() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let task = fixture.card("chronology", vec![]).id;
    let other = fixture.card("other", vec![]).id;
    for index in 1..120 {
        rename(b, &task, &format!("Changed {index}"));
    }
    let initial_head = head(b);
    let mut page = history_page(b, "writer", &task, 17, None).unwrap();
    let first_cursor = page["next_cursor"].as_str().unwrap().to_string();
    assert!(history_page(b, "reviewer", &task, 17, Some(first_cursor.clone())).is_err());
    assert!(history_page(b, "writer", &other, 17, Some(first_cursor.clone())).is_err());
    rename(b, &task, "Added after first page");
    let mut seqs = Vec::new();
    loop {
        assert!(serde_json::to_vec(&page).unwrap().len() < 5_000);
        seqs.extend(
            page["events"]
                .as_array()
                .unwrap()
                .iter()
                .map(|row| row["seq"].as_i64().unwrap()),
        );
        let Some(cursor) = page["next_cursor"].as_str() else {
            break;
        };
        page = history_page(b, "writer", &task, 17, Some(cursor.into())).unwrap();
    }
    assert_eq!(seqs.len(), 120);
    assert!(seqs.windows(2).all(|pair| pair[0] < pair[1]));
    assert_eq!(seqs.last(), Some(&initial_head));

    // Reopening, including after a restore to the same event numbers, expires cursors.
    let reopened = Board::open(&fixture.root.join("bd.db"), OpenOptions::default()).unwrap();
    assert!(history_page(&reopened, "writer", &task, 17, Some(first_cursor.clone())).is_err());
    drop(reopened);
    let floor = seqs[80];
    b.write("prune-fixture", "tester", |tx| {
        tx.conn()
            .execute("DELETE FROM events WHERE seq < ?1", [floor])?;
        Ok(())
    })
    .unwrap();
    assert!(history_page(b, "writer", &task, 17, Some(first_cursor)).is_err());
    let page = history_page(b, "writer", &task, 30, None).unwrap();
    assert_eq!(page["coverage"]["retained_from"], floor);
    assert_eq!(page["events"][0]["seq"], floor);
    let last = history_page(
        b,
        "writer",
        &task,
        30,
        page["next_cursor"].as_str().map(str::to_string),
    )
    .unwrap();
    assert_eq!(
        last["events"].as_array().unwrap().last().unwrap()["seq"],
        initial_head + 1
    );
    let unknown = snapshot(b, &task, json!({"seq": 0})).unwrap();
    assert_eq!(unknown["existence"], "unknown");
    assert_eq!(unknown["fields"], json!({}));
}

#[test]
fn as_of_follows_commit_order_when_the_clock_moves_back() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let start = Timestamp::parse_rfc3339("2026-12-09T10:00:00Z").unwrap();
    fixture.clock.set(start);
    let task = fixture.card("First", vec![]).id;
    let first = head(b);
    fixture.clock.set(start.plus(Duration::from_secs(300)));
    rename(b, &task, "Second");
    fixture.clock.set(start.plus(Duration::from_secs(120)));
    rename(b, &task, "Third");
    let at = snapshot(b, &task, json!({"time": "2026-12-09T12:03:00+02:00"})).unwrap();
    assert_eq!(at["resolved_seq"], first);
    assert_eq!(at["fields"]["core.title"]["value"], "First");
    assert_eq!(
        at["fields"]["core.assignee"],
        json!({"quality": "known", "value": null})
    );
    assert_eq!(at["fields"]["teams.state_override"]["quality"], "known");
    assert!(at["fields"]["teams.state_override"]["value"].is_null());
    assert_eq!(
        snapshot(b, &task, json!({"seq": first - 1})).unwrap()["existence"],
        "absent"
    );
    assert!(snapshot(b, &task, json!({"time": "2026-12-09T10:03:00"})).is_err());
    assert!(
        serde_json::from_value::<AsOfArgs>(
            json!({"task_id": task, "at": {"seq": 1, "time": "2026-12-09T10:03:00Z"}})
        )
        .is_err()
    );
}

#[test]
fn as_of_inside_completion_uses_the_preceding_transaction() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let parent = fixture.card("Parent", vec![]).id;
    let first = fixture.card("First child", vec![parent.clone()]).id;
    let second = fixture.card("Second child", vec![parent.clone()]).id;
    let run = b.claim("writer", &parent).unwrap().run_id.unwrap();
    let before = head(b);
    b.update("writer", complete(&parent, run)).unwrap();
    assert_eq!(head(b), before + 3);
    let inside = json!({"seq": before + 2});
    let after = json!({"seq": before + 3});
    let parent_before = snapshot(b, &parent, inside.clone()).unwrap();
    assert_eq!(parent_before["resolved_seq"], before);
    assert_eq!(
        parent_before["fields"]["core.status"]["value"],
        "in_progress"
    );
    assert_eq!(
        snapshot(b, &parent, after.clone()).unwrap()["fields"]["core.status"]["value"],
        "closed"
    );
    for child in [&first, &second] {
        let child_before = snapshot(b, child, inside.clone()).unwrap();
        let child_after = snapshot(b, child, after.clone()).unwrap();
        assert_eq!(child_before["resolved_seq"], before);
        assert_eq!(
            child_before["fields"]["core.blocked_by_dependencies"]["value"],
            true
        );
        assert_eq!(
            child_after["fields"]["core.blocked_by_dependencies"]["value"],
            false
        );
    }
}

#[test]
fn history_and_snapshot_exclude_outside_board_cards_and_payloads() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let task = fixture.card("Same title", vec![]).id;
    let foreign = b
        .write("foreign-fixture", "tester", |tx| {
            let other = tx.create_issue(NewIssue {
                id: Some("foreign-secret".into()),
                title: "Same title".into(),
                ..Default::default()
            })?;
            tx.add_dependency(&task, &other.id, DepType::Blocks, None)?;
            Ok(other.id)
        })
        .unwrap();
    let page = history_page(b, "writer", &task, 30, None).unwrap();
    assert!(!page.to_string().contains(&foreign));
    let value = snapshot(b, &task, json!({"seq": head(b)})).unwrap();
    assert!(!value.to_string().contains(&foreign));
    assert_eq!(value["fields"]["core.visible_parents"]["value"], json!([]));
    let denied = |id| {
        history_page(b, "writer", id, 30, None)
            .unwrap_err()
            .to_string()
    };
    assert_eq!(denied(&foreign), denied("missing"));
    assert_eq!(
        snapshot(b, &foreign, json!({"seq": 0}))
            .unwrap_err()
            .to_string(),
        snapshot(b, "missing", json!({"seq": 0}))
            .unwrap_err()
            .to_string()
    );
}

#[test]
fn bulk_removal_discloses_only_a_previously_registered_card() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let task = "registered";
    let foreign = "foreign-secret";
    b.write("purge-fixture", "tester", |tx| {
        for id in [task, foreign] {
            tx.create_issue(NewIssue {
                id: Some(id.into()),
                title: "Same title".into(),
                ephemeral: true,
                ..Default::default()
            })?;
            if id == task {
                tx.conn().execute(
                    "INSERT INTO teams_tasks(id,created_at) VALUES(?1,0)",
                    [task],
                )?;
            }
            tx.close_issue(id, &CloseOptions::default())?;
        }
        Ok(())
    })
    .unwrap();
    let before = head(b);
    assert_eq!(
        snapshot(b, task, json!({"seq": before})).unwrap()["existence"],
        "present"
    );
    b.write("purge-fixture", "tester", |tx| {
        assert_eq!(tx.purge_ephemeral(None, false)?.deleted.len(), 2);
        Ok(())
    })
    .unwrap();
    let removed = head(b);
    let page = history_page(b, "writer", task, 30, None).unwrap();
    assert_eq!(page["coverage"]["removal_only"], true);
    assert_eq!(page["events"].as_array().unwrap().len(), 1);
    assert_eq!(page["events"][0]["kind"], "deleted");
    assert_eq!(page["events"][0]["seq"], removed);
    assert!(!page.to_string().contains(foreign));
    assert!(history_page(b, "writer", foreign, 30, None).is_err());
    assert_eq!(
        snapshot(b, task, json!({"seq": before})).unwrap()["existence"],
        "unknown"
    );
    assert_eq!(
        snapshot(b, task, json!({"seq": removed})).unwrap()["existence"],
        "absent"
    );
    b.write("prune-fixture", "tester", |tx| {
        tx.conn()
            .execute("DELETE FROM events WHERE seq <= ?1", [removed])?;
        assert_eq!(
            tx.conn()
                .query_row("SELECT COUNT(*) FROM teams_history_removals", [], |row| row
                    .get::<_, i64>(0))?,
            0
        );
        Ok(())
    })
    .unwrap();
    assert!(history_page(b, "writer", task, 30, None).is_err());
}

#[test]
fn synthetic_import_does_not_replace_unknown_legacy_history_with_absence() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let id = "legacy";
    let before = head(b);
    b.write("import-fixture", "agent-teams-import", |tx| {
        tx.create_issue(NewIssue {
            id: Some(id.into()),
            title: "Imported card".into(),
            ..Default::default()
        })?;
        tx.conn()
            .execute("INSERT INTO teams_tasks(id,created_at) VALUES (?1,0)", [id])?;
        Ok(())
    })
    .unwrap();
    assert_eq!(
        snapshot(b, id, json!({"seq": before})).unwrap()["existence"],
        "unknown"
    );
    assert_eq!(
        snapshot(b, id, json!({"seq": head(b)})).unwrap()["existence"],
        "present"
    );
    assert_eq!(
        history_page(b, "writer", id, 30, None).unwrap()["events"][0]["kind"],
        "imported"
    );
}

#[test]
fn reclaim_remains_in_history_even_when_the_new_claim_fails() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let a = fixture.card("A", vec![]).id;
    let b_id = fixture.card("B", vec![]).id;
    b.claim("writer", &a).unwrap();
    fixture.clock.advance(Duration::from_secs(60));
    b.claim("reviewer", &b_id).unwrap();
    let before = b.get(&b_id).unwrap();
    fixture.clock.advance(LEASE - Duration::from_secs(50));
    let between = fixture.clock.now();
    fixture.clock.advance(Duration::from_secs(1));
    assert!(b.claim("writer", &b_id).is_err());
    assert_eq!(b.get(&b_id).unwrap(), before);
    let page = history_page(b, "writer", &a, 30, None).unwrap();
    let reclaimed = page["events"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|row| row["kind"] == "reclaimed")
        .collect::<Vec<_>>();
    assert_eq!(reclaimed.len(), 1);
    assert!(
        Timestamp::parse_rfc3339(reclaimed[0]["lease_expires_at"].as_str().unwrap()).unwrap()
            < between
    );
    let old = snapshot(b, &a, json!({"time": between})).unwrap();
    assert_eq!(old["fields"]["core.status"]["value"], "in_progress");
    assert_eq!(
        old["fields"]["teams.lease_until"]["value"],
        reclaimed[0]["lease_expires_at"]
    );
    assert_eq!(old["fields"]["teams.lease_expired"]["value"], true);
    assert_eq!(
        snapshot(b, &a, json!({"seq": head(b)})).unwrap()["fields"]["core.status"]["value"],
        "open"
    );
}

#[test]
fn as_of_distinguishes_heartbeat_from_the_last_core_commit() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let id = fixture.card("Lease history", vec![]).id;
    let claim = b.claim("writer", &id).unwrap();
    let claim_seq = head(b);
    let initial_expiry = fixture.clock.now().plus(LEASE);
    fixture.clock.advance(Duration::from_secs(60));
    let renewed_at = fixture.clock.now();
    let mut args = complete(&id, claim.run_id.unwrap());
    args.action = Action::Heartbeat;
    b.update("writer", args).unwrap();
    assert_eq!(head(b), claim_seq);
    assert_eq!(
        snapshot(b, &id, json!({"seq": claim_seq})).unwrap()["fields"]["teams.lease_until"]["value"],
        json!(initial_expiry)
    );
    assert_eq!(
        snapshot(b, &id, json!({"time": renewed_at})).unwrap()["fields"]["teams.lease_until"]["value"],
        json!(renewed_at.plus(LEASE))
    );
}

#[test]
fn failed_transition_rolls_back_heartbeat_and_handoff() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let id = fixture.card("Atomic lease", vec![]).id;
    let claimed = b.claim("writer", &id).unwrap();
    let before = b.get(&id).unwrap();
    fixture.clock.advance(Duration::from_secs(60));
    b.write("fault-fixture", "tester", |tx| {
        tx.conn().execute_batch(
            "CREATE TEMP TRIGGER fail_renewal BEFORE INSERT ON teams_transitions
             WHEN NEW.kind='renewed' BEGIN SELECT RAISE(ABORT,'fixture transition failure'); END;",
        )?;
        Ok(())
    })
    .unwrap();
    let mut args = complete(&id, claimed.run_id.unwrap());
    args.action = Action::Heartbeat;
    assert!(b.update("writer", args).is_err());
    assert_eq!(b.get(&id).unwrap(), before);
}

#[test]
fn teams_streams_page_all_attempts_and_comments_without_changing_get() {
    let fixture = TestBoard::new();
    let board = &fixture.board;
    let id = fixture.card("Many entries", vec![]).id;
    board
        .write("legacy-fixture", "tester", |tx| {
            for i in 1..=17 {
                history::import_run(
                    tx.conn(),
                    &id,
                    history::Run {
                        id: i,
                        owner: Some("writer".into()),
                        status: "done".into(),
                        started_at: i,
                        ended_at: Some(i + 1),
                        outcome: Some("completed".into()),
                        summary: Some(format!("Attempt {i}")),
                        references: Value::Null,
                    },
                )?;
                history::append_comment(
                    tx.conn(),
                    &id,
                    history::Comment {
                        author: Some("writer".into()),
                        at: i,
                        body: format!("Comment {i}"),
                    },
                )?;
            }
            history::observe_existing_attempts(tx)
        })
        .unwrap();
    let old = board.get(&id).unwrap();
    assert_eq!(old["runs"].as_array().unwrap().len(), 15);
    assert_eq!(old["runs"][14]["id"], 15);
    assert_eq!(old["comments"].as_array().unwrap().len(), 15);
    assert_eq!(old["comments"][0]["body"], "Comment 3");
    for (stream, field) in [("comments", "body"), ("attempts", "after")] {
        let query = |cursor: Option<String>| {
            serde_json::from_value(json!({"task_id":id,"limit":5,"stream":stream,"cursor":cursor}))
                .unwrap()
        };
        let mut page = board.history("writer", query(None)).unwrap();
        let wrong: HistoryArgs = serde_json::from_value(
            json!({"task_id":id,"stream":"core","cursor":page["next_cursor"]}),
        )
        .unwrap();
        assert!(board.history("writer", wrong).is_err());
        let mut all = Vec::new();
        loop {
            all.extend(page["events"].as_array().unwrap().iter().cloned());
            let Some(cursor) = page["next_cursor"].as_str() else {
                break;
            };
            page = board
                .history("writer", query(Some(cursor.to_string())))
                .unwrap();
        }
        assert_eq!(all.len(), 17);
        assert!(!all[16][field].is_null());
        if stream == "attempts" {
            assert_eq!(all[16]["kind"], "observed");
            assert_eq!(all[16]["after"]["run_id"], 17);
        }
    }
}

#[test]
fn distinct_memory_and_goal_links_reach_attempts_stream() {
    let fixture = TestBoard::new();
    let b = &fixture.board;
    let task = fixture.card("Example link", vec![]).id;
    let run = b.claim("writer", &task).unwrap().run_id.unwrap();
    let mut args = complete(&task, run);
    args.memory_session.clear();
    args.memory_id = "mem_fixture".into();
    args.goal = Some(GoalReference {
        goal_id: "g-0123456789ab".into(),
        criterion_id: "T".into(),
        revision: 2,
    });
    b.update("writer", args).unwrap();
    let page = b
        .history(
            "writer",
            serde_json::from_value(json!({"task_id":task, "stream":"attempts"})).unwrap(),
        )
        .unwrap();
    let row = page["events"].as_array().unwrap().last().unwrap();
    let refs = &row["after"]["references"];
    assert_eq!(
        refs["agentMemory"],
        json!({"project":project(),"memoryId":"mem_fixture"})
    );
    assert_eq!(refs["goal"]["revision"], 2);
    assert_eq!(refs["git"]["sha"], "c".repeat(40));
    let both = references("session", "mem_fixture", "").unwrap();
    assert_eq!(both["agentMemory"]["sessionId"], "session");
    assert_eq!(both["agentMemory"]["memoryId"], "mem_fixture");
    assert!(references("", "invalid id", "").is_err());
}
