"""Project a selected Graphify subgraph into the permission-filtered timeline."""

import re
from pathlib import PurePosixPath

from work_timeline_store import Record, Ref, Stream, _digest


def _validate_text(value, name):
    if not isinstance(value, str) or not 1 <= len(value) <= 512 or not value.isprintable():
        raise ValueError(f"Invalid symbol {name}")
    return value


def _project_symbols(project, sha, data):
    symbols = data["symbols"]
    if not isinstance(symbols, list) or not 1 <= len(symbols) <= 20:
        raise ValueError("Select from 1 to 20 symbols")
    fields, refs, adjacent = {}, {}, {}
    for symbol in symbols:
        key = _validate_text(symbol["id"], "id")
        if key in refs:
            raise ValueError("Duplicate Graphify symbol")
        path = _validate_text(symbol["file"], "file").replace("\\", "/")
        if path.startswith("/") or ":" in path or ".." in PurePosixPath(path).parts:
            raise ValueError("Expected a repository-relative path")
        label = _validate_text(symbol["label"], "label")
        line = symbol.get("line")
        if line is not None and not (
            (type(line) is int and line > 0) or (isinstance(line, str) and re.fullmatch(r"L?[1-9][0-9]{0,8}(?:-L?[1-9][0-9]{0,8})?", line))
        ):
            raise ValueError("Invalid line number")
        # Never pass a source URL or an unrestricted metadata object into the index.
        fields[key] = {"source_sha": sha, "symbol": label, "path": path, "line": line}
        refs[key] = Ref(project, "graphify", "symbol", _digest([sha, key]))
        adjacent[key] = set(symbol.get("neighbors", []))
    for edge in data.get("edges", []):
        if edge["source"] in refs and edge["target"] in refs:
            adjacent[edge["source"]].add(edge["target"])
    return fields, refs, {k: sorted((v & refs.keys()) - {k}) for k, v in adjacent.items()}


def ingest_graph(store, project, data, *, effective_at=None):
    """Index a commit and its selected symbols. Return candidate grants for explicit review."""
    sha = data.get("source_sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Expected a full Git SHA")
    commit = Ref(project, "git", "commit", sha)
    fields, refs, targets = _project_symbols(project, sha, data)
    ordered = sorted(refs)
    symbols = tuple(refs[key] for key in ordered)
    snapshot = _digest([sha, fields, targets])
    graph = Stream(project, "graphify", "repository", sha, snapshot)
    git = Stream(project, "git", "repository", sha, snapshot)
    if effective_at is None:
        effective_at = data.get("committed_at_ms")
    if effective_at is None:
        # Keep the first observation stable even after a crash between the two pages.
        with store._connect() as db:
            prior = db.execute("SELECT effective FROM revisions WHERE stream=? LIMIT 1", (graph.key,)).fetchone()
        effective_at = prior[0] if prior else store.clock()
    if type(effective_at) is not int:
        raise ValueError("Expected UTC milliseconds")
    records = [
        Record(refs[key], refs[key].id, 1, index, effective_at, "indexed", fields[key],
               (commit, *(refs[target] for target in targets[key])))
        for index, key in enumerate(ordered, 1)
    ]
    row = Record(commit, snapshot, 1, 1, effective_at, "indexed", {"sha": sha}, symbols)
    store.accept(graph, 0, len(records), records)
    store.accept(git, 0, 1, [row])
    return [{"source": ref.source, "kind": ref.kind, "id": ref.id} for ref in (commit, *symbols)]
