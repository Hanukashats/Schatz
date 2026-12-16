"""Start the scoped stdio plugin without a key in arguments or client configuration."""

import argparse
import os
import re
import shutil
import stat
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=13111)
    args = parser.parse_args()
    node = shutil.which("node")
    if not node or not 1 <= args.port <= 65535:
        parser.error("Expected Node.js and a valid port")
    with open(
        args.token_file,
        encoding="utf-8",
        opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK),
    ) as f:
        info = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            parser.error("Use a private token file owned by the current user")
        token = f.read(8193).strip()
    if len(token) > 8192 or not re.fullmatch(
        r"amv2\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+", token
    ):
        parser.error("Expected one scoped token")
    script = Path(__file__).resolve().with_name("plugin-bridge.mjs")
    os.execve(
        node,
        [node, str(script)],
        {
            "PATH": os.environ["PATH"],
            "AGENTMEMORY_SECRET": token,
            "AGENTMEMORY_URL": f"http://127.0.0.1:{args.port}",
        },
    )


if __name__ == "__main__":
    main()
