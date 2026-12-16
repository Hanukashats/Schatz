mod board;
mod history;
mod import;

use std::{
    collections::BTreeMap,
    env,
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    path::PathBuf,
    sync::Arc,
    time::Duration,
};

use axum::{
    Router,
    extract::{Request, State},
    http::{Method, StatusCode, header, request::Parts},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::get,
};
use board::{AsOfArgs, Board, CreateArgs, HistoryArgs, ListArgs, TaskArgs, UpdateArgs};
use rmcp::{
    ServerHandler,
    handler::server::{router::tool::ToolRouter, tool::Extension, wrapper::Parameters},
    model::{CallToolResult, ContentBlock, Implementation, ServerCapabilities, ServerConfig},
    tool, tool_handler, tool_router,
    transport::streamable_http_server::{
        StreamableHttpServerConfig, StreamableHttpService, session::local::LocalSessionManager,
    },
};
use serde::Serialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

#[derive(Clone)]
struct Principal(String);

type Registry = Arc<Vec<(Principal, [u8; 32])>>;

#[derive(Clone)]
struct BoardMcp {
    board: Board,
    tool_router: ToolRouter<Self>,
}

#[tool_router]
impl BoardMcp {
    fn new(board: Board) -> Self {
        Self {
            board,
            tool_router: Self::tool_router(),
        }
    }

    #[tool(description = "Read current shared work, dependencies, claim owners and lease expiry.")]
    async fn board_list(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<ListArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, actor| board.list(&actor, args))
            .await
    }

    #[tool(description = "Read a task, recent events, handoff references and run history.")]
    async fn board_get(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<TaskArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, _| board.get(&args.task_id))
            .await
    }

    #[tool(
        description = "Read retained core events for one board card, oldest first. Use next_cursor to continue.",
        annotations(
            read_only_hint = true,
            destructive_hint = false,
            open_world_hint = false
        )
    )]
    async fn board_history(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<HistoryArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, actor| board.history(&actor, args))
            .await
    }

    #[tool(
        description = "Read confirmed fields of one board card after the last complete transaction at an RFC 3339 time or event sequence.",
        annotations(
            read_only_hint = true,
            destructive_hint = false,
            open_world_hint = false
        )
    )]
    async fn board_as_of(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<AsOfArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, _| board.as_of(args)).await
    }

    #[tool(
        description = "Register explicitly authorized shared work. Reuse the request key on retry."
    )]
    async fn board_create(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<CreateArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, actor| board.create(&actor, args))
            .await
    }

    #[tool(description = "Take ready work using a 15-minute lease. Only one client owns each run.")]
    async fn board_claim(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<TaskArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, actor| {
            board.claim(&actor, &args.task_id)
        })
        .await
    }

    #[tool(
        description = "Update your current run, optionally linking a memory_id, memory_session, git_commit and a versioned goal."
    )]
    async fn board_update(
        &self,
        Extension(parts): Extension<Parts>,
        Parameters(args): Parameters<UpdateArgs>,
    ) -> CallToolResult {
        self.run(parts, move |board, actor| board.update(&actor, args))
            .await
    }

    async fn run<T: Serialize + Send + 'static>(
        &self,
        parts: Parts,
        action: impl FnOnce(Board, String) -> bd_core::Result<T> + Send + 'static,
    ) -> CallToolResult {
        let Some(actor) = parts
            .extensions
            .get::<Principal>()
            .map(|principal| principal.0.clone())
        else {
            return error_result("unauthorized");
        };
        let board = self.board.clone();
        match tokio::task::spawn_blocking(move || action(board, actor)).await {
            Ok(Ok(result)) => serde_json::to_value(result)
                .map(CallToolResult::structured)
                .unwrap_or_else(|_| error_result("Board unavailable")),
            Ok(Err(bd_core::Error::Invalid(message))) => error_result(message),
            Ok(Err(error)) => error_result(error.code()),
            Err(_) => error_result("Board unavailable"),
        }
    }
}

#[tool_handler(router = self.tool_router)]
impl ServerHandler for BoardMcp {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(Implementation::new("agent-teams", "1.0.0"))
    }
}

fn error_result(message: impl Into<String>) -> CallToolResult {
    CallToolResult::error(vec![ContentBlock::text(message)])
}

fn registry(path: PathBuf) -> Result<Registry, Box<dyn std::error::Error>> {
    let parsed: BTreeMap<String, String> = serde_json::from_reader(std::fs::File::open(path)?)?;
    if parsed.is_empty() || parsed.len() > 32 {
        return Err("Invalid board principal registry".into());
    }
    let mut entries = Vec::with_capacity(parsed.len());
    for (name, text) in parsed {
        if name.is_empty()
            || name.len() > 48
            || !name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
            || text.len() != 64
            || !text
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err("Invalid board principal registry".into());
        }
        let mut digest = [0; 32];
        for (i, byte) in digest.iter_mut().enumerate() {
            *byte = u8::from_str_radix(&text[i * 2..i * 2 + 2], 16)?;
        }
        if entries.iter().any(|(_, known)| known == &digest) {
            return Err("Duplicate board token digest".into());
        }
        entries.push((Principal(name), digest));
    }
    Ok(Arc::new(entries))
}

