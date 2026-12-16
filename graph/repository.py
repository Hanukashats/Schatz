"""Index explicitly selected Git blobs. Never walk the working tree or replace a shared index."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), "--literal-pathspecs", *args], timeout=30
    )


def head(repo):
    value = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    if not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("This board expects a SHA-1 Git repository")
    return value


def _snapshot(repo, revision, files, dest):
    if not files or len(files) > 40:
        raise ValueError("Select 1 to 40 tracked source files")
    for filename in files:
        path = PurePosixPath(filename)
        if (
            not path.parts
            or path.is_absolute()
            or path.as_posix() != filename
            or any(
                p.startswith(".") or p.lower() in {"secrets", "backups", "outbox"}
                for p in path.parts
            )
            or path.suffix
            not in {".py", ".rs", ".go", ".js", ".ts", ".java", ".c", ".cpp"}
            or not re.fullmatch(r"[a-zA-Z0-9_./-]+", filename)
        ):
            raise ValueError("Expected a repository-relative source file")
        row = git(repo, "ls-tree", "-z", revision, "--", filename)
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            raise ValueError("Expected a regular tracked blob, not a link or directory")
        oid = row.split(b"\t")[0].split()[2].decode()
        if int(git(repo, "cat-file", "-s", oid)) > 2_000_000:
            raise ValueError("Selected source exceeds 2 MB")
        target = dest.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git(repo, "cat-file", "blob", oid))


def project(graph, source_sha, committed_at_ms, files, select=None):
    """Export a bounded neighborhood. Only declared source locations enter the timeline."""
    rows = {}
    for node in graph["nodes"]:
        if node.get("source_file") not in files:
            continue
        key = str(node["id"])
        if key in rows:
            raise ValueError("Ambiguous Graphify node")
        rows[key] = {
            "id": key,
            "label": node["label"],
            "file": node["source_file"],
            "line": node.get("source_location"),
            "neighbors": [],
        }
    if not rows:
        raise ValueError("No matching code nodes extracted")
    chosen = set(rows)
    edges = [
        {
            "source": str(e["source"]),
            "target": str(e["target"]),
            "relation": e["relation"],
        }
        for e in graph.get("links", graph.get("edges", []))
        if str(e["source"]) in rows and str(e["target"]) in rows and "relation" in e
    ]
    if select:
        hits = [k for k, v in rows.items() if k == select or v["label"] == select]
        if len(hits) != 1:
            raise ValueError("Select one unambiguous node ID or label")
        chosen = set(hits)
        for e in edges:
            if hits[0] in (e["source"], e["target"]):
                chosen.update((e["source"], e["target"]))
    if len(chosen) > 20:
        raise ValueError("Select a smaller neighborhood with --symbol or fewer files")
    edges = [e for e in edges if e["source"] in chosen and e["target"] in chosen]
    for e in edges:
        rows[e["source"]]["neighbors"].append(e["target"])
    for row in rows.values():
        row["neighbors"] = sorted(set(row["neighbors"]))
    return {
        "source_sha": source_sha,
        "committed_at_ms": committed_at_ms,
        "symbols": [rows[k] for k in sorted(chosen)],
        "edges": sorted(edges, key=lambda e: (e["source"], e["target"], e["relation"])),
    }


def extract(
    repo, files, select=None, executable="graphify", *, raw=False, include_native=False
):
    repo = Path(repo).resolve()
    exe = shutil.which(executable)
    if not exe:
        raise RuntimeError(
            "Install graph/requirements.txt or pass --graphify /path/to/graphify"
        )
    sha = head(repo)
    timestamp = int(git(repo, "show", "-s", "--format=%ct", sha)) * 1000
    with tempfile.TemporaryDirectory(prefix="brain-graph-") as folder:
        work = Path(folder)
        source, out = work / "source", work / "output"
        source.mkdir()
        out.mkdir()
        _snapshot(repo, sha, files, source)
        subprocess.run(
            [
                str(Path(exe).absolute()),
                "extract",
                str(source),
                "--out",
                str(out),
                "--code-only",
                "--max-workers",
                "1",
            ],
            cwd=work,
            env={"HOME": str(work), "PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"},
            stdout=subprocess.DEVNULL,
            check=True,
            timeout=180,
        )
        data = json.loads(
            (out / "graphify-out" / "graph.json").read_text(encoding="utf-8")
        )
        if head(repo) != sha:
            raise RuntimeError(
                "HEAD moved while extracting the index. Retry the snapshot."
            )
        if raw:
            return data
        view = project(data, sha, timestamp, files, select)
        return (view, data) if include_native else view


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--graphify", default="graphify")
    parser.add_argument("--symbol")
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Output original Graphify JSON for native import",
    )
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    print(
        json.dumps(
            extract(args.repo, args.files, args.symbol, args.graphify, raw=args.raw),
            ensure_ascii=False,
            indent=2,
        )
    )
