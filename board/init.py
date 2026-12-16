"""Generate two independent local clients and a digest-only board registry."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(".state"))
    directory = parser.parse_args().directory
    os.umask(0o077)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    registry = {}
    for actor in ("writer", "reviewer"):
        token = secrets.token_urlsafe(32)
        (directory / (actor + ".token")).write_text(token + "\n", encoding="ascii")
        registry[actor] = hashlib.sha256(token.encode("ascii")).hexdigest()
    (directory / "principals.json").write_text(json.dumps(registry) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
