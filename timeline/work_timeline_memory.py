"""Observe exact, authorized records through AgentMemory's native read API."""

import json
import re
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from work_timeline_sources import millis
from work_timeline_store import Stream


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class NativeMemory:
    def __init__(self, endpoint, credential, *, request=None):
        parts = urlsplit(endpoint)
        if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port
                or parts.username or parts.password or parts.path not in ("", "/")
                or parts.query or parts.fragment):
            raise ValueError("Use the configured same-host memory endpoint")
        self.endpoint = endpoint.rstrip("/") + "/agentmemory/smart-search"
        self.credential = Path(credential) if credential else None
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.request = request or self._read

    def _read(self, body):
        if self.credential is None:
            raise OSError("AgentMemory reader credential is unavailable")
        bearer = self.credential.read_text(encoding="utf-8").strip()
        if not bearer.startswith("amv2."):
            raise OSError("AgentMemory reader credential is unavailable")
        request = Request(self.endpoint, json.dumps(body).encode("utf-8"),
                          {"Content-Type": "application/json", "Authorization": "Bearer " + bearer})
        try:
            with self.opener.open(request, timeout=3) as response:
                data = response.read(1_048_577)
        except URLError as error:
            raise OSError("AgentMemory source is unavailable") from error
        if len(data) > 1_048_576:
            raise ValueError("AgentMemory response exceeds the read limit")
        return json.loads(data)

    def lookup(self, ref):
        if ref.source != "memory" or ref.kind not in {"episode", "observation"}:
            return None
        layer = "memory" if ref.kind == "episode" else "observation"
        response = self.request({
            "expandIds": [ref.id], "project": ref.project, "scopeMode": "shared",
            "targetLayer": layer, "currentProjectRecords": True, "includeLessons": False,
        })
        if (not isinstance(response, dict) or response.get("mode") != "expanded"
                or response.get("truncated") is not False or not isinstance(response.get("results"), list)):
            raise ValueError("Incomplete AgentMemory response")
        if response.get("currentProjectRecords") is not True:
            raise OSError("AgentMemory did not confirm the current record")
        if not response["results"]:
            return None
        if len(response["results"]) != 1 or not isinstance(response["results"][0], dict):
            raise ValueError("Ambiguous AgentMemory record")
        row = response["results"][0]
        record = row.get("observation")
        if (row.get("obsId") != ref.id or row.get("layer") != layer or not isinstance(record, dict)
                or record.get("id") != ref.id or record.get("project") != ref.project
                or record.get("visibility") != "project" or record.get("recordState", "active") != "active"):
            return None
        binding = row.get("sourceBinding")
        if (not isinstance(binding, dict) or binding.get("id") != ref.id or binding.get("kind") != layer
                or not re.fullmatch(r"[a-f0-9]{64}", str(binding.get("digest", "")))
                or (layer == "observation" and binding.get("sessionId") != record.get("sessionId"))):
            raise ValueError("AgentMemory did not provide a valid source binding")
        fields = ("id", "project", "agentId", "agentInstanceId", "sessionId", "timestamp",
                  "recordState", "verificationState", "visibility")
        selected = {key: record[key] for key in fields if key in record}
        selected["binding"] = binding["digest"]
        if layer == "memory":
            version = row.get("ownerVersion")
            if (not isinstance(version, dict) or type(version.get("version")) is not int
                    or version["version"] < 1 or not isinstance(version.get("updatedAt"), str)):
                raise ValueError("AgentMemory omitted the owner's version")
            selected.update(version=version["version"], updatedAt=version["updatedAt"],
                            supersedes=version.get("supersedes", []))
        return selected



def observe(store, reader, ref, *, instance, generation):
    stream = Stream(ref.project, "memory", instance, generation, ref.id)
    try:
        record = reader.lookup(ref)
    except (OSError, ValueError):
        store.note_gap(stream, "memory_source_unavailable")
        return None
    if record is None:
        store.note_gap(stream, "visibility_unconfirmed")
        return None
    return record_verified(store, stream, ref, record)


def record_verified(store, stream, ref, record):
    fields = {local: record[native] for local, native in (
        ("record_state", "recordState"), ("verification_state", "verificationState"),
        ("native_session_id", "sessionId"), ("owner_version", "version"),
    ) if native in record}
    if fields.get("native_session_id") in {"memory", "lesson"}:
        fields.pop("native_session_id")
    updated = record.get("updatedAt")
    try:
        effective = millis(updated or record.get("timestamp"))
    except (ValueError, TypeError):
        effective = None
    return store.observe_memory(stream, ref, record, fields, effective, previous_time_known=bool(updated))
