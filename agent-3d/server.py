"""One stdio MCP service; two native, stateless, sandboxed CLI compilers."""

import base64
import hashlib
import json
import math
import os
import re
import secrets
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path

APP = Path(__file__).resolve().parent
LOCK = json.loads((APP / "engines.json").read_text())
MIB = 1024 * 1024
CHUNK = 192 * 1024
TTL = 900
SIZES = [256, 384, 512, 768]
FORMATS = {"sculta": ["step", "stl", "glb", "png"], "sculpta": ["glb", "stl", "png"]}
SPEC = {}
SLOTS = threading.BoundedSemaphore(1)
SEND = threading.BoundedSemaphore(4)
POOL = weakref.WeakSet()
MUTEX = threading.RLock()


class Reject(ValueError):
    pass


def require(ok, message="invalid parameters"):
    if not ok:
        raise Reject(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def plan(engine, args):
    require(engine in FORMATS and isinstance(args, dict))
    require(
        not set(args)
        - ({"source", "format", "size"} | ({"poses"} if engine == "sculpta" else set())),
        "no paths or extra options",
    )
    source = args.get("source")
    require(
        isinstance(source, str) and 1 <= len(source.encode()) <= 32768 and "\0" not in source,
        "source must be 1..32768 UTF-8 bytes",
    )
    require(
        re.match(r'^\s*units\(\s*"(m|mm)"\s*\)\s*\n', source)
        and len(re.findall(r"\bunits\s*\(", source)) == 1,
        'start with units("mm") or units("m") on its own line',
    )
    require(
        not re.search(r"\b(load|reference|include|import|texture)\s*\(", source, re.IGNORECASE),
        "no file references or imports",
    )
    fmt = args.get("format", FORMATS[engine][0])
    size = args.get("size", 384)
    poses = args.get("poses", False)
    require(
        fmt in FORMATS[engine] and type(size) is int and size in SIZES, "unsupported format or size"
    )
    require(
        type(poses) is bool and (not poses or engine == "sculpta" and fmt != "stl"),
        "poses require Sculpta GLB or PNG",
    )
    cmd = ["eval", "--render", "preview.png", "--size", str(size)]
    names = ["preview.png"]
    if engine == "sculta":
        cmd += ["--strict", "--no-fs", "--view", "quad"]
    if fmt != "png":
        names.append("model." + fmt)
        cmd += ["--out", names[-1]]
    if poses:
        cmd += ["--poses", "poses.png"]
        names.append("poses.png")
    return cmd + ["-"], names


def describe(name, data):
    info = {"file": name, "bytes": len(data), "sha256": digest(data)}
    require(32 <= len(data) <= 24 * MIB, "invalid size")
    if name.endswith(".png"):
        require(
            data.startswith(b"\x89PNG\r\n\x1a\n")
            and data[12:16] == b"IHDR"
            and data[-8:-4] == b"IEND",
            "invalid PNG",
        )
        w, h = struct.unpack_from(">2I", data, 16)
        require(0 < w <= 4096 and 0 < h <= 4096 and len(data) < 2 * MIB, "preview too large")
        info.update(width=w, height=h)
    elif name == "model.glb":
        magic, version, total, length, kind = struct.unpack_from("<4sIII4s", data)
        require(
            magic == b"glTF"
            and version == 2
            and total == len(data)
            and kind == b"JSON"
            and 0 < length < min(2 * MIB, len(data) - 20),
            "invalid GLB",
        )
        model = json.loads(data[20 : 20 + length])
        require(
            isinstance(model, dict)
            and model.get("meshes")
            and all(
                not item.get("uri") for key in ("buffers", "images") for item in model.get(key, [])
            ),
            "external or empty GLB",
        )
        info.update(
            meshes=len(model["meshes"]),
            animations=len(model.get("animations", [])),
            joints=sum(len(s["joints"]) for s in model.get("skins", [])),
            skinned=any(
                "WEIGHTS_0" in p["attributes"] and "JOINTS_0" in p["attributes"]
                for m in model["meshes"]
                for p in m["primitives"]
            ),
        )
    elif name == "model.stl":
        require(
            len(data) > 84 and 84 + 50 * struct.unpack_from("<I", data, 80)[0] == len(data),
            "invalid STL",
        )
        lo, hi = [math.inf] * 3, [-math.inf] * 3
        for x, y, z, u, v, w, i, j, k in struct.iter_unpack("<12x9f2x", memoryview(data)[84:]):
            a, b, c = u - x, v - y, w - z
            d, e, f = i - x, j - y, k - z
            require(
                (b * f - c * e, c * d - a * f, a * e - b * d) != (0, 0, 0),
                "zero-area triangle; adjust meshing",
            )
            for axis, points in enumerate(((x, u, i), (y, v, j), (z, w, k))):
                require(all(map(math.isfinite, points)), "nonfinite vertex")
                lo[axis] = min(lo[axis], *points)
                hi[axis] = max(hi[axis], *points)
        info.update(
            triangles=(len(data) - 84) // 50, extent=[round(b - a, 6) for a, b in zip(lo, hi)]
        )
    elif name == "model.step":
        require(
            data.startswith(b"ISO-10303-21;")
            and data.rstrip().endswith(b"END-ISO-10303-21;")
            and b"FILE_SCHEMA(" in data
            and b"BREP" in data,
            "invalid STEP",
        )
        info.update(
            millimeters=b"SI_UNIT(.MILLI.,.METRE.)" in data,
            analytic_cylinders=data.count(b"CYLINDRICAL_SURFACE("),
        )
    else:
        raise Reject("unsupported output")
    return info


def invoke(engine, cmd, source, folder):
    exe = [sys.executable, "-IB", str(APP / "guard.py"), "/engines/" + engine]
    log = folder / "report.txt"
    with log.open("xb") as f:
        try:
            proc = subprocess.run(
                exe + cmd,
                input=source.encode(),
                cwd=folder,
                stdout=f,
                stderr=subprocess.STDOUT,
                timeout=20,
                check=False,
                env={"LANG": "C.UTF-8"},
            )
        except subprocess.TimeoutExpired:
            raise Reject("build timeout") from None
    if proc.returncode == 126:
        raise Reject("compiler isolation unavailable")
    with log.open("rb") as f:
        output = f.read(16384).decode("utf8", "replace").strip()
    require(proc.returncode == 0, "compiler rejected model: " + output[:350])
    return output


def read_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise Reject("missing output: " + path.name) from None
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        require(
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 24 * MIB,
            "invalid output file",
        )
        return src.read(24 * MIB)


def check_release():
    require(set(LOCK) == set(FORMATS), "unknown compiler")
    for engine, pin in LOCK.items():
        data = (Path("/engines") / engine).read_bytes()
        require(len(data) == pin["bytes"] and digest(data) == pin["sha256"], "binary mismatch")
        with tempfile.TemporaryDirectory(dir="/jobs") as folder:
            SPEC[engine] = invoke(engine, ["spec"], "", Path(folder))
            require(len(SPEC[engine]) > 200, "missing spec")


def text(value):
    return {"type": "text", "text": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}


def schema(name, description, properties, required):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


JOB = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
OFFSET = {"type": "integer", "minimum": 0}
COLLECTION = [
    schema(
        "geometry_guide",
        "Sculta CAD / Sculpta sculpt: 3D выбор движка, примеры и синтаксис.",
        {"engine": {"enum": list(FORMATS), "type": "string"}, "offset": OFFSET},
        [],
    )
]
for key, label in [
    ("sculta", "Инженерная деталь CAD 3D, STEP STL GLB. Sculta, печать, размеры."),
    ("sculpta", "Лепка 3D, скелет, персонаж, позы. Sculpta GLB rig, STL."),
]:
    options = {
        "source": {
            "type": "string",
            "maxLength": 32768,
            "description": "Complete script with units first. See geometry_guide. No imports.",
        },
        "format": {"type": "string", "enum": FORMATS[key], "default": FORMATS[key][0]},
        "size": {"type": "integer", "enum": SIZES, "default": 384},
    }
    if key == "sculpta":
        options["poses"] = {"type": "boolean", "default": False}
    COLLECTION.append(
        schema(
            key + "_build",
            label + " Returns job, checksums and preview handle, session only.",
            options,
            ["source"],
        )
    )
COLLECTION += [
    schema(
        "geometry_preview",
        "Preview PNG: показать модель или позы в текущей сессии.",
        {"job": JOB, "file": {"type": "string", "enum": ["preview.png", "poses.png"]}},
        ["job"],
    ),
    schema(
        "geometry_file",
        "Binary model download for clients, not text. Use python3 client.py for local files.",
        {
            "job": JOB,
            "file": {
                "type": "string",
                "enum": ["model.step", "model.stl", "model.glb", "preview.png", "poses.png"],
            },
            "offset": OFFSET,
        },
        ["job", "file"],
    ),
]


def guide(args):
    require(not set(args) - {"engine", "offset"})
    name = args.get("engine")
    if name is None:
        return {
            "sculta": "точные детали, CAD, STEP по умолчанию",
            "sculpta": "лепка, позы, скелет, GLB по умолчанию",
            "guide": "Pass engine for example and compiler syntax. Always send the whole script, units first.",
            "limits": "No file imports. One model per call. Include poses only for named poses. No rig roundtrip.",
            "files": "Use geometry_preview on same connection or python3 client.py --help from terminal.",
        }
    offset = args.get("offset", 0)
    require(
        isinstance(name, str)
        and name in SPEC
        and type(offset) is int
        and 0 <= offset < len(SPEC[name])
    )
    example = "tray.sculta" if name == "sculta" else "animal.sculpta"
    end = offset + 3400
    return {
        "engine": name,
        "version": LOCK[name]["version"],
        "formats": FORMATS[name],
        "example": (APP / "examples" / example).read_text() if not offset else "",
        "syntax": SPEC[name][offset:end],
        "next": end if end < len(SPEC[name]) else None,
        "policy": "No loading or reference files even if listed by the compiler; use explicit units and complete scripts.",
    }


class Session:
    def __init__(self):
        self.jobs = {}
        with MUTEX:
            POOL.add(self)

    def expire(self):
        with MUTEX:
            for k, (end, _) in list(self.jobs.items()):
                if end <= time.monotonic():
                    del self.jobs[k]

    def file(self, args):
        self.expire()
        with MUTEX:
            job = self.jobs.get(args.get("job"))
            name = args.get("file", "preview.png")
            require(job and name in job[1], "no such artifact on this connection")
            return job[1][name]

    def build(self, engine, args):
        cmd, names = plan(engine, args)
        require(SLOTS.acquire(timeout=4), "busy, retry later")
        try:
            with tempfile.TemporaryDirectory(dir="/jobs") as folder:
                output = invoke(engine, cmd, args["source"], Path(folder))
                blobs = {name: read_regular(Path(folder) / name) for name in names}
                checks = [describe(n, b) for n, b in blobs.items()]
            key = secrets.token_hex(16)
            with MUTEX:
                clients = list(POOL)
                for client in clients:
                    client.expire()
                used = sum(len(b) for c in clients for _, f in c.jobs.values() for b in f.values())
                reclaim = (
                    sum(map(len, next(iter(self.jobs.values()))[1].values()))
                    if len(self.jobs) >= 4
                    else 0
                )
                require(
                    used - reclaim + sum(map(len, blobs.values())) <= 84 * MIB,
                    "storage busy, retry later",
                )
                while len(self.jobs) >= 4:
                    self.jobs.pop(next(iter(self.jobs)))
                self.jobs[key] = (time.monotonic() + TTL, blobs)
            return [
                text(
                    {
                        "engine": engine,
                        "version": LOCK[engine]["version"],
                        "job": key,
                        "expires_in": TTL,
                        "files": checks,
                        "report": output[:1100],
                        "scope": "same connection, last 4 jobs only; save using python3 client.py",
                    }
                )
            ]
        finally:
            SLOTS.release()

    def call(self, name, args):
        require(isinstance(args, dict))
        if name == "geometry_guide":
            return [text(guide(args))]
        if name in ("sculta_build", "sculpta_build"):
            return self.build(name.split("_")[0], args)
        if name == "geometry_preview":
            require(
                not set(args) - {"job", "file"}
                and args.get("file", "preview.png") in ("preview.png", "poses.png")
            )
            return [
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(self.file(args)).decode(),
                }
            ]
        if name == "geometry_file":
            require("file" in args and not set(args) - {"job", "file", "offset"})
            data = self.file(args)
            pos = args.get("offset", 0)
            require(type(pos) is int and 0 <= pos < len(data))
            part = data[pos : pos + CHUNK]
            # Native binary block; not text or a global payload-cache entry.
            return [
                text({"offset": pos, "bytes": len(part), "total": len(data)}),
                {
                    "type": "resource",
                    "resource": {
                        "uri": f"geometry://{args['job']}/{args['file']}?offset={pos}",
                        "mimeType": "application/octet-stream",
                        "blob": base64.b64encode(part).decode(),
                    },
                },
            ]
        raise Reject("unknown tool")

    def reply(self, method, params):
        if method == "initialize":
            version = params.get("protocolVersion")
            versions = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
            return {
                "protocolVersion": version if version in versions else versions[-1],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "geometry", "version": "1.0.0"},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": COLLECTION}
        if method == "tools/call":
            try:
                return {"content": self.call(params["name"], params.get("arguments", {}))}
            except Reject as e:
                return {"isError": True, "content": [text({"error": str(e)[:450]})]}
            except (TypeError, KeyError, ValueError, IndexError, OSError, struct.error):
                return {
                    "isError": True,
                    "content": [text({"error": "invalid request or compiler output"})],
                }
        return None


def serve():
    check_release()
    session = Session()
    while line := sys.stdin.buffer.readline(98305):
        if len(line) > 98304 or not line.endswith(b"\n"):
            return
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict) or not isinstance(msg.get("params", {}), dict):
                return
            if "id" not in msg:
                continue
            if type(msg["id"]) not in (str, int) or len(str(msg["id"])) > 256:
                return
            answer = session.reply(msg.get("method"), msg.get("params", {}))
            response = {"jsonrpc": "2.0", "id": msg["id"]}
            if answer is None:
                response["error"] = {"code": -32601, "message": "unsupported method"}
            else:
                response["result"] = answer
            with SEND:

                sys.stdout.buffer.write(json.dumps(response, separators=(",", ":")).encode() + b"\n")

            del response, answer
        except (ValueError, RecursionError, ConnectionError, OSError):
            return


if __name__ == "__main__":
    serve()
