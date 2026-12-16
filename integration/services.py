"""Start isolated demo owners and use their normal APIs. No inherited service tokens."""

import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from sync_sources import Loopback, NoRedirect

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "demo"


def private(path, data):
    with open(
        path,
        "x",
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as f:
        f.write(data if isinstance(data, str) else json.dumps(data))
    return str(path)


def key():
    value = secrets.token_urlsafe(32)
    return value, hashlib.sha256(value.encode("ascii")).hexdigest()


@contextmanager
def process(work, cmd, health, config):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    clean = {
        "HOME": str(work),
        "PATH": os.environ["PATH"],
        "LC_ALL": "C.UTF-8",
        **config(port),
    }
    client = build_opener(ProxyHandler({}), NoRedirect())
    child = subprocess.Popen(cmd, cwd=work, env=clean, stdin=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 12
        while time.monotonic() < until:
            if child.poll() is not None:
                raise RuntimeError(
                    f"Local service exited with status {child.returncode}"
                )
            try:
                with client.open(endpoint + health, timeout=1) as response:
                    if response.status == 200 and child.poll() is None:
                        break
            except OSError:
                time.sleep(0.08)
        else:
            raise TimeoutError("Local service did not start")
        yield endpoint
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=4)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


@contextmanager
def owners(work, binary):
    token, digest = key()
    board_file = private(work / "board.token", token)
    principals = private(work / "board.json", {"writer": digest})
    token, digest = key()
    goal_file = private(work / "goal.token", token)
    auth = private(
        work / "goals.json",
        {
            digest: {
                "agent": "writer",
                "project": PROJECT,
                "write": True,
                "export": True,
                "project_read": True,
            }
        },
    )

    def board_env(port):
        return {
            "TEAMS_BIND": f"127.0.0.1:{port}",
            "TEAMS_PRINCIPALS": principals,
            "TEAMS_DB": str(work / "board.db"),
            "TEAMS_PROJECT": PROJECT,
        }

    def goal_env(port):
        return {
            "HOH_HTTP_PORT": str(port),
            "HOH_HTTP_HOST": "127.0.0.1",
            "HOH_HOME": str(work / "goals"),
            "HOH_CHRONOLOGY_AUTH_FILE": auth,
            "HOH_CHRONOLOGY_PROJECT": PROJECT,
        }

    with (
        process(work, [str(binary.resolve())], "/healthz", board_env) as board,
        process(
            work,
            [sys.executable, "-B", str(ROOT / "goal/server.py")],
            "/health",
            goal_env,
        ) as goal,
    ):
        yield Loopback(board, board_file), Loopback(goal, goal_file)


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", "-f", str(ROOT / "compose.yaml"), *args],
        cwd=ROOT,
        timeout=25,
        text=True,
    ).strip()


def memory(work):
    # Discover the port on our own Compose service, not an arbitrary base URL.
    address = compose("port", "memory", "3111")
    if not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", address):
        raise RuntimeError("The demo memory port must be bound to IPv4 loopback")
    endpoint = "http://" + address
    clients = []
    for actor, flags in [("writer", []), ("reader", ["--read-only"])]:
        token = compose(
            "exec",
            "-T",
            "--user",
            "node",
            "memory",
            "node",
            "/opt/agentmemory/issue-token.mjs",
            PROJECT,
            actor,
            *flags,
        )
        if not re.fullmatch(r"amv2\.[\w-]+\.[\w-]+", token):
            raise RuntimeError("Invalid credential format")
        clients.append(Loopback(endpoint, private(work / f"{actor}.token", token)))
    return clients


def remember(client, card, sha):
    # One dispatch only. A timeout does not establish that the write failed.
    result = client.request(
        "/agentmemory/mcp/call",
        {
            "name": "memory_save",
            "arguments": {
                "content": f"Ledger replay checked in {sha}. The duplicate event was counted once. Task {card}.",
                "type": "fact",
                "project": PROJECT,
                "visibility": "project",
                "concepts": "ledger, replay",
                "files": "examples/ledger.py",
                "workstreamId": card,
                "sourceEventId": f"{card}-check",
            },
        },
    )
    if result.get("isError"):
        raise RuntimeError("The scoped write was refused")
    body = json.loads(result["content"][0]["text"])
    if not body.get("success") or body["memory"].get("visibility") != "project":
        raise RuntimeError("Expected a visible project memory")
    return body["memory"]["id"]


def import_code(graph, reader):
    """Send only the demo's explicit, code-only Graphify selection to the demo container."""
    loaded = json.loads(
        subprocess.check_output(
            [
                "docker",
                "compose",
                "-f",
                str(ROOT / "compose.yaml"),
                "exec",
                "-T",
                "--user",
                "node",
                "memory",
                "node",
                "/opt/agentmemory/import-graphify.mjs",
            ],
            input=json.dumps(graph),
            text=True,
            cwd=ROOT,
            timeout=195,
        )
    )
    result = reader.request(
        "/agentmemory/mcp/call",
        {
            "name": "memory_graph_query",
            "arguments": {"query": "apply_event", "maxDepth": 2},
        },
    )
    if result.get("isError"):
        raise RuntimeError("Graph lookup failed")
    hits = json.loads(result["content"][0]["text"])["nodes"]
    if not any(
        n.get("name") == "apply_event()"
        and n.get("properties", {}).get("sourceFile") == "examples/ledger.py"
        for n in hits
    ):
        raise RuntimeError("The sample symbol was not readable through AgentMemory")
    return loaded
