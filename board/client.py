"""Call Agent Teams or expose its stateless MCP transport over stdio."""

import argparse
import json
from pathlib import Path
import socket
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def transport(url, token_file):
    endpoint = urlsplit(url)
    if (endpoint.scheme not in {"https", "http"} or not endpoint.hostname or endpoint.username
            or (endpoint.scheme == "http" and endpoint.hostname not in {"127.0.0.1", "localhost", "::1"})
            or endpoint.password or endpoint.query or endpoint.fragment or endpoint.path != "/mcp"):
        raise ValueError("Invalid board endpoint")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    version = None

    def send(message):
        nonlocal version
        token = Path(token_file).read_text().strip()
        headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if version:
            headers["MCP-Protocol-Version"] = version
        request = Request(url, json.dumps(message).encode(), headers)
        with opener.open(request, timeout=10) as response:
            if response.status in (202, 204):
                return None
            result = json.load(response)
        if message.get("method") == "initialize" and "result" in result:
            version = result["result"]["protocolVersion"]
        return result

    return send


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:18473/mcp")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--token-file")
    source.add_argument("--socket")
    parser.add_argument("tool", nargs="?")
    parser.add_argument("arguments", nargs="?", default="{}")
    args = parser.parse_args()
    if args.socket:
        def send(message):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(10)
                connection.connect(args.socket)
                with connection.makefile("rwb") as stream:
                    stream.write((json.dumps(message) + "\n").encode())
                    stream.flush()
                    return json.loads(stream.readline()) if "id" in message else None
    else:
        send = transport(args.url, args.token_file)
    if args.tool:
        if (not args.tool.startswith("board_")):
            parser.error("expected a board tool")
        init = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "agent-teams", "version": "1"}}
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": init})
        reply = send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                      "params": {"name": args.tool, "arguments": json.loads(args.arguments)}})
        result = reply.get("result", {})
        value = result.get("structuredContent")
        if value is None and not result.get("isError") and result.get("content"):
            value = json.loads(result["content"][0]["text"])
        print(json.dumps(value if value is not None else result or reply["error"], ensure_ascii=False))
        return int(result.get("isError", False) or "error" in reply)
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            print('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Invalid JSON"}}', flush=True)
            continue
        try:
            reply = send(message)
        except (OSError, ValueError, HTTPError):
            if "id" not in message:
                continue
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": -32000, "message": "Agent Teams unavailable or access denied"}}
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, HTTPError):
        sys.exit("Agent Teams unavailable or access denied")
