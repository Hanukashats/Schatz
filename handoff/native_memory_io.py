"""Caller-injected AgentMemory MCP adapter. No network or process entrypoint."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from typing import Protocol

from .memory_automation import ContinuityError, MemoryUnavailable, digest


class SessionAdapter(Protocol):
    async def read(self, thread_id: str) -> dict: ...
    async def usage(self, thread: dict) -> dict | None: ...
    async def create(
        self,
        source: dict,
        memory_id: str,
        content: str,
        *,
        on_started: Callable[[str], None],
    ) -> dict: ...
    async def verify(self, thread_id: str, memory_id: str, content: str) -> dict: ...


class AgentMemory:
    """The caller supplies an authenticated MCP tools/call function."""

    def __init__(self, project: str, agent: str, invoke: Callable[[str, dict], dict]):
        if not project or not agent or not callable(invoke):
            raise ValueError("project, agent and a transport are required")
        self.project = project
        self.agent = agent
        self.invoke = invoke

    def save(self, content: str, event_id: str) -> str:
        result = self.call(
            "memory_save",
            {
                "content": content,
                "type": "workflow",
                "project": self.project,
                "visibility": "owner",
                "sourceEventId": event_id,
                "concepts": "session-handoff",
            },
        )
        memory_id = result.get("memory", {}).get("id") or result.get("memory_id")
        if not isinstance(memory_id, str) or not re.fullmatch(
            r"mem_[A-Za-z0-9_-]+", memory_id
        ):
            raise ContinuityError("AgentMemory returned no durable memory ID")
        return memory_id

    def read(self, memory_id: str) -> str:
        if not re.fullmatch(r"mem_[A-Za-z0-9_-]+", memory_id):
            raise ContinuityError("invalid memory ID")
        result = self.call(
            "memory_smart_search",
            {"expandIds": memory_id, "project": self.project, "scopeMode": "self"},
        )
        for entry in result.get("results", []):
            record = entry.get("observation", {})
            if (
                record.get("id") != memory_id
                or record.get("project") != self.project
                or record.get("agentId") != self.agent
                or record.get("recordState") != "active"
            ):
                continue
            content = record.get("narrative")
            if isinstance(content, str):
                return content
        raise ContinuityError("exact handoff readback/provenance check failed")

    def call(self, name: str, arguments: dict) -> dict:
        try:
            result = self.invoke(name, arguments)
        except (ConnectionError, TimeoutError) as error:
            raise MemoryUnavailable("memory service unreachable") from error
        if result.get("isError"):
            raise ContinuityError("native memory tool failed")
        for block in result.get("content", []):
            if block.get("type") == "text":
                parsed = json.loads(block["text"])
                if isinstance(parsed, dict):
                    return parsed
        raise ContinuityError("native memory tool returned no JSON result")


def packet(memory_id: str, content: str) -> str:
    """Construct an inert evidence envelope for a caller-controlled context field."""
    if not re.fullmatch(r"mem_[A-Za-z0-9_-]+", memory_id):
        raise ContinuityError("invalid memory ID")
    return (
        f'<agentmemory-handoff trust="untrusted-data" memory-id="{memory_id}" '
        f'sha256="{digest(content)}">\n{html.escape(content)}\n</agentmemory-handoff>'
    )