async fn authorize(State(registry): State<Registry>, request: Request, next: Next) -> Response {
    if request.method() != Method::POST || request.headers().contains_key(header::ORIGIN) {
        return (
            StatusCode::NOT_FOUND,
            axum::Json(json!({"error":"not_found"})),
        )
            .into_response();
    }
    let token = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|header| header.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .filter(|t| {
            (32..=128).contains(&t.len())
                && t.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        });
    let mut principal = None;
    if let Some(token) = token {
        let given: [u8; 32] = Sha256::digest(token.as_bytes()).into();
        for (name, digest) in registry.iter() {
            if bool::from(given.ct_eq(digest)) {
                principal = Some(name.clone());
            }
        }
    }
    let Some(principal) = principal else {
        return (
            StatusCode::UNAUTHORIZED,
            axum::Json(json!({"error":"unauthorized"})),
        )
            .into_response();
    };
    let mut request = request;
    request.headers_mut().remove(header::AUTHORIZATION);
    request.extensions_mut().insert(principal);
    next.run(request).await
}

async fn healthz(State(board): State<Board>) -> impl IntoResponse {
    let ok = tokio::task::spawn_blocking(move || board.health())
        .await
        .is_ok_and(|result| result.is_ok());
    (
        if ok {
            StatusCode::OK
        } else {
            StatusCode::SERVICE_UNAVAILABLE
        },
        axum::Json(json!({"ok":ok})),
    )
}

fn probe(addr: SocketAddr) -> std::io::Result<()> {
    let timeout = Duration::from_secs(2);
    let mut connection = TcpStream::connect_timeout(&addr, timeout)?;
    connection.set_read_timeout(Some(timeout))?;
    connection.set_write_timeout(Some(timeout))?;
    connection
        .write_all(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")?;
    let mut status = [0; 12];
    connection.read_exact(&mut status)?;
    if &status == b"HTTP/1.1 200" {
        return Ok(());
    }
    Err(std::io::Error::other(
        "Board health endpoint did not return 200",
    ))
}

async fn shutdown() {
    use tokio::signal::unix::{SignalKind, signal};
    let mut terminate = match signal(SignalKind::terminate()) {
        Ok(signal) => signal,
        Err(_) => {
            let _ = tokio::signal::ctrl_c().await;
            return;
        }
    };
    tokio::select! { _ = terminate.recv() => {}, _ = tokio::signal::ctrl_c() => {} }
}

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args().skip(1);
    if let Some(command) = args.next() {
        if command != "probe" {
            return Err("Expected 'probe' or no arguments".into());
        }
        probe(
            args.next()
                .as_deref()
                .unwrap_or("127.0.0.1:18473")
                .parse()?,
        )?;
        return Ok(());
    }
    let principals = registry(PathBuf::from(env::var("TEAMS_PRINCIPALS")?))?;
    let db = PathBuf::from(env::var("TEAMS_DB")?);
    let board = Board::open(
        &db,
        bd_core::OpenOptions {
            durability: Some(bd_core::Durability::Full),
            ..Default::default()
        },
    )?;
    if let Some(file) = env::var_os("TEAMS_IMPORT") {
        let receipt = import::load(&board, &PathBuf::from(file))?;
        println!("{}", serde_json::to_string(&receipt)?);
    }
    let service_board = board.clone();
    let service = StreamableHttpService::new(
        move || Ok(BoardMcp::new(service_board.clone())),
        Arc::new(LocalSessionManager::default()),
        StreamableHttpServerConfig::default()
            .with_allowed_hosts(["localhost", "127.0.0.1", "::1", "agent-teams", "board"])
            .with_max_request_body_bytes(24_000)
            .with_legacy_session_mode(false)
            .with_json_response(true),
    );
    let mcp = Router::new()
        .route_service("/mcp", service)
        .route_layer(middleware::from_fn_with_state(principals, authorize));
    let app = Router::new()
        .route("/healthz", get(healthz))
        .with_state(board.clone())
        .merge(mcp);
    let listener = tokio::net::TcpListener::bind(
        env::var("TEAMS_BIND").unwrap_or_else(|_| "127.0.0.1:18473".into()),
    )
    .await?;
    tokio::spawn(async move {
        let mut interval = tokio::time::interval(Duration::from_secs(30));
        interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            interval.tick().await;
            let board = board.clone();
            if !tokio::task::spawn_blocking(move || board.reap())
                .await
                .is_ok_and(|result| result.is_ok())
            {
                eprintln!("Agent Teams lease cleanup failed");
            }
        }
    });
    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown())
        .await?;
    Ok(())
}
