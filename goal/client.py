"""Thin HTTP client. Write once using an explicit revision and idempotency key."""

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8766")
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--agent", help="Actor required for writes")
    parser.add_argument("--key", help="Unique idempotency key for the command")
    parser.add_argument("--revision", type=int, help="Expected revision, zero for new goals")
    parser.add_argument("path", help="Request path on the GOAL service")
    parser.add_argument("body", nargs="?", help="JSON object. Omit for GET, use - for stdin.")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username
            or url.password or url.path not in ("", "/") or url.query or url.fragment
            or (url.scheme == "http" and url.hostname not in {"127.0.0.1", "localhost", "::1"})):
        parser.error("Use a local or HTTPS endpoint")
    if not args.path.startswith("/v1/") and args.path != "/health":
        parser.error("Expected a GOAL API path")
    token = args.token_file.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        parser.error("Invalid credential file")
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    data = None
    if args.body is not None:
        if not (args.agent and args.key and args.revision is not None and args.revision >= 0):
            parser.error("Writes require --agent, --key, --revision")
        body = json.loads(sys.stdin.read() if args.body == "-" else args.body)
        if not isinstance(body, dict):
            parser.error("Expected a JSON object")
        data = json.dumps(body).encode()
        headers.update({"X-Agent": args.agent, "Idempotency-Key": args.key,
                        "X-Goal-Revision": str(args.revision), "Content-Type": "application/json"})
    request = Request(args.url.rstrip("/") + args.path, data=data, headers=headers)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=10) as response:
            print(json.dumps(json.load(response), ensure_ascii=False))
    except HTTPError as exc:
        exc.close()
        print(f"GOAL HTTP {exc.code}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError):
        sys.exit("Invalid input or GOAL unreachable")
