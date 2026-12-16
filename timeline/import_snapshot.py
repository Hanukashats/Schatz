"""Load a frozen owner snapshot into a private timeline database."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from work_timeline_store import Proof, Record, Ref, Store, Stream, _digest


def import_snapshot(store, source, expected_sha256):
    raw = Path(source).read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    if checksum != expected_sha256:
        raise ValueError("Snapshot checksum changed")
    doc = json.loads(raw)
    stream = Stream(**doc["stream"])
    initial = doc["after"]
    after = initial
    expected, pages, kinds = {}, [], Counter()
    if type(initial) is not int or initial < 0:
        raise ValueError("Invalid snapshot start position")
    for page in doc["pages"]:
        through = page["through"]
        if type(through) is not int or through < after or len(page["records"]) > 200:
            raise ValueError("Invalid snapshot page boundary")
        rows = []
        for item in page["records"]:
            raw_row = dict(item)
            raw_row["ref"] = Ref(**raw_row["ref"])
            raw_row["links"] = tuple(Ref(**value) for value in raw_row.get("links", ()))
            raw_row["supports"] = tuple(
                Proof(Ref(**value["ref"]), value["event"], value["version"])
                for value in raw_row.get("supports", ())
            )
            row = Record(**raw_row)
            if ((row.ref.project, row.ref.source) != (stream.project, stream.source)
                    or not after < row.position <= through):
                raise ValueError("Snapshot record falls outside its declared stream or interval")
            rows.append(row)
            identity = (row.event, row.version)
            digest = _digest(asdict(row))
            if identity in expected and digest != expected[identity]:
                raise ValueError("Snapshot has a conflicting immutable revision")
            if identity not in expected:
                kinds[row.ref.kind] += 1
            expected[identity] = digest
        pages.append((after, through, rows))
        after = through
    for start, through, rows in pages:
        store.accept(stream, start, through, rows, historical=True)
    result = store.reconcile(stream, initial, after, expected)
    return {
        "snapshot_sha256": checksum, "source": asdict(stream), "after": initial,
        "through": after, "expected": len(expected), "by_kind": dict(sorted(kinds.items())),
        "pages": len(pages), **result, "ok": not any(result.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    result = import_snapshot(Store(args.db), args.snapshot, args.sha256)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
