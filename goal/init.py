"""Prepare a fresh single-project GOAL directory with separate reader and writer tokens."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(".state"))
    parser.add_argument("--project", default="demo")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,99}", args.project):
        parser.error("Invalid project")
    os.umask(0o077)
    args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    registry = {}
    for actor, permissions in (
        ("writer", {"write": True}),
        ("observer", {"project_read": True}),
        ("reviewer", {"project_read": True, "verify": True}),
    ):
        token = secrets.token_urlsafe(32)
        (args.directory / (actor + ".token")).write_text(token + "\n", encoding="ascii")
        registry[hashlib.sha256(token.encode("ascii")).hexdigest()] = {
            "project": args.project, "agent": actor, **permissions
        }
    (args.directory / "principals.json").write_text(json.dumps(registry) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
