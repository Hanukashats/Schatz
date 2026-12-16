#!/usr/bin/python3 -I
"""Save verified artifacts via the local stdio transport."""

import argparse
import base64
import hashlib
import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path


class Gateway:
    def __init__(self, command=None, env=None):
        if command is None:
            command = ['docker', 'run', '--rm', '-i', '--network', 'none', '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--cpus', '1', '--memory', '640m', '--memory-swap', '640m', '--pids-limit', '50', '--tmpfs', '/jobs:rw,noexec,nosuid,nodev,size=110m,mode=1777', 'schatz-3d:local']
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
        self.seq = 0
        self.buf = b""

    def rpc(self, method, params, notify=False):
        self.seq += 1
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            request["id"] = self.seq
        self.proc.stdin.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        self.proc.stdin.flush()
        if notify:
            return
        until = time.monotonic() + 50
        while True:
            while b"\n" not in self.buf:
                left = until - time.monotonic()
                if left <= 0 or not select.select([self.proc.stdout], [], [], left)[0]:
                    raise RuntimeError("gateway timeout")
                block = os.read(self.proc.stdout.fileno(), 65536)
                if not block or len(self.buf) > (4 << 20):
                    raise RuntimeError("invalid gateway stream")
                self.buf += block
            line, self.buf = self.buf.split(b"\n", 1)
            message = json.loads(line)
            if message.get("id") == self.seq and "method" not in message:
                if "error" in message:
                    raise RuntimeError("gateway RPC failed: " + method)
                return message["result"]

    def start(self):
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "schatz-3d", "version": "1.0.0"},
            },
        )
        self.rpc("notifications/initialized", {}, True)
        tools = self.rpc("tools/list", {})["tools"]
        self.names = {t["name"].split("__")[-1]: t["name"] for t in tools}
        return len(tools)

    def call(self, tool, args):
        result = self.rpc(
            "tools/call",
            {
                "name": self.names[tool],
                "arguments": args,
            },
        )
        if result.get("isError"):
            message = result.get("content", [{}])[0].get("text", "failed")
            raise RuntimeError("geometry: " + ascii(message[:360]))
        return result["content"]

    def fetch(self, job, info):
        name = info["file"]
        size = info["bytes"]
        if (
            name not in {"preview.png", "poses.png", "model.glb", "model.stl", "model.step"}
            or not 0 < size <= 24 * 1024**2
        ):
            raise RuntimeError("invalid artifact")
        data = bytearray()
        while len(data) < size:
            parts = self.call("geometry_file", {"job": job, "file": name, "offset": len(data)})
            meta = json.loads(parts[0]["text"])
            chunk = base64.b64decode(parts[1]["resource"]["blob"], validate=True)
            if not chunk or meta != {"offset": len(data), "bytes": len(chunk), "total": size}:
                raise RuntimeError("invalid chunk")
            data.extend(chunk)
        if len(data) != size or hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise RuntimeError("artifact mismatch")
        return data

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=4)
        self.proc.stdout.close()


def build(gateway, engine, args, folder):
    info = json.loads(gateway.call(engine + "_build", args)[0]["text"])
    if info.get("engine") != engine or not info.get("files"):
        raise RuntimeError("invalid result")
    artifacts = [(f["file"], gateway.fetch(info["job"], f)) for f in info["files"]]
    folder.mkdir(mode=0o700, exist_ok=False)
    for name, data in artifacts:
        with (folder / name).open("xb") as f:
            f.write(data)
    info.pop("job")
    (folder / "manifest.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n")
    return info


def main():
    p = argparse.ArgumentParser(
        description="Build via backend-progressive. A new private folder, no overwrites."
    )
    p.add_argument(
        "source", type=Path, help="UTF-8 .sculta or .sculpta script; explicit units required"
    )
    p.add_argument("folder", type=Path, help="new output directory")
    p.add_argument("--format", choices=["step", "stl", "glb", "png"])
    p.add_argument("--poses", action="store_true")
    p.add_argument("--size", type=int, default=384, choices=[256, 384, 512, 768])
    a = p.parse_args()
    if (
        a.source.suffix not in (".sculta", ".sculpta")
        or a.source.is_symlink()
        or not a.source.is_file()
        or a.source.stat().st_size > 32768
    ):
        p.error("supply a regular .sculta or .sculpta script up to 32768 bytes")
    if a.folder.exists() or a.folder.is_symlink() or not a.folder.parent.is_dir():
        p.error("output must be a new directory within an existing one")
    os.umask(0o077)
    args = {"source": a.source.read_text(encoding="UTF-8"), "size": a.size}
    if a.format:
        args["format"] = a.format
    if a.poses:
        args["poses"] = True
    gateway = Gateway()
    try:
        gateway.start()
        info = build(gateway, a.source.suffix[1:], args, a.folder)
        print(
            json.dumps(
                {"engine": info["engine"], "folder": str(a.folder), "files": info["files"]},
                ensure_ascii=False,
            )
        )
    finally:
        gateway.close()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, IndexError, KeyError) as e:
        sys.exit("geometry: " + str(e)[:480])
