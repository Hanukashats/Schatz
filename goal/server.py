#!/usr/bin/env python3
"""File-backed GOAL kernel with a revision journal and independent verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import tempfile
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

VERSION = "0.3.0"
TENANCY_RULE = (
    "Каждый агент ведёт свой проект. Карточка создаётся с project и agent. "
    "Очередь читается как active?project=&agent=: берётся меньший order. "
    "Одинаковый order — отказ 409 и список id, без угадывания. "
    "Чужую карточку забирают явным claim; take только для передачи. "
    "Самая свежая карточка другого проекта не твоя."
)
HOST = os.environ.get("HOH_HTTP_HOST") or "127.0.0.1"
PORT = int(os.environ.get("HOH_HTTP_PORT", "8766"))
DATA = Path(os.environ.get("HOH_HOME", ".state/goal"))
CHRONOLOGY_AUTH_FILE = os.environ.get("HOH_CHRONOLOGY_AUTH_FILE", "")
CHRONOLOGY_PROJECT = os.environ.get("HOH_CHRONOLOGY_PROJECT", "")
CHRONOLOGY_WRITES = os.environ.get("HOH_CHRONOLOGY_WRITES", "1") == "1"
CONTINUATION_ENABLED = os.environ.get("HOH_CONTINUATION_ENABLED", "0") == "1"
VERIFIER_TOKEN = os.environ.get("HOH_VERIFIER_TOKEN", "").strip()
MAX_BODY_BYTES = int(os.environ.get("HOH_MAX_BODY_BYTES", str(256 * 1024)))
_caps_env = os.environ.get("HOH_ALLOWED_CAPABILITIES", "*").strip()
GLOBAL_CAPS: set[str] | None = None if _caps_env in {"", "*"} else {c.strip() for c in _caps_env.split(",") if c.strip()}

DEFAULT_POLICY = {
    "max_stagnant_checkpoints": 2,
    "same_error_retry_limit": 2,
    "max_replans": 2,
    "identical_failure_stop": 2,
}
AUTONOMY = {"A0", "A1", "A2", "A3", "A4"}
AUTONOMY_LEVEL = {f"A{level}": level for level in range(5)}
PROFILES = {"general", "dev-devops"}
CRIT_STATUS = {"UNKNOWN", "FAIL", "PASS"}
TERMINAL = {"STOPPED", "VERIFIED"}
INACTIVE = TERMINAL | {"COMPLETED", "HANDOFF"}
PAUSED_ACTIONS = {"replan", "handoff", "stop", "clear-error", "claim"}
CONTINUATION_ADAPTER = "tg-cursor"
CONTINUATION_STATUSES = {"PLANNED", "IN_PROGRESS"}
CONTINUATION_ROLES = {
    "planner", "recon", "architect", "researcher", "implementer", "tester",
    "security-reviewer", "reviewer", "release-operator",
}

_lock = threading.Lock()
_GOAL_ID = re.compile(r"^g-[0-9a-f]{12}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_ITEM_ID = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
_CRITERION_ID = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")
_CONSTRUCTOR_FIELDS = {
    "schema_version",
    "preset",
    "modules",
    "roles",
    "capabilities",
    "approvals",
    "instructions",
    "module_instructions",
    "role_contracts",
    "context",
    "catalog_digest",
    "manifest_digest",
    "precedence",
    "custom_can_expand_authority",
}
_CONSTRUCTOR_PRECEDENCE = [
    "host-policy",
    "locked-control",
    "module",
    "custom-constraint",
    "custom-preference",
    "custom-context",
]


class BodyTooLarge(ValueError):
    pass


def _now() -> int:
    return int(time.time())


def _path(goal_id: str) -> Path:
    return DATA / "goals" / f"{goal_id}.json"


def _upgrade(goal: dict) -> dict:
    """Backfill fields for goals written by earlier kernels so v0.2 handlers never KeyError.

    Idempotent; persisted lazily on the next _save. Old goals keep their ids, increments,
    failures and status — only the new sections (policy/criteria/guard/...) are added.
    """
    goal.setdefault("chat_id", "")
    goal.setdefault("owner", "")
    goal.setdefault("created_by", "")
    goal.setdefault("project", "")
    goal.setdefault("agent", "")
    goal.setdefault("order", 0)
    goal.setdefault("profile", "general")
    goal.setdefault("autonomy_class", "A2")
    goal.setdefault("roster", ["planner", "recon", "implementer", "verifier"])
    goal.setdefault("capabilities", None)
    goal.setdefault("verified_by", None)
    goal.setdefault("source", "hoh-goal v0.1" if "policy" not in goal else "")
    goal.setdefault("binding", {})
    goal.setdefault(
        "automation",
        {"cursor_stop_checkpoint": False, "telegram_checkpoint": False},
    )
    goal.setdefault(
        "verification",
        {
            "identity_required": _is_vnext(goal),
            "separation": "declared-agent",
            "strong_identity_requires_verifier_token": True,
        },
    )
    goal.setdefault("notes", [])
    goal.setdefault("increments", [])
    goal.setdefault("failures", [])
    goal.setdefault("identical_failure_count", 0)
    goal.setdefault("handoff", None)
    policy = dict(DEFAULT_POLICY)
    policy.update({k: v for k, v in (goal.get("policy") or {}).items() if k in policy and isinstance(v, int) and v > 0})
    goal["policy"] = policy
    goal["criteria"] = _norm_criteria(goal.get("criteria"), preserve_runtime=True)
    if not isinstance(goal.get("guard"), dict):
        goal["guard"] = _guard_base(goal)
    else:
        goal["guard"].setdefault("functional_evidence_digests", [])
        goal["guard"].setdefault("last_error_replan", None)
        goal["guard"].setdefault(
            "credited_passes", sorted(_passed(goal)) if _is_vnext(goal) else []
        )
    return goal


def _is_vnext(goal: dict) -> bool:
    constructor = goal.get("x_constructor")
    return isinstance(constructor, dict) and constructor.get("schema_version") == 1


_SCOPE_ID = re.compile(r"^[A-Za-z0-9_.:@/-]+$")


def _tenancy_view(goal: dict | None = None) -> dict:
    view = {"fields": ["project", "agent", "order"], "rule": TENANCY_RULE}
    if goal:
        view["project"] = str(goal.get("project") or "")
        view["agent"] = str(goal.get("agent") or "")
        view["order"] = goal.get("order") or 0
    return view


def _scope_id(value, *, limit: int = 100) -> str | None:
    """Return a tenant id, '' when absent, or None when the value is not usable."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return ""
    if len(text) > limit or not _SCOPE_ID.fullmatch(text):
        return None
    return text


def _order_value(value) -> int | None:
    """Positive queue position, 0 when unset, or None when the value is not usable."""
    if value is None or value == "":
        return 0
    if type(value) is not int or value < 0 or value > 10000:
        return None
    return value


def _next_order(project: str) -> int:
    highest = 0
    for data in _iter_goals():
        if str(data.get("project") or "") != project:
            continue
        current = data.get("order") or 0
        if type(current) is int and current > highest:
            highest = current
    return highest + 1


def _norm_binding(raw, chat_id: str = "") -> dict:
    binding = {}
    if isinstance(raw, dict):
        for key in ("chat_id", "project", "run_id"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                binding[key] = value.strip()[:200]
    if chat_id:
        binding["chat_id"] = chat_id
    return binding


def _norm_automation(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "cursor_stop_checkpoint": raw.get("cursor_stop_checkpoint") is True,
        "telegram_checkpoint": raw.get("telegram_checkpoint") is True,
    }


def _norm_verification(raw, *, identity_required: bool) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "identity_required": identity_required,
        "separation": "declared-agent",
        "strong_identity_requires_verifier_token": raw.get(
            "strong_identity_requires_verifier_token", True
        )
        is not False,
    }


def _load(goal_id: str) -> dict | None:
    path = _path(goal_id)
    if not path.is_file():
        return None
    return _upgrade(json.loads(path.read_text(encoding="utf-8")))


def _domain_state(goal: dict) -> dict:
    """Fields allowed in the scoped read API. Legacy evidence stays in the goal."""
    state = {
        key: goal.get(key)
        for key in ("status", "completed", "verified", "project", "agent", "order", "verified_by")
    }
    state["criteria"] = {
        c["id"]: {"status": c["status"], "required": c["required"], "evidence_count": len(c.get("evidence", []))}
        for c in goal.get("criteria", [])
    }
    state["guard"] = {
        key: goal.get("guard", {}).get(key, 0)
        for key in ("no_progress", "replans", "same_error_retries")
    }
    state["increment_count"] = len(goal.get("increments", []))
    state["failure_count"] = len(goal.get("failures", []))
    return state


def _domain_digest(goal: dict) -> str:
    return _canonical_digest({k: v for k, v in goal.items() if k not in {"updated_at", "_chronology"}})


def _record_revision(goal: dict, previous: dict | None, action: str, actor: str, reason: str, now: int) -> None:
    digest = _domain_digest(goal)
    previous_digest = None if previous is None else _domain_digest(previous)
    if previous is None:
        journal = {"generation": uuid.uuid4().hex, "revision": 0, "records": [], "ack": 0, "receipts": {}}
        before = {}
    else:
        journal = previous.get("_chronology")
        before = _domain_state(previous)
        if journal is None or journal.get("digest") != previous_digest:
            # A pre-journal file or a period of writing with a previous version.
            # Record what was actually observed at this instant.
            if journal is None:
                journal = {"revision": 0, "records": [], "ack": 0, "receipts": {}}
            journal["generation"] = uuid.uuid4().hex
            journal["observation"] = {
                "revision": journal["revision"], "at": now, "action": "observed",
                "project": previous.get("project"), "state": before,
            }
        if previous.get("project") != goal.get("project"):
            journal["generation"] = uuid.uuid4().hex
            before = {}
    after = _domain_state(goal)
    if digest != previous_digest:
        journal["revision"] += 1
        journal["records"].append({
            "revision": journal["revision"], "at": now, "action": action or "updated",
            "project": goal.get("project"), "actor": _scope_id(actor) or None,
            "reason": reason[:1024] or None,
            "changes": {key: {"before": before.get(key), "after": value}
                        for key, value in after.items() if before.get(key) != value},
        })
    journal["digest"] = digest
    goal["_chronology"] = journal


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(filename, path)
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


def _persist(goal: dict) -> None:
    _atomic_json(_path(str(goal["id"])), goal)


def _save(
    goal: dict, *, action: str = "", actor: str = "", reason: str = "",
    command: dict | None = None, code: int = 200, outcome: dict | None = None,
) -> dict:
    now = _now()
    if CHRONOLOGY_WRITES and CHRONOLOGY_PROJECT and goal.get("project") == CHRONOLOGY_PROJECT:
        _record_revision(goal, _load(str(goal["id"])), action, actor, reason, now)
    goal["updated_at"] = now
    if command is not None:
        journal = goal["_chronology"]
        result = {key: (outcome or {})[key] for key in ("stop", "code", "skipped")
                  if key in (outcome or {})}
        increment = (outcome or {}).get("increment")
        if isinstance(increment, dict):
            result["increment_id"] = increment.get("id")
        journal["receipts"][command["scope"]] = {
            "request": command["request"], "code": code,
            "response": {"ok": code < 400, "receipt": {
                "id": goal["id"], "revision": journal["revision"], "status": goal["status"], "result": result,
            }},
        }
    _persist(goal)
    return goal


def _chronology_principal(headers) -> dict | None:
    authorization = headers.get("Authorization", "")
    if not CHRONOLOGY_AUTH_FILE or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{32,128}", authorization):
        return None
    try:
        registry = json.loads(Path(CHRONOLOGY_AUTH_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(registry, dict):
        return None
    digest = hashlib.sha256(authorization[7:].encode("ascii")).hexdigest()
    for known, principal in registry.items():
        if hmac.compare_digest(known.encode("utf-8"), digest.encode("ascii")) and isinstance(principal, dict):
            if _scope_id(principal.get("project")) and _scope_id(principal.get("agent")):
                return principal
    return None


def _chronology_access(goal: dict, principal: dict | None) -> bool:
    return bool(principal and CHRONOLOGY_PROJECT and goal.get("project") == CHRONOLOGY_PROJECT == principal["project"] and (
        goal.get("agent") == principal["agent"] or principal.get("project_read") is True
    ))


def _revision_page(goal: dict, query: dict) -> tuple[int, dict]:
    try:
        if set(query) - {"after", "through", "limit", "generation"} or any(len(values) != 1 for values in query.values()):
            raise ValueError()
        after = int(query.get("after", ["0"])[0])
        limit = int(query.get("limit", ["20"])[0])
        if after < 0 or not 1 <= limit <= 30:
            raise ValueError()
        journal = goal.get("_chronology")
        if not journal:
            return 200, {"ok": True, "revision": 0, "observed_at": _now(), "state": _domain_state(goal), "records": []}
        through = int(query.get("through", [str(journal["revision"])])[0])
        if not 0 <= after <= through <= journal["revision"]:
            raise ValueError()
    except ValueError:
        return 400, {"ok": False, "error": "invalid revision page"}
    generation = journal["generation"]
    if "generation" in query and query["generation"][0] != generation:
        return 409, {"ok": False, "error": "journal generation changed; restart from a new page"}
    rows = []
    for row in journal["records"]:
        if row.get("project") == goal["project"] and after < row["revision"] <= through:
            rows.append(row)
            if len(rows) > limit:
                break
    observation = journal.get("observation")
    if observation and observation.get("project") != goal["project"]:
        observation = None
    return 200, {
        "ok": True, "generation": generation, "through": through, "observation": observation,
        "current_gap": journal.get("digest") != _domain_digest(goal),
        "records": rows[:limit], "next_after": rows[limit - 1]["revision"] if len(rows) > limit else None,
    }


def _replay(goal: dict, command: dict) -> tuple[int, dict] | None:
    stored = goal.get("_chronology", {}).get("receipts", {}).get(command["scope"])
    if stored is None:
        return None
    if stored["request"] != command["request"]:
        return 409, {"ok": False, "error": "command key was used with different arguments"}
    return stored["code"], stored["response"]


def _journal_maintenance(goal: dict, operation: str, body: dict) -> tuple[int, dict]:
    journal = goal.get("_chronology")
    through = body.get("through")
    if not journal or type(through) is not int or not 1 <= through <= journal["revision"]:
        return 400, {"ok": False, "error": "valid revision required"}
    if operation == "ack":
        if through > journal["ack"]:
            journal["ack"] = through
            _persist(goal)
        return 200, {"ok": True, "acknowledged": journal["ack"]}
    segment = {
        "id": goal["id"], "generation": journal["generation"], "through": through,
        "records": [row for row in journal["records"]
                    if row["revision"] <= through and row.get("project") == goal["project"]],
    }
    digest = _canonical_digest(segment)
    path = DATA / "chronology-archives" / goal["id"] / (digest.removeprefix("sha256:") + ".json")
    if not path.exists():
        _atomic_json(path, segment)
    if _canonical_digest(json.loads(path.read_text(encoding="utf-8"))) != digest:
        return 409, {"ok": False, "error": "archive integrity check failed"}
    archives = journal.setdefault("archives", {})
    if digest not in archives:
        archives[digest] = through
        _persist(goal)
    return 200, {"ok": True, "through": through, "digest": digest}


def _sig(text: str) -> str:
    return hashlib.sha256(" ".join(text.lower().split()).encode("utf-8")).hexdigest()[:16]


def _canonical_digest(value) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _constructor_catalog() -> dict:
    explicit = os.environ.get("HOH_GOAL_CATALOG", "").strip()
    if explicit:
        candidates = [Path(explicit)]
    else:
        candidates = [Path(__file__).resolve().parent / "references" / "catalog.v1.json"]
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        raise ValueError("catalog is unavailable")
    if path.stat().st_size > 64 * 1024:
        raise ValueError("catalog is too large")
    catalog = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(catalog, dict)
        or catalog.get("catalog_version") != 1
        or not isinstance(catalog.get("locked_modules"), list)
        or not isinstance(catalog.get("roles"), dict)
        or not isinstance(catalog.get("modules"), dict)
        or not isinstance(catalog.get("presets"), dict)
    ):
        raise ValueError("catalog has an invalid structure")
    return catalog


def _constructor_instruction_error(
    instructions, selected_roles: set[str], selected_modules: set[str]
) -> str:
    if not isinstance(instructions, list) or len(instructions) > 20:
        return "instructions must be a list with at most 20 entries"
    seen: set[str] = set()
    total_chars = 0
    for instruction in instructions:
        if not isinstance(instruction, dict) or set(instruction) != {
            "id",
            "kind",
            "text",
            "roles",
            "modules",
        }:
            return "instruction shape mismatch"
        instruction_id = instruction.get("id")
        if (
            not isinstance(instruction_id, str)
            or not _ITEM_ID.fullmatch(instruction_id)
            or instruction_id in seen
        ):
            return "instruction id is invalid or duplicated"
        seen.add(instruction_id)
        kind = instruction.get("kind")
        text = instruction.get("text")
        if kind not in {"constraint", "preference", "context"}:
            return "instruction kind is invalid"
        if (
            not isinstance(text, str)
            or text != text.strip()
            or not 1 <= len(text) <= 1000
        ):
            return "instruction text is invalid"
        total_chars += len(text)
        for field, allowed in (
            ("roles", selected_roles),
            ("modules", selected_modules),
        ):
            values = instruction.get(field)
            if (
                not isinstance(values, list)
                or len(values) > 32
                or len(values) != len(set(values))
                or any(
                    not isinstance(value, str)
                    or not _ITEM_ID.fullmatch(value)
                    or value not in allowed
                    for value in values
                )
            ):
                return f"instruction {field} are invalid"
    if total_chars > 6000:
        return "custom instruction text exceeds 6000 characters"
    return ""


def _constructor_catalog_error(body: dict, constructor: dict) -> str:
    try:
        catalog = _constructor_catalog()
        roles_catalog = catalog["roles"]
        modules_catalog = catalog["modules"]
        presets = catalog["presets"]
        locked = catalog["locked_modules"]

        if set(constructor) != _CONSTRUCTOR_FIELDS:
            return "constructor fields do not match schema v1"
        if constructor.get("catalog_digest") != _canonical_digest(catalog):
            return "catalog digest does not match the installed catalog"

        preset_id = constructor.get("preset")
        preset = presets.get(preset_id) if isinstance(preset_id, str) else None
        if not isinstance(preset, dict):
            return "preset is unknown"
        if body.get("profile") != preset.get("profile"):
            return "profile does not match catalog preset"

        modules = constructor.get("modules")
        if (
            not isinstance(modules, list)
            or not modules
            or len(modules) != len(set(modules))
            or any(not isinstance(module_id, str) for module_id in modules)
        ):
            return "module selection is invalid"
        if modules[: len(locked)] != locked:
            return "locked catalog modules are missing or reordered"
        if any(module_id not in modules_catalog for module_id in modules):
            return "module selection contains an unknown module"
        selected_modules = set(modules)

        autonomy = body.get("autonomy_class")
        if autonomy not in AUTONOMY_LEVEL:
            return "autonomy_class is invalid"
        required_approvals: set[str] = set()
        required_roles = {"planner", "recon", "verifier"}
        for module_id in modules:
            module = modules_catalog[module_id]
            if not isinstance(module, dict):
                return "catalog module is invalid"
            if any(required not in selected_modules for required in module.get("requires", [])):
                return f"module dependency is missing for {module_id}"
            if any(conflict in selected_modules for conflict in module.get("conflicts", [])):
                return f"module conflict is selected for {module_id}"
            minimum = module.get("min_autonomy", "A0")
            if minimum not in AUTONOMY_LEVEL or AUTONOMY_LEVEL[autonomy] < AUTONOMY_LEVEL[minimum]:
                return f"module {module_id} requires {minimum} or higher"
            required_roles.update(module.get("roles", []))
            if module.get("approval"):
                required_approvals.add(module["approval"])

        roles = constructor.get("roles")
        if (
            not isinstance(roles, list)
            or len(roles) != len(set(roles))
            or any(not isinstance(role, str) or role not in roles_catalog for role in roles)
        ):
            return "role selection is invalid"
        expected_roles = [role for role in roles_catalog if role in set(roles)]
        if roles != expected_roles or not required_roles <= set(roles):
            return "required catalog roles are missing or reordered"
        if body.get("roster") != roles:
            return "top-level roster does not match constructor roles"
        for criterion in body.get("criteria", []):
            criterion_role = criterion.get("role") if isinstance(criterion, dict) else None
            if criterion_role and criterion_role not in roles:
                return "criterion uses an unselected role"

        expected_capabilities = sorted(
            {
                capability
                for module_id in modules
                for capability in modules_catalog[module_id].get("capabilities", [])
            }
        )
        if not expected_capabilities:
            return "module selection provides no capability"
        if (
            constructor.get("capabilities") != expected_capabilities
            or body.get("capabilities") != expected_capabilities
        ):
            return "capability envelope does not match catalog modules"
        if constructor.get("approvals") != sorted(required_approvals):
            return "approval envelope does not match catalog modules"

        expected_fragments = [
            {
                "id": module_id,
                "category": str(modules_catalog[module_id].get("category") or "other"),
                "instruction": str(modules_catalog[module_id]["instruction"]),
                "roles": list(modules_catalog[module_id].get("roles") or []),
                "capabilities": list(
                    modules_catalog[module_id].get("capabilities") or []
                ),
                "locked": bool(modules_catalog[module_id].get("locked")),
            }
            for module_id in modules
        ]
        if constructor.get("module_instructions") != expected_fragments:
            return "module instructions do not match the installed catalog"
        expected_contracts = [
            {"id": role, "description": str(roles_catalog[role]["description"])}
            for role in roles
        ]
        if constructor.get("role_contracts") != expected_contracts:
            return "role contracts do not match the installed catalog"
        if constructor.get("precedence") != _CONSTRUCTOR_PRECEDENCE:
            return "instruction precedence is invalid"

        context = constructor.get("context")
        if not isinstance(context, dict) or set(context) != {"mode", "max_bytes"}:
            return "context shape is invalid"
        if context.get("mode") != "role-current-criterion":
            return "context mode is invalid"
        max_bytes = context.get("max_bytes")
        if (
            not isinstance(max_bytes, int)
            or isinstance(max_bytes, bool)
            or not 2048 <= max_bytes <= 24000
        ):
            return "context.max_bytes is invalid"
        instruction_error = _constructor_instruction_error(
            constructor.get("instructions"), set(roles), selected_modules
        )
        if instruction_error:
            return instruction_error
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return "installed constructor catalog is unavailable or invalid"
    return ""


def _norm_criteria(raw, *, preserve_runtime: bool = False) -> list[dict]:
    out = []
    for i, item in enumerate(raw or []):
        if isinstance(item, str):
            item = {"id": f"C{i + 1:02d}", "description": item}
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "UNKNOWN").upper()
        raw_evidence = item.get("evidence", [])
        if isinstance(raw_evidence, str):
            raw_evidence = [raw_evidence]
        elif not isinstance(raw_evidence, list):
            raw_evidence = []
        criterion = {
            "id": str(item.get("id") or f"C{i + 1:02d}"),
            "required": bool(item.get("required", True)),
            "description": str(item.get("description") or ""),
            "status": status if status in CRIT_STATUS else "UNKNOWN",
            "evidence": [
                evidence.strip()
                for evidence in raw_evidence
                if isinstance(evidence, str) and evidence.strip()
            ],
            "role": str(item.get("role") or ""),
        }
        if preserve_runtime and isinstance(item.get("set_by"), str) and item["set_by"].strip():
            criterion["set_by"] = item["set_by"].strip()[:200]
        if preserve_runtime:
            raw_actors = item.get("evidence_actors", [])
            if not isinstance(raw_actors, list):
                raw_actors = []
            evidence_actors = [
                actor.strip()[:200]
                for actor in raw_actors
                if isinstance(actor, str) and actor.strip()
            ]
            if evidence_actors:
                criterion["evidence_actors"] = list(dict.fromkeys(evidence_actors))
        out.append(criterion)
    return out


def _constructor_error(body: dict) -> str:
    """Validate the security-relevant envelope of constructor v1 output.

    The compiler owns the rich catalog schema. The kernel independently checks the
    invariants that select stricter runtime semantics and bound capability authority.
    """
    if "x_constructor" not in body:
        return ""
    constructor = body.get("x_constructor")
    if not isinstance(constructor, dict) or constructor.get("schema_version") != 1:
        return "invalid constructor contract: unsupported schema_version"

    for digest_name in ("catalog_digest", "manifest_digest"):
        if not isinstance(constructor.get(digest_name), str) or not _DIGEST.fullmatch(
            constructor[digest_name]
        ):
            return f"invalid constructor contract: {digest_name}"
    if constructor.get("custom_can_expand_authority") is not False:
        return "invalid constructor contract: custom instructions cannot expand authority"

    goal_text = body.get("goal")
    if not isinstance(goal_text, str) or not 5 <= len(goal_text.strip()) <= 500:
        return "invalid constructor contract: goal must be 5 to 500 characters"
    owner = body.get("owner", "")
    if not isinstance(owner, str) or len(owner.strip()) > 100:
        return "invalid constructor contract: owner must be a string up to 100 characters"

    criteria = body.get("criteria")
    if not isinstance(criteria, list) or not 2 <= len(criteria) <= 8:
        return "invalid constructor contract: criteria must contain 2 to 8 entries"
    criterion_ids = [item.get("id") for item in criteria if isinstance(item, dict)]
    if (
        len(criterion_ids) != len(criteria)
        or any(not isinstance(item, str) or not _CRITERION_ID.fullmatch(item) for item in criterion_ids)
        or len(set(criterion_ids)) != len(criterion_ids)
    ):
        return "invalid constructor contract: criterion ids must be unique"
    for criterion in criteria:
        if set(criterion) - {"id", "required", "description", "status", "evidence", "role"}:
            return "invalid constructor contract: unknown criterion field"
        description = criterion.get("description")
        if (
            not isinstance(description, str)
            or description != description.strip()
            or not 5 <= len(description) <= 500
        ):
            return "invalid constructor contract: criterion description"
        if not isinstance(criterion.get("required"), bool):
            return "invalid constructor contract: criterion required must be boolean"
        if not isinstance(criterion.get("role", ""), str):
            return "invalid constructor contract: criterion role must be a string"
        status = criterion.get("status", "UNKNOWN")
        evidence = criterion.get("evidence", [])
        if status not in CRIT_STATUS:
            return "invalid constructor contract: criterion status"
        if not isinstance(evidence, list) or any(
            not isinstance(item, str) or not item.strip() for item in evidence
        ):
            return "invalid constructor contract: criterion evidence"
        if status == "PASS" and not evidence:
            return "invalid constructor contract: PASS criterion requires evidence"
    if not any(criterion["required"] for criterion in criteria):
        return "invalid constructor contract: at least one criterion must be required"

    policy = body.get("policy", {})
    if not isinstance(policy, dict):
        return "invalid constructor contract: policy must be an object"
    unknown_policy = set(policy) - set(DEFAULT_POLICY)
    if unknown_policy:
        return "invalid constructor contract: unknown policy field"
    for key, value in policy.items():
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 20:
            return f"invalid constructor contract: policy.{key} must be an integer between 1 and 20"

    capabilities = body.get("capabilities")
    constructor_capabilities = constructor.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        return "invalid constructor contract: capabilities must be non-empty"
    if not isinstance(constructor_capabilities, list) or not constructor_capabilities:
        return "invalid constructor contract: constructor capabilities must be non-empty"
    if any(not isinstance(item, str) or not item.strip() for item in capabilities):
        return "invalid constructor contract: capability ids must be non-empty strings"
    if any(not isinstance(item, str) or not item.strip() for item in constructor_capabilities):
        return "invalid constructor contract: constructor capability ids are invalid"
    if set(capabilities) != set(constructor_capabilities):
        return "invalid constructor contract: capability envelope mismatch"

    top_chat = body.get("chat_id", "")
    if (
        not isinstance(top_chat, str)
        or len(top_chat.strip()) > 100
        or any(ord(char) < 32 or ord(char) == 127 for char in top_chat)
    ):
        return "invalid constructor contract: chat_id must be a string up to 100 characters"
    binding = body.get("binding", {})
    if not isinstance(binding, dict):
        return "invalid constructor contract: binding must be an object"
    unknown_binding = set(binding) - {"chat_id", "project", "run_id"}
    if unknown_binding:
        return "invalid constructor contract: unknown binding field"
    for key, value in binding.items():
        if (
            not isinstance(value, str)
            or len(value.strip()) > 200
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            return f"invalid constructor contract: binding.{key}"
    if top_chat.strip() and binding.get("chat_id") and top_chat.strip() != binding["chat_id"].strip():
        return "invalid constructor contract: chat_id conflicts with binding.chat_id"

    automation = body.get("automation", {})
    if not isinstance(automation, dict):
        return "invalid constructor contract: automation must be an object"
    unknown_automation = set(automation) - {
        "cursor_stop_checkpoint",
        "telegram_checkpoint",
    }
    if unknown_automation:
        return "invalid constructor contract: unknown automation field"
    if any(not isinstance(value, bool) for value in automation.values()):
        return "invalid constructor contract: automation values must be boolean"
    run_id = binding.get("run_id", "").strip()
    if run_id and not _RUN_ID.fullmatch(run_id):
        return "invalid constructor contract: binding.run_id"
    effective_chat = top_chat.strip() or str(binding.get("chat_id") or "").strip()
    if automation.get("telegram_checkpoint") and not (effective_chat and run_id):
        return "invalid constructor contract: telegram_checkpoint requires chat_id and run_id"
    if automation.get("cursor_stop_checkpoint") and not run_id:
        return "invalid constructor contract: cursor_stop_checkpoint requires run_id"

    for field in ("modules", "roles", "instructions"):
        if not isinstance(constructor.get(field), list):
            return f"invalid constructor contract: {field} must be a list"
    context = constructor.get("context")
    if not isinstance(context, dict):
        return "invalid constructor contract: context must be an object"
    max_bytes = context.get("max_bytes")
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 2048 <= max_bytes <= 24000:
        return "invalid constructor contract: context.max_bytes"
    catalog_error = _constructor_catalog_error(body, constructor)
    if catalog_error:
        return f"invalid constructor contract: {catalog_error}"
    return ""


def _guard_base(goal: dict) -> dict:
    return {
        "checkpoints": [],
        "no_progress": 0,
        "replans": 0,
        "last_passed": sorted(_passed(goal)),
        "credited_passes": sorted(_passed(goal)) if _is_vnext(goal) else [],
        "last_evidence_count": _evidence_count(goal),
        "file_churn": {},
        "functional_evidence_digests": [],
        "last_error": None,
        "last_error_replan": None,
        "same_error_retries": 0,
    }


def _passed(goal: dict) -> set[str]:
    return {c["id"] for c in goal.get("criteria", []) if c.get("status") == "PASS"}


def _evidence_count(goal: dict) -> int:
    n = sum(len(c.get("evidence", [])) for c in goal.get("criteria", []))
    n += sum(
        1
        for increment in goal.get("increments", [])
        if increment.get("evidence")
        and (not _is_vnext(goal) or increment.get("status") == "EXECUTED")
    )
    return n


def _required_criteria_complete(goal: dict) -> bool:
    required = [criterion for criterion in goal.get("criteria", []) if criterion.get("required")]
    return bool(required) and all(
        criterion.get("status") == "PASS"
        and isinstance(criterion.get("evidence"), list)
        and any(
            isinstance(item, str) and item.strip()
            for item in criterion.get("evidence", [])
        )
        for criterion in required
    )


def _complete_candidate(goal: dict, note: str) -> None:
    if not _required_criteria_complete(goal):
        return
    newly_completed = not goal.get("completed") or goal.get("status") != "COMPLETED"
    goal["completed"] = True
    goal["status"] = "COMPLETED"
    if newly_completed:
        goal.setdefault("notes", []).append(note)


def _new_goal(body: dict, *, creator: str = "") -> dict:
    policy = dict(DEFAULT_POLICY)
    for k, v in (body.get("policy") or {}).items():
        if k in policy and isinstance(v, int) and v > 0:
            policy[k] = v
    autonomy = str(body.get("autonomy_class") or "A2").upper()
    profile = str(body.get("profile") or "general")
    caps = body.get("capabilities")
    constructor = body.get("x_constructor")
    if not (isinstance(constructor, dict) and constructor.get("schema_version") == 1):
        constructor = None
    chat_id = str(body.get("chat_id") or "").strip()
    project = str(body.get("project") or "").strip()
    agent = str(body.get("agent") or "").strip()
    order = int(body.get("order") or 0)
    criteria = _norm_criteria(body.get("criteria"))
    if constructor is not None and creator:
        for criterion in criteria:
            if criterion["status"] != "UNKNOWN" or criterion["evidence"]:
                criterion["set_by"] = creator
                criterion["evidence_actors"] = [creator]
    goal = {
        "id": f"g-{uuid.uuid4().hex[:12]}",
        "goal": str(body.get("goal") or "").strip(),
        "chat_id": chat_id,
        "owner": str(body.get("owner") or "").strip(),
        "project": project,
        "agent": agent,
        "order": order,
        "created_by": creator if constructor is not None else "",
        "profile": profile if profile in PROFILES else "general",
        "autonomy_class": autonomy if autonomy in AUTONOMY else "A2",
        "roster": [str(role) for role in body.get("roster")]
        if isinstance(body.get("roster"), list) and body.get("roster")
        else ["planner", "recon", "implementer", "verifier"],
        "capabilities": sorted({str(c) for c in caps}) if isinstance(caps, list) else None,
        "policy": policy,
        "criteria": criteria,
        "status": "PLANNED",
        "completed": False,
        "verified": False,
        "verified_by": None,
        "increments": [],
        "failures": [],
        "identical_failure_count": 0,
        "handoff": None,
        "created_at": _now(),
        "updated_at": _now(),
        "notes": [],
        "source": str(body.get("source") or ""),
        "binding": _norm_binding(body.get("binding"), chat_id),
        "automation": _norm_automation(body.get("automation")),
        "verification": _norm_verification(
            body.get("verification"), identity_required=constructor is not None
        ),
    }
    if project:
        goal["binding"]["project"] = project
    if constructor is not None:
        goal["x_constructor"] = constructor
    goal["guard"] = _guard_base(goal)
    return goal


def _tenant_rejected(body: dict) -> str | None:
    """Validate optional tenant fields. Empty means 'not set'."""
    project = _scope_id(body.get("project"))
    agent = _scope_id(body.get("agent"))
    order = _order_value(body.get("order"))
    if project is None:
        return "invalid project id"
    if agent is None:
        return "invalid agent id"
    if order is None:
        return "invalid order"
    if project == "" and order:
        return "order requires a project"
    body["project"] = project
    body["agent"] = agent
    if order:
        body["order"] = order
    elif project:
        body["order"] = _next_order(project)
    else:
        body["order"] = 0
    return None


def _apply_failure(goal: dict, reason: str) -> dict:
    reason = str(reason or "unspecified").strip() or "unspecified"
    key = _sig(reason)
    last = goal["failures"][-1]["key"] if goal["failures"] else ""
    goal["failures"].append({"at": _now(), "reason": reason, "key": key})
    goal["identical_failure_count"] = goal["identical_failure_count"] + 1 if key == last else 1
    if goal["identical_failure_count"] >= goal["policy"]["identical_failure_stop"]:
        goal["status"] = "STOPPED"
        goal["notes"].append("identical failures reached limit → STOPPED; change strategy or handoff")
    else:
        goal["status"] = "BLOCKED"
    return goal


def _cap_allowed(goal: dict, capability: str) -> tuple[bool, list[str]]:
    if not capability:
        return True, []
    goal_allow = goal.get("capabilities")
    if goal.get("autonomy_class") == "A4" and not _is_vnext(goal):
        goal_allow = None
    effective = None if goal_allow is None else set(goal_allow)
    if GLOBAL_CAPS is not None:
        effective = set(GLOBAL_CAPS) if effective is None else effective & GLOBAL_CAPS
    if effective is None:
        return True, []
    allow = sorted(effective)
    return capability in effective, allow


def _card(goal: dict) -> str:
    crit = goal.get("criteria", [])
    req = [c for c in crit if c.get("required")]
    passed = sum(1 for c in req if c.get("status") == "PASS")
    guard = goal.get("guard", {})
    parts = [f"🎯 {goal['id']} {goal['status']}"]
    if req:
        parts.append(f"{passed}/{len(req)} PASS")
    parts.append(f"guard {guard.get('no_progress', 0)}/{goal['policy']['max_stagnant_checkpoints']}")
    parts.append(goal.get("autonomy_class", "A2"))
    parts.append(goal.get("profile", "general"))
    if goal.get("project"):
        parts.append(f"project {goal['project']}")
    if goal.get("agent"):
        parts.append(f"agent {goal['agent']}")
    if goal.get("order"):
        parts.append(f"#{goal['order']}")
    if goal.get("verified"):
        parts.append(f"VERIFIED by {goal.get('verified_by') or 'verifier'}")
    elif goal.get("completed"):
        parts.append("COMPLETED≠VERIFIED")
    return " · ".join(parts)


def _checkpoint(goal: dict, body: dict) -> tuple[dict, str | None, int]:
    guard = goal.setdefault("guard", _guard_base(goal))
    passed = _passed(goal)
    ev_count = _evidence_count(goal)
    if _is_vnext(goal):
        credited = set(guard.get("credited_passes", []))
        gain = len(passed - credited)
    else:
        credited = set()
        gain = len(passed - set(guard.get("last_passed", [])))
    ev_gain = ev_count - int(guard.get("last_evidence_count", 0))
    functional_raw = body.get("functional_evidence")
    functional = [
        evidence
        for evidence in functional_raw
        if isinstance(evidence, str) and evidence.strip()
    ] if isinstance(functional_raw, list) else []
    functional_gain = len(functional)
    if _is_vnext(goal):
        # Free-form annotations are useful for audit context but cannot prove progress:
        # arbitrary fresh text (or a nonce) is neither persisted acceptance evidence nor PASS.
        functional_gain = 0
    # vNext progress is acceptance movement, not fresh prose/evidence volume.
    # Evidence remains visible for audit, but only a criterion's first PASS can
    # reset stagnation. Legacy goals retain the v0.2 heuristic.
    meaningful = (
        gain > 0
        if _is_vnext(goal)
        else gain > 0 or ev_gain > 0 or functional_gain > 0
    )
    guard["no_progress"] = 0 if meaningful else int(guard.get("no_progress", 0)) + 1
    churn = guard.setdefault("file_churn", {})
    changed_files_raw = body.get("changed_files")
    changed_files = changed_files_raw if isinstance(changed_files_raw, list) else []
    if _is_vnext(goal):
        # One checkpoint represents one observation of a path. Repeating the
        # same path in its JSON array must not manufacture a CHURN_STOP.
        changed_files = list(
            dict.fromkeys(
                item.strip()
                for item in changed_files
                if isinstance(item, str) and item.strip()
            )
        )
    for f in changed_files:
        if isinstance(f, str) and f:
            churn[f] = churn.get(f, 0) + (0 if meaningful else 1)
    cp = {
        "index": len(guard["checkpoints"]) + 1,
        "at": _now(),
        "note": str(body.get("note") or ""),
        "criterion_gain": gain,
        "evidence_gain": ev_gain,
        "functional_evidence_gain": functional_gain,
        "functional_evidence": functional,
        "changed_files": [f for f in changed_files if isinstance(f, str)],
        "meaningful": meaningful,
    }
    guard["checkpoints"].append(cp)
    guard["last_passed"] = sorted(passed)
    if _is_vnext(goal):
        guard["credited_passes"] = sorted(credited | passed)
    guard["last_evidence_count"] = ev_count
    if churn and max(churn.values()) >= 4:
        return cp, "CHURN_STOP", 43
    if guard["no_progress"] >= goal["policy"]["max_stagnant_checkpoints"]:
        return cp, "STAGNATION_REPLAN_REQUIRED", 42
    return cp, None, 0


def _import_v3(body: dict, *, creator: str = "") -> dict:
    policy = body.get("policy") or {}
    goal = _new_goal(
        {
            "goal": body.get("goal") or "imported goal",
            "criteria": body.get("criteria") or [],
            "profile": body.get("profile") or "dev-devops",
            "autonomy_class": body.get("autonomy_class") or "A4",
            "owner": body.get("owner") or "",
            "project": body.get("project") or "",
            "agent": body.get("agent") or "",
            "order": body.get("order") or 0,
            "chat_id": body.get("chat_id") or "",
            "roster": body.get("roster"),
            "capabilities": body.get("capabilities"),
            "source": body.get("source") or "goal.json v3",
            "binding": body.get("binding"),
            "automation": body.get("automation"),
            "verification": body.get("verification"),
            "x_constructor": body.get("x_constructor"),
            "policy": {k: policy[k] for k in DEFAULT_POLICY if isinstance(policy.get(k), int)},
        },
        creator=creator,
    )
    if _required_criteria_complete(goal):
        _complete_candidate(
            goal,
            "imported with all required PASS; COMPLETED != VERIFIED — call /verify as verifier",
        )
    elif goal["criteria"]:
        goal["status"] = "IN_PROGRESS"
    return goal


def _json_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length") or "0")
    if length <= 0:
        return {}
    if length > MAX_BODY_BYTES:
        raise BodyTooLarge(f"request body exceeds {MAX_BODY_BYTES} bytes")
    raw = handler.rfile.read(length)
    data = json.loads(raw.decode("utf-8")) if raw else {}
    if not isinstance(data, dict):
        raise ValueError("JSON object required")
    return data


def _compact_payload(payload: dict | list) -> dict | list:
    if not isinstance(payload, dict):
        return payload
    keep = {
        key: value
        for key, value in payload.items()
        if key
        in {
            "ok",
            "error",
            "stop",
            "code",
            "card",
            "line",
            "status",
            "active",
            "id",
            "not_passed",
            "allowed",
            "retries",
            "limit",
            "signature",
            "checkpoint",
            "increment",
            "criterion",
            "replans",
            "skipped",
            "reason",
            "continuation",
        }
    }
    goal = payload.get("goal")
    if isinstance(goal, dict):
        keep.setdefault("id", goal.get("id"))
        keep.setdefault("status", goal.get("status"))
        keep.setdefault("card", _card(goal))
    increment = keep.get("increment")
    if isinstance(increment, dict):
        keep["increment"] = {
            key: increment.get(key)
            for key in ("id", "status", "capability", "criterion")
        }
    checkpoint = keep.get("checkpoint")
    if isinstance(checkpoint, dict):
        keep["checkpoint"] = {
            key: checkpoint.get(key)
            for key in ("index", "meaningful", "criterion_gain", "evidence_gain", "accepted")
            if key in checkpoint
        }
    criterion = keep.get("criterion")
    if isinstance(criterion, dict):
        keep["criterion"] = {
            key: criterion.get(key)
            for key in ("id", "status", "required")
        }
    return keep


def _send(handler: BaseHTTPRequestHandler, code: int, payload: dict | list) -> None:
    if isinstance(payload, dict) and isinstance(payload.get("goal"), dict):
        goal = payload["goal"]
        private_fields = {"_chronology", "continuation"}
        if private_fields & goal.keys():
            payload = {**payload, "goal": {k: v for k, v in goal.items() if k not in private_fields}}
    if "return=minimal" in (handler.headers.get("Prefer") or "").lower() and (
        not isinstance(payload, dict) or not {"records", "receipt"} & payload.keys()
    ):
        payload = _compact_payload(payload)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _route(path: str) -> tuple[str, list[str]] | None:
    parts = [p for p in path.split("/") if p]
    if len(parts) < 3 or parts[0] != "v1" or parts[1] != "goals":
        return None
    return parts[2], parts[3:]


def _iter_goals() -> list[dict]:
    folder = DATA / "goals"
    if not folder.is_dir():
        return []
    return [_upgrade(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(folder.glob("g-*.json"))]


def _list_goals(status_filter: str, project: str = "", agent: str = "") -> list[dict]:
    rows = []
    for data in _iter_goals():
        if status_filter and data.get("status") != status_filter:
            continue
        if project and str(data.get("project") or "") != project:
            continue
        if agent and str(data.get("agent") or "") != agent:
            continue
        rows.append(
            {
                "id": data.get("id"),
                "status": data.get("status"),
                "goal": data.get("goal"),
                "verified": data.get("verified"),
                "profile": data.get("profile"),
                "project": data.get("project") or "",
                "agent": data.get("agent") or "",
                "order": data.get("order") or 0,
                "updated_at": data.get("updated_at"),
            }
        )
    return rows


def _active_goal(
    chat_id: str,
    owner: str,
    run_id: str = "",
    project: str = "",
    agent: str = "",
) -> tuple[dict | None, bool, list[str]]:
    """One non-terminal goal for a scope.

    A project or agent scope uses queue order. Several matches with a missing
    or repeated order fail closed. An unscoped call keeps the previous
    newest-update choice so existing chat cards do not change.
    """
    matches = []
    for data in _iter_goals():
        if data.get("status") in INACTIVE:
            continue
        if chat_id and str(data.get("chat_id") or "") != chat_id:
            continue
        if owner and str(data.get("owner") or "") != owner:
            continue
        if project and str(data.get("project") or "") != project:
            continue
        if agent and str(data.get("agent") or "") != agent:
            continue
        bound_run = str((data.get("binding") or {}).get("run_id") or "")
        if run_id and bound_run != run_id:
            continue
        if not run_id and bound_run:
            continue
        matches.append(data)
    ids = [str(data.get("id") or "") for data in matches]
    # An exact automatic run binding must identify one goal or none. Picking a
    # timestamp/id winner here could checkpoint the wrong goal.
    if chat_id and run_id and len(matches) > 1:
        return None, True, ids
    if (project or agent) and len(matches) > 1:
        orders = []
        for data in matches:
            current = data.get("order") or 0
            if type(current) is not int or current < 1:
                return None, True, ids
            orders.append(current)
        if len(set(orders)) != len(orders):
            return None, True, ids
        matches.sort(key=lambda data: int(data.get("order") or 0))
        return matches[0], False, []
    best = None
    for data in matches:
        if best is None or int(data.get("updated_at") or 0) > int(best.get("updated_at") or 0):
            best = data
    return best, False, []


def _context_text(value, limit: int) -> str:
    """Bound legacy text before it crosses the compact-context boundary."""
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _context_state(goal: dict, role: str, criterion_id: str = "") -> dict:
    """Return only the live fields needed to render one role's current card.

    Goal ledgers are intentionally excluded: old goals may have hundreds of
    checkpoints and increments, while role context only needs the outcome,
    current criterion, authority envelope and applicable instructions.
    """
    constructor = goal.get("x_constructor")
    is_vnext = isinstance(constructor, dict) and constructor.get("schema_version") == 1
    raw_roles = constructor.get("roles") if is_vnext else goal.get("roster")
    selected_roles = [item for item in (raw_roles or []) if isinstance(item, str)]
    if role not in selected_roles:
        raise ValueError(f"role is not selected: {role}")

    criteria = goal.get("criteria") if isinstance(goal.get("criteria"), list) else []
    criterion = None
    if criterion_id:
        criterion = next(
            (
                item
                for item in criteria
                if isinstance(item, dict) and item.get("id") == criterion_id
            ),
            None,
        )
        if criterion is None:
            raise ValueError(f"unknown criterion: {criterion_id}")
        assigned = str(criterion.get("role") or "")
        if assigned and assigned != role and role not in {"reviewer", "verifier"}:
            raise ValueError(f"criterion {criterion_id} is assigned to role {assigned}")
    else:
        criterion = next(
            (
                item
                for item in criteria
                if isinstance(item, dict)
                and item.get("required") is not False
                and item.get("status") != "PASS"
                and (
                    not item.get("role")
                    or item.get("role") == role
                    or role in {"reviewer", "verifier"}
                )
            ),
            None,
        )

    compact_criteria = []
    if criterion is not None:
        evidence = [
            _context_text(item, 512)
            for item in (criterion.get("evidence") or [])[:8]
            if isinstance(item, str) and item.strip()
        ]
        evidence_actors = [
            _context_text(item, 200)
            for item in (criterion.get("evidence_actors") or [])[:16]
            if isinstance(item, str) and item.strip()
        ]
        compact_criteria.append(
            {
                "id": _context_text(criterion.get("id"), 32),
                "required": criterion.get("required") is not False,
                "description": _context_text(criterion.get("description"), 1000),
                "status": _context_text(criterion.get("status") or "UNKNOWN", 32),
                "role": _context_text(criterion.get("role"), 64),
                "evidence": evidence,
                "set_by": _context_text(criterion.get("set_by"), 200),
                "evidence_actors": evidence_actors,
            }
        )

    capabilities = goal.get("capabilities")
    if isinstance(capabilities, list):
        capabilities = [
            _context_text(item, 64)
            for item in capabilities[:32]
            if isinstance(item, str) and item
        ]
    else:
        capabilities = None
    state = {
        "id": goal.get("id"),
        "goal": _context_text(goal.get("goal"), 2000),
        "status": _context_text(goal.get("status") or "PLANNED", 32),
        "profile": _context_text(goal.get("profile") or "general", 64),
        "autonomy_class": _context_text(goal.get("autonomy_class") or "A0", 8),
        "roster": [role],
        "capabilities": capabilities,
        "criteria": compact_criteria,
        "source": _context_text(goal.get("source"), 200),
        "tenancy": _tenancy_view(goal),
    }

    if is_vnext:
        fragments = [
            item
            for item in (constructor.get("module_instructions") or [])
            if isinstance(item, dict)
            and (
                item.get("locked")
                or not item.get("roles")
                or role in item.get("roles", [])
            )
        ]
        applicable_modules = {
            str(item.get("id")) for item in fragments if item.get("id")
        }
        instructions = [
            item
            for item in (constructor.get("instructions") or [])
            if isinstance(item, dict)
            and (not item.get("roles") or role in item.get("roles", []))
            and (
                not item.get("modules")
                or bool(set(item.get("modules", [])) & applicable_modules)
            )
        ]
        role_contracts = [
            item
            for item in (constructor.get("role_contracts") or [])
            if isinstance(item, dict) and item.get("id") == role
        ]
        state["x_constructor"] = {
            "schema_version": 1,
            "preset": constructor.get("preset"),
            "modules": [
                item
                for item in (constructor.get("modules") or [])
                if item in applicable_modules
            ],
            "roles": [role],
            "capabilities": sorted(
                {
                    str(capability)
                    for item in fragments
                    for capability in (item.get("capabilities") or [])
                }
            ),
            "approvals": list(constructor.get("approvals") or []),
            "instructions": instructions,
            "module_instructions": fragments,
            "role_contracts": role_contracts,
            "context": dict(constructor.get("context") or {}),
            "catalog_digest": constructor.get("catalog_digest"),
            "manifest_digest": constructor.get("manifest_digest"),
            "precedence": list(constructor.get("precedence") or []),
            "custom_can_expand_authority": False,
        }
        # The top-level compatibility field must carry the same role-scoped
        # envelope; otherwise compact context leaks goal-wide authority.
        state["capabilities"] = list(state["x_constructor"]["capabilities"])
    return state


def _continuation_identity(goal: dict, headers, caller: str, *, adapter_only: bool) -> bool:
    principal = _chronology_principal(headers)
    return bool(
        principal and CHRONOLOGY_PROJECT and
        principal["project"] == goal.get("project") == CHRONOLOGY_PROJECT and
        principal["agent"] == caller and principal.get("write") is True and
        ((caller == CONTINUATION_ADAPTER and principal.get("continuation_adapter") is True) or
         (not adapter_only and caller == goal.get("agent")))
    )


def _continuation(goal: dict, body: dict) -> tuple[int, dict]:
    """Change a lease under the mutation lock; never start a process."""
    def denied(reason: str, code: int = 409) -> tuple[int, dict]:
        return code, {"ok": False, "reason": reason, "continuation": None}

    operation = body.get("operation")
    if operation not in ("enable", "claim", "finish", "pause"):
        return denied("invalid-operation", 400)
    if goal.get("status") == "VERIFIED" or goal.get("verified"):
        return denied("goal-inactive")
    binding = goal.get("binding") or {}
    if any(not isinstance(body.get(key), str) or not body[key] or body[key] != binding.get(key)
           for key in ("project", "chat_id", "run_id")) or (
        body["project"] != goal.get("project") or body["chat_id"] != goal.get("chat_id") or not goal.get("agent")
    ):
        return denied("binding-mismatch")
    state = goal.get("continuation") or {"enabled": False}
    checkpoints = (goal.get("guard") or {}).get("checkpoints") or []
    checkpoint_index = len(checkpoints)
    if operation in ("claim", "finish") and state.get("binding") is not None and (
        state["binding"] != binding or state.get("agent") != goal["agent"] or
        state.get("adapter") != CONTINUATION_ADAPTER
    ):
        return denied("binding-mismatch")

    complete = goal.get("status") == "COMPLETED" or goal.get("completed") or _required_criteria_complete(goal)
    active = goal.get("status") in CONTINUATION_STATUSES
    automation = goal.get("automation") or {}
    opted_in = automation.get("telegram_checkpoint") is True and automation.get("cursor_stop_checkpoint") is False
    if operation == "pause":
        # A pause or deadline does not prove that the claimed process exited.
        state = {**state, "enabled": False, "reason": "paused"}
    elif operation == "finish":
        lease = state.get("lease")
        if not lease:
            return denied("no-lease")
        if body.get("ticket") != lease.get("ticket"):
            return denied("ticket-mismatch")
        if body.get("session_id") != binding["run_id"]:
            return denied("session-mismatch")
        reason = body.get("outcome")
        if reason not in ("success", "failed", "cancelled", "timed_out", "interrupted"):
            return denied("invalid-outcome", 400)
        if reason == "success":
            if complete:
                reason = "verification-required"
            elif not active:
                reason = "goal-inactive"
            elif state.get("enabled") is not True or not opted_in:
                reason = "disabled"
        state = {**state, "enabled": reason == "success", "lease": None,
                 "checkpoint_index": checkpoint_index, "reason": reason}
    else:
        if complete:
            return denied("verification-required")
        if not active:
            return denied("goal-inactive")
        if state.get("lease"):
            return denied("lease-pending")
        if not opted_in:
            return denied("automation-disabled")
        if operation == "enable":
            if state.get("enabled") is True:
                return denied("already-enabled")
            if body.get("adapter") != CONTINUATION_ADAPTER:
                return denied("invalid-adapter", 400)
            steps, seconds = body.get("max_steps"), body.get("max_seconds")
            if type(steps) is not int or not 1 <= steps <= 20 or type(seconds) is not int or not 60 <= seconds <= 7200:
                return denied("invalid-limits", 400)
            state = {
                "enabled": True, "adapter": CONTINUATION_ADAPTER, "binding": dict(binding),
                "project": goal["project"], "agent": goal["agent"],
                "deadline": _now() + seconds, "remaining": steps,
                "sequence": state.get("sequence", 0), "lease": None,
                "checkpoint_index": checkpoint_index, "reason": "enabled",
            }
        else:
            if state.get("enabled") is not True:
                return denied("disabled")
            if state.get("remaining", 0) <= 0:
                return denied("step-limit")
            if _now() >= state.get("deadline", 0):
                return denied("deadline-expired")
            if checkpoint_index <= state.get("checkpoint_index", checkpoint_index):
                return denied("checkpoint-required")
            last_checkpoint = checkpoints[-1]
            if last_checkpoint.get("accepted") is not True or last_checkpoint.get("continuation_run") != binding["run_id"]:
                return denied("checkpoint-rejected")
            guard, policy = goal["guard"], goal["policy"]
            if (guard.get("no_progress", 0) >= policy["max_stagnant_checkpoints"] or
                guard.get("same_error_retries", 0) > policy["same_error_retry_limit"] or
                guard.get("replans", 0) > policy["max_replans"] or
                any(count >= 4 for count in guard.get("file_churn", {}).values())):
                return denied("guard-blocked")
            criterion = next((item for item in goal.get("criteria", [])
                              if item.get("required") and item.get("status") in {"UNKNOWN", "FAIL"}), None)
            if criterion is None or criterion.get("role") == "verifier":
                return denied("verification-required")
            role = criterion.get("role") or "implementer"
            if role not in CONTINUATION_ROLES or role not in goal.get("roster", []):
                return denied("unsafe-role")
            try:
                context = _context_state(goal, role, criterion["id"])
            except ValueError:
                return denied("unsafe-role")
            lease = {"ticket": f"ct-{uuid.uuid4().hex}", "role": role,
                     "criterion": criterion["id"], "claimed_at": _now()}
            state = {**state, "remaining": state["remaining"] - 1,
                     "sequence": state["sequence"] + 1, "lease": lease, "reason": "claimed"}
            goal["continuation"] = state
            return 200, {"ok": True, "continuation": {**state, **lease, "context": context}}
    goal["continuation"] = state
    return 200, {"ok": True, "continuation": state}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        print(f"goal-kernel {self.address_string()} {fmt % args}", flush=True)

    def _agent(self) -> str:
        return (self.headers.get("X-Agent") or "").strip()[:200]

    def _command(self, path: str, body: dict) -> tuple[dict | None, tuple[int, dict] | None]:
        key = self.headers.get("Idempotency-Key")
        revision = self.headers.get("X-Goal-Revision")
        if key is None and revision is None:
            return None, None
        principal = _chronology_principal(self.headers)
        if not principal or principal["project"] != CHRONOLOGY_PROJECT or principal["agent"] != self._agent():
            return None, (403, {"ok": False, "error": "scoped command credential required"})
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key or "") or not re.fullmatch(r"[0-9]{1,18}", revision or ""):
            return None, (400, {"ok": False, "error": "valid command key and revision required"})
        permission = "verify" if path.endswith("/verify") else "write"
        if principal.get(permission) is not True or (
            permission == "verify" and VERIFIER_TOKEN and self.headers.get("X-Verifier-Token") != VERIFIER_TOKEN
        ):
            return None, (403, {"ok": False, "error": "command permission required"})
        expected = int(revision)
        return {
            "principal": principal, "expected": expected,
            "scope": _canonical_digest([principal["project"], principal["agent"], path, key]),
            "request": _canonical_digest({"body": body, "revision": expected}),
        }, None

    def _create_goal(self, body: dict, action: str, command: dict | None) -> tuple[int, dict]:
        creator = self._agent()
        if command:
            principal = command["principal"]
            if body.get("project") != principal["project"] or body.get("agent") != principal["agent"]:
                return 403, {"ok": False, "error": "command scope mismatch"}
            for existing in _iter_goals():
                if result := _replay(existing, command):
                    if not _chronology_access(existing, principal):
                        return 404, {"ok": False, "error": "goal not found"}
                    return result
            if not CHRONOLOGY_WRITES:
                return 503, {"ok": False, "error": "revision writer unavailable"}
            if command["expected"] != 0:
                return 409, {"ok": False, "error": "new goal starts at revision 0"}
        if action == "created" and not str(body.get("goal") or "").strip():
            return 400, {"ok": False, "error": "goal required"}
        if action == "imported" and not isinstance(body.get("criteria"), list):
            return 400, {"ok": False, "error": "criteria[] required (goal.json v3)"}
        if constructor_error := _constructor_error(body):
            return 400, {"ok": False, "error": constructor_error}
        if isinstance(body.get("x_constructor"), dict) and not creator:
            return 401, {"ok": False, "error": "agent identity required for constructor v1 goal"}
        if tenant_error := _tenant_rejected(body):
            return 400, {"ok": False, "error": tenant_error}
        if action == "imported":
            goal = _import_v3(body, creator=creator)
        else:
            goal = _new_goal(body, creator=creator)
            if _is_vnext(goal):
                _complete_candidate(goal, "all required criteria PASS; candidate frozen — COMPLETED != VERIFIED")
        _save(goal, action=action, actor=creator, command=command, code=201)
        if command:
            return _replay(goal, command)
        return 201, {"ok": True, "goal": goal, "card": _card(goal)}

    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        if path == "/health":
            folder = DATA / "goals"
            goals = list(folder.glob("g-*.json")) if folder.is_dir() else []
            _send(
                self,
                200,
                {
                    "ok": True,
                    "service": "goal-kernel",
                    "compat": "hoh-goal",
                    "version": VERSION,
                    "goals": len(goals),
                    "allowed_capabilities": sorted(GLOBAL_CAPS) if GLOBAL_CAPS is not None else "*",
                    "verifier_token_required": bool(VERIFIER_TOKEN),
                    "completed_equals_verified": False,
                    "profiles": sorted(PROFILES),
                    "constructor_schema_versions": [1],
                    "compact_responses": True,
                    "automatic_checkpoints": "explicit-bound-only",
                    "tenancy": ["project", "agent", "order"],
                    "tenancy_rule": TENANCY_RULE,
                },
            )
            return
        if path == "/v1/goals":
            query = parse_qs(url.query)
            status_filter = (query.get("status") or [""])[0]
            project = (query.get("project") or [""])[0]
            agent = (query.get("agent") or [""])[0]
            if _scope_id(project) is None or _scope_id(agent) is None:
                _send(self, 400, {"ok": False, "error": "invalid project or agent id"})
                return
            _send(self, 200, {"ok": True, "goals": _list_goals(status_filter, project, agent)})
            return
        if path == "/v1/tenancy":
            _send(self, 200, {"ok": True, "tenancy": _tenancy_view()})
            return
        if path == "/v1/active":
            query = parse_qs(url.query)
            project = (query.get("project") or [""])[0]
            agent = (query.get("agent") or [""])[0]
            if _scope_id(project) is None or _scope_id(agent) is None:
                _send(self, 400, {"ok": False, "error": "invalid project or agent id"})
                return
            goal, ambiguous, ids = _active_goal(
                (query.get("chat_id") or [""])[0],
                (query.get("owner") or [""])[0],
                (query.get("run_id") or [""])[0],
                project,
                agent,
            )
            if ambiguous:
                _send(
                    self,
                    409,
                    {
                        "ok": False,
                        "active": False,
                        "line": "",
                        "ids": ids,
                        "tenancy": _tenancy_view(),
                        "error": "ambiguous binding; name one goal instead of guessing",
                    },
                )
                return
            if not goal:
                _send(self, 200, {"ok": True, "active": False, "line": "", "tenancy": _tenancy_view()})
                return
            _send(
                self,
                200,
                {
                    "ok": True,
                    "active": True,
                    "id": goal["id"],
                    "status": goal["status"],
                    "line": _card(goal),
                    "automation": goal.get("automation"),
                    "binding": goal.get("binding"),
                    "tenancy": _tenancy_view(goal),
                },
            )
            return
        routed = _route(path)
        if routed:
            goal_id, rest = routed
            goal = _load(goal_id) if _GOAL_ID.match(goal_id) else None
            if rest == ["revisions"]:
                principal = _chronology_principal(self.headers)
                if goal and _chronology_access(goal, principal):
                    code, response = _revision_page(goal, parse_qs(url.query, keep_blank_values=True))
                    _send(self, code, response)
                else:
                    _send(self, 404, {"ok": False, "error": "goal not found"})
                return
            if not goal:
                _send(self, 404, {"ok": False, "error": "goal not found"})
                return
            if not rest:
                _send(self, 200, {"ok": True, "goal": goal})
                return
            if rest == ["context"]:
                query = parse_qs(url.query, keep_blank_values=True)
                if set(query) - {"role", "criterion"}:
                    _send(self, 400, {"ok": False, "error": "unknown context query"})
                    return
                roles = query.get("role", [])
                criteria = query.get("criterion", [])
                if len(roles) != 1 or not _ITEM_ID.fullmatch(roles[0]):
                    _send(self, 400, {"ok": False, "error": "valid role is required"})
                    return
                if len(criteria) > 1 or (
                    criteria and not _CRITERION_ID.fullmatch(criteria[0])
                ):
                    _send(self, 400, {"ok": False, "error": "invalid criterion"})
                    return
                try:
                    state = _context_state(
                        goal, roles[0], criteria[0] if criteria else ""
                    )
                except ValueError as exc:
                    _send(self, 400, {"ok": False, "error": str(exc)})
                    return
                _send(self, 200, {"ok": True, "context_state": state})
                return
            if rest == ["card"]:
                _send(self, 200, {"ok": True, "line": _card(goal), "status": goal["status"]})
                return
        _send(self, 404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            body = _json_body(self)
        except BodyTooLarge as exc:
            _send(self, 413, {"ok": False, "error": str(exc)})
            return
        except (ValueError, UnicodeError):
            _send(self, 400, {"ok": False, "error": "invalid json"})
            return
        command, error = self._command(path, body)
        if error:
            _send(self, *error)
            return
        if path in {"/v1/goals", "/v1/goals/import"}:
            with _lock:
                response = self._create_goal(body, "created" if path == "/v1/goals" else "imported", command)
            _send(self, *response)
            return
        routed = _route(path)
        if not routed or not _GOAL_ID.match(routed[0]):
            _send(self, 404, {"ok": False, "error": "not found"})
            return
        goal_id, rest = routed
        action = rest[0] if rest else ""
        if rest == ["continuation"] and not (CONTINUATION_ENABLED and CHRONOLOGY_WRITES):
            _send(self, 404, {"ok": False, "error": "not found"})
            return
        if rest == ["continuation"] and command is not None:
            # A runnable ticket is never returned through the command-receipt path.
            _send(self, 400, {"ok": False, "reason": "command-not-supported"})
            return
        with _lock:
            goal = _load(goal_id)
            if not goal:
                _send(self, 404, {"ok": False, "error": "goal not found"})
                return
            if rest in (["revisions", "ack"], ["revisions", "archive"]):
                principal = _chronology_principal(self.headers)
                if not _chronology_access(goal, principal) or principal.get("export") is not True:
                    _send(self, 404, {"ok": False, "error": "goal not found"})
                    return
                _send(self, *_journal_maintenance(goal, rest[1], body))
                return
            if command:
                principal = command["principal"]
                if not _chronology_access(goal, principal) or (
                    action != "verify" and goal["agent"] != principal["agent"]
                ):
                    _send(self, 404, {"ok": False, "error": "goal not found"})
                    return
                if replay := _replay(goal, command):
                    _send(self, *replay)
                    return
                if not CHRONOLOGY_WRITES:
                    _send(self, 503, {"ok": False, "error": "revision writer unavailable"})
                    return
                journal = goal.get("_chronology")
                if journal and journal.get("digest") != _domain_digest(goal):
                    _send(self, 409, {"ok": False, "error": "revision coverage gap"})
                    return
                if command["expected"] != (journal or {}).get("revision", 0):
                    _send(self, 409, {"ok": False, "error": "revision conflict"})
                    return
                if action == "claim" and (
                    body.get("project", goal["project"]) != goal["project"]
                    or body.get("agent", goal["agent"]) != goal["agent"]
                ):
                    _send(self, 403, {"ok": False, "error": "command scope mismatch"})
                    return
            if rest == ["continuation"]:
                operation = body.get("operation")
                if not _continuation_identity(goal, self.headers, self._agent(), adapter_only=operation in ("claim", "finish")):
                    _send(self, 403, {"ok": False, "reason": "caller-forbidden", "continuation": None})
                    return
                code, payload = _continuation(goal, body)
                if code < 400:
                    _save(goal, action=f"continuation-{operation}", actor=self._agent())
                _send(self, code, payload)
                return
            if _is_vnext(goal) and goal["status"] == "VERIFIED":
                _send(
                    self,
                    409,
                    {
                        "ok": False,
                        "error": "goal is VERIFIED; verification result is immutable",
                        "stop": "GOAL_INACTIVE",
                        "code": 42,
                        "goal": goal,
                    },
                )
                return
            if goal["status"] in TERMINAL and action not in {"handoff"}:
                _send(self, 409, {"ok": False, "error": f"goal is {goal['status']}", "goal": goal})
                return
            if _is_vnext(goal) and (
                (goal["status"] == "HANDOFF" and action != "stop")
                or (
                    goal["status"] == "COMPLETED"
                    and action not in {"verify", "handoff", "stop"}
                )
            ):
                _send(
                    self,
                    409,
                    {
                        "ok": False,
                        "error": f"goal is {goal['status']}; no further work is allowed",
                        "stop": "GOAL_INACTIVE",
                        "code": 42,
                        "goal": goal,
                    },
                )
                return
            if goal["status"] == "PAUSED" and action not in PAUSED_ACTIONS:
                _send(
                    self,
                    409,
                    {
                        "ok": False,
                        "error": "goal is PAUSED; replan, handoff or stop before more work",
                        "stop": "GOAL_PAUSED",
                        "code": 42,
                        "goal": goal,
                    },
                )
                return
            code, payload = self._act(goal, action, rest[1:], body)
            should_save = "skipped" not in payload and (
                code < 400
                or (code == 409 and action in {"checkpoint", "error", "replan"})
            )
            if should_save:
                reason = body.get("note") or body.get("reason") or payload.get("stop") or ""
                _save(goal, action=action, actor=self._agent(), reason=str(reason),
                      command=command, code=code, outcome=payload)
                if command:
                    code, payload = _replay(goal, command)
        _send(self, code, payload)

    def _act(self, goal: dict, action: str, args: list[str], body: dict) -> tuple[int, dict]:
        agent = self._agent()
        if _is_vnext(goal) and action in {
            "increment",
            "evidence",
            "criteria",
            "checkpoint",
            "error",
            "clear-error",
            "replan",
            "verify",
            "fail",
            "stop",
            "handoff",
            "claim",
        } and not agent:
            return 401, {"ok": False, "error": "agent identity required for constructor v1 goal"}
        if action == "increment":
            step = str(body.get("step") or "").strip()
            if not step:
                return 400, {"ok": False, "error": "step required"}
            capability = str(body.get("capability") or "").strip()
            if _is_vnext(goal) and not capability:
                return 400, {"ok": False, "error": "capability required for constructor v1 goal"}
            allowed, allow_list = _cap_allowed(goal, capability)
            if not allowed:
                return 403, {"ok": False, "error": "capability not in allowlist; agent messages cannot widen it", "allowed": allow_list}
            inline_evidence = str(body.get("evidence") or "").strip()
            if _is_vnext(goal) and inline_evidence:
                return 400, {
                    "ok": False,
                    "error": "PROPOSED increment cannot carry evidence; use /evidence after execution",
                }
            increment = {
                "id": f"i-{uuid.uuid4().hex[:8]}",
                "step": step,
                "capability": capability,
                "criterion": str(body.get("criterion") or ""),
                "contract": body.get("contract") or {},
                "agent": agent,
                "evidence": "" if _is_vnext(goal) else inline_evidence,
                "status": "PROPOSED",
                "at": _now(),
            }
            goal["increments"].append(increment)
            goal["status"] = "IN_PROGRESS"
            return 200, {"ok": True, "goal": goal, "increment": increment}
        if action == "evidence":
            inc_id = str(body.get("increment_id") or "")
            evidence = str(body.get("evidence") or "").strip()
            if not evidence:
                return 400, {"ok": False, "error": "evidence required"}
            if _is_vnext(goal) and not inc_id:
                return 400, {
                    "ok": False,
                    "error": "increment_id required for constructor v1 goal",
                }
            found = None
            for item in goal["increments"]:
                if item["id"] == inc_id or not inc_id:
                    changed = item.get("evidence") != evidence or item.get("status") != "EXECUTED"
                    item["evidence"] = evidence
                    item["status"] = "EXECUTED"
                    if _is_vnext(goal) and changed:
                        evidence_actors = [
                            actor
                            for actor in item.get("evidence_actors", [])
                            if isinstance(actor, str) and actor.strip()
                        ]
                        if agent and agent not in evidence_actors:
                            evidence_actors.append(agent)
                        item["evidence_actors"] = evidence_actors
                        item["evidence_by"] = agent
                    found = item
                    if inc_id:
                        break
            if not found:
                return 404, {"ok": False, "error": "increment not found"}
            goal["status"] = "IN_PROGRESS"
            return 200, {"ok": True, "goal": goal, "increment": found}
        if action == "criteria":
            if not args:
                if _is_vnext(goal):
                    return 409, {
                        "ok": False,
                        "error": "acceptance criteria are immutable for constructor v1 goal",
                    }
                goal["criteria"].extend(_norm_criteria(body.get("criteria")))
                return 200, {"ok": True, "goal": goal}
            cid = args[0]
            crit = next((c for c in goal["criteria"] if c["id"] == cid), None)
            if not crit:
                return 404, {"ok": False, "error": "criterion not found"}
            status = str(body.get("status") or crit["status"]).upper()
            if status not in CRIT_STATUS:
                return 400, {"ok": False, "error": f"status must be one of {sorted(CRIT_STATUS)}"}
            raw_evidence = body.get("evidence", [])
            if (
                not isinstance(raw_evidence, list)
                or len(raw_evidence) > 64
                or any(
                    not isinstance(item, str)
                    or not item.strip()
                    or len(item) > 2000
                    for item in raw_evidence
                )
            ):
                return 400, {
                    "ok": False,
                    "error": "evidence must be a list of up to 64 non-empty strings",
                }
            evidence = [item.strip() for item in raw_evidence]
            if status == "PASS" and not (evidence or crit["evidence"]):
                return 400, {"ok": False, "error": "PASS without evidence is not allowed"}
            previous_status = crit["status"]
            previous_evidence = set(crit["evidence"])
            crit["status"] = status
            crit["evidence"] = sorted(set(crit["evidence"]) | set(evidence))
            changed = status != previous_status or set(crit["evidence"]) != previous_evidence
            if _is_vnext(goal):
                evidence_actors = [
                    actor
                    for actor in crit.get("evidence_actors", [])
                    if isinstance(actor, str) and actor.strip()
                ]
                if changed and agent and agent not in evidence_actors:
                    evidence_actors.append(agent)
                if evidence_actors:
                    crit["evidence_actors"] = evidence_actors
                if changed and agent and not crit.get("set_by"):
                    crit["set_by"] = agent
            else:
                crit["set_by"] = agent
            if _is_vnext(goal) and _required_criteria_complete(goal):
                _complete_candidate(
                    goal,
                    "all required criteria PASS; candidate frozen — COMPLETED != VERIFIED",
                )
            else:
                goal["status"] = "IN_PROGRESS" if goal["status"] == "PLANNED" else goal["status"]
            return 200, {"ok": True, "goal": goal, "criterion": crit}
        if action == "checkpoint":
            automatic_flag = {
                "tg-codex": "telegram_checkpoint",
                "tg-cursor": "telegram_checkpoint",
                "tg-opencode": "telegram_checkpoint",
                "cursor-hook": "cursor_stop_checkpoint",
            }.get(agent)
            supplied_run = (self.headers.get("X-Goal-Run") or "").strip()
            if automatic_flag:
                automation = goal.get("automation") or {}
                if automation.get(automatic_flag) is not True:
                    return 200, {
                        "ok": True,
                        "skipped": "automatic checkpoint disabled",
                        "card": _card(goal),
                    }
                expected_run = str((goal.get("binding") or {}).get("run_id") or "")
                if not expected_run or supplied_run != expected_run:
                    return 403, {
                        "ok": False,
                        "error": "automatic checkpoint run binding mismatch",
                    }
            if _is_vnext(goal):
                for field, max_chars in (
                    ("functional_evidence", 2000),
                    ("changed_files", 1000),
                ):
                    if field not in body:
                        continue
                    values = body[field]
                    if (
                        not isinstance(values, list)
                        or len(values) > 64
                        or any(
                            not isinstance(value, str)
                            or not value.strip()
                            or len(value) > max_chars
                            for value in values
                        )
                    ):
                        return 400, {
                            "ok": False,
                            "error": f"{field} must be a list of up to 64 non-empty strings",
                        }
            cp, stop, code = _checkpoint(goal, body)
            if CONTINUATION_ENABLED and _continuation_identity(goal, self.headers, agent, adapter_only=True):
                cp["accepted"] = stop is None
                cp["continuation_run"] = supplied_run
            if stop and _is_vnext(goal):
                goal["status"] = "PAUSED"
                goal["notes"].append(f"{stop} → PAUSED; replan, handoff or stop required")
            payload = {"ok": stop is None, "checkpoint": cp, "stop": stop, "code": code, "card": _card(goal)}
            return (409 if stop else 200), payload
        if action == "error":
            signature = str(body.get("signature") or "").strip()
            if not signature:
                return 400, {"ok": False, "error": "signature required"}
            guard = goal.setdefault("guard", _guard_base(goal))
            sig = _sig(signature)
            if guard.get("last_error") == sig:
                guard["same_error_retries"] = int(guard.get("same_error_retries", 0)) + 1
            else:
                guard["last_error"] = sig
                guard["same_error_retries"] = 1
                guard["last_error_replan"] = int(guard.get("replans", 0))
            limit = goal["policy"]["same_error_retry_limit"]
            if guard["same_error_retries"] > limit:
                if _is_vnext(goal):
                    goal["status"] = "PAUSED"
                return 409, {"ok": False, "stop": "SAME_ERROR_RETRY_LIMIT", "code": 45, "retries": guard["same_error_retries"]}
            return 200, {"ok": True, "retries": guard["same_error_retries"], "limit": limit, "signature": sig}
        if action == "clear-error":
            guard = goal.setdefault("guard", _guard_base(goal))
            if _is_vnext(goal):
                if not guard.get("last_error"):
                    return 409, {"ok": False, "error": "no active error to clear"}
                error_replan = guard.get("last_error_replan")
                error_replan = int(error_replan) if isinstance(error_replan, int) else 0
                if int(guard.get("replans", 0)) <= error_replan:
                    return 409, {
                        "ok": False,
                        "error": "replan with a new hypothesis before clearing the error",
                    }
            guard["last_error"] = None
            guard["last_error_replan"] = int(guard.get("replans", 0))
            guard["same_error_retries"] = 0
            return 200, {"ok": True}
        if action == "replan":
            reason = str(body.get("reason") or "").strip()
            if _is_vnext(goal) and not reason:
                return 400, {"ok": False, "error": "reason required for constructor v1 replan"}
            guard = goal.setdefault("guard", _guard_base(goal))
            guard["replans"] = int(guard.get("replans", 0)) + 1
            guard["no_progress"] = 0
            if _is_vnext(goal):
                guard["file_churn"] = {}
            goal["notes"].append(f"replan #{guard['replans']}: {reason}".strip())
            if guard["replans"] > goal["policy"]["max_replans"]:
                goal["status"] = "STOPPED"
                return 409, {"ok": False, "stop": "REPLAN_LIMIT_EXCEEDED", "code": 44}
            if goal.get("status") == "PAUSED":
                goal["status"] = "IN_PROGRESS"
            return 200, {"ok": True, "replans": guard["replans"], "limit": goal["policy"]["max_replans"]}
        if action == "verify":
            if VERIFIER_TOKEN and self.headers.get("X-Verifier-Token", "") != VERIFIER_TOKEN:
                return 403, {"ok": False, "error": "verifier token required"}
            passed_value = body.get("passed")
            if _is_vnext(goal) and not isinstance(passed_value, bool):
                return 400, {"ok": False, "error": "passed must be boolean for constructor v1 goal"}
            evidence_actors = {
                item.get("agent") for item in goal["increments"] if item.get("agent")
            }
            if _is_vnext(goal):
                evidence_actors |= {
                    actor
                    for item in goal["increments"]
                    for actor in item.get("evidence_actors", [])
                    if isinstance(actor, str) and actor.strip()
                } | {
                    actor
                    for criterion in goal["criteria"]
                    for actor in criterion.get("evidence_actors", [])
                    if isinstance(actor, str) and actor.strip()
                } | {
                    criterion.get("set_by")
                    for criterion in goal["criteria"]
                    if criterion.get("set_by")
                }
                if goal.get("created_by"):
                    evidence_actors.add(goal["created_by"])
            if agent and agent in evidence_actors:
                return 403, {"ok": False, "error": "actor cannot verify its own implementation or evidence (COMPLETED != VERIFIED)"}
            passed = bool(passed_value)
            note = str(body.get("note") or "").strip()
            if passed:
                not_passed = [c["id"] for c in goal["criteria"] if c["required"] and c["status"] != "PASS"]
                if not_passed:
                    return 409, {"ok": False, "error": "required criteria not PASS", "not_passed": not_passed}
                missing_evidence = [
                    c["id"]
                    for c in goal["criteria"]
                    if c["required"] and not c.get("evidence")
                ]
                if missing_evidence:
                    return 409, {
                        "ok": False,
                        "error": "required criteria lack evidence",
                        "not_passed": missing_evidence,
                    }
                goal["completed"] = True
                goal["verified"] = True
                goal["verified_by"] = agent or "verifier"
                goal["status"] = "VERIFIED"
                goal["notes"].append(note or "independent verify passed")
            else:
                goal["completed"] = bool(body.get("completed"))
                goal["verified"] = False
                if goal["completed"]:
                    goal["status"] = "COMPLETED"
                    goal["notes"].append("COMPLETED != VERIFIED; verify failed")
                _apply_failure(goal, note or "verify failed")
            return 200, {"ok": True, "goal": goal, "card": _card(goal)}
        if action == "fail":
            _apply_failure(goal, str(body.get("reason") or "fail"))
            return 200, {"ok": True, "goal": goal, "card": _card(goal)}
        if action == "stop":
            goal["status"] = "STOPPED"
            goal["notes"].append(str(body.get("reason") or "operator/agent stop"))
            return 200, {"ok": True, "goal": goal}
        if action == "handoff":
            goal["status"] = "HANDOFF"
            goal["handoff"] = {"to": str(body.get("to") or "operator"), "reason": str(body.get("reason") or ""), "from": agent, "at": _now()}
            return 200, {"ok": True, "goal": goal}
        if action == "claim":
            wanted = _scope_id(body.get("agent")) or _scope_id(agent)
            if not wanted:
                return 400, {"ok": False, "error": "agent required"}
            project = _scope_id(body.get("project"))
            order = _order_value(body.get("order")) if "order" in body else 0
            if project is None or order is None:
                return 400, {"ok": False, "error": "invalid project or order"}
            current = str(goal.get("agent") or "")
            if current and current != wanted and body.get("take") is not True:
                return 409, {
                    "ok": False,
                    "error": "goal is held by another agent",
                    "agent": current,
                }
            if project:
                goal["project"] = project
                goal.setdefault("binding", {})["project"] = project
            elif not str(goal.get("project") or ""):
                return 400, {"ok": False, "error": "project required"}
            if order:
                goal["order"] = order
            elif not goal.get("order"):
                goal["order"] = _next_order(str(goal["project"]))
            goal["agent"] = wanted
            goal.setdefault("notes", []).append(f"claimed by {wanted}")
            return 200, {
                "ok": True,
                "id": goal["id"],
                "project": goal["project"],
                "agent": goal["agent"],
                "order": goal["order"],
                "card": _card(goal),
            }
        return 404, {"ok": False, "error": "not found"}


class AuthenticatedHandler(Handler):
    """Single-project entrypoint. Even local HTTP callers must authenticate."""

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/health":
            _send(self, 200, {"ok": True, "service": "goal-kernel", "version": VERSION})
            return
        principal = _chronology_principal(self.headers)
        if not principal or principal["project"] != CHRONOLOGY_PROJECT:
            _send(self, 401, {"ok": False, "error": "project credential required"})
            return
        if path in {"/v1/goals", "/v1/active"}:
            if principal.get("project_read") is not True:
                _send(self, 403, {"ok": False, "error": "project_read required"})
                return
        elif (route := _route(path)) and _GOAL_ID.fullmatch(route[0]):
            goal = _load(route[0])
            if not goal or not _chronology_access(goal, principal):
                _send(self, 404, {"ok": False, "error": "goal not found"})
                return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        principal = _chronology_principal(self.headers)
        if not principal or principal["project"] != CHRONOLOGY_PROJECT:
            _send(self, 401, {"ok": False, "error": "project credential required"})
            return
        if principal["agent"] != self._agent():
            _send(self, 403, {"ok": False, "error": "actor mismatch"})
            return
        route = _route(path)
        if route and route[1] in (["revisions", "ack"], ["revisions", "archive"]):
            if principal.get("export") is not True:
                _send(self, 403, {"ok": False, "error": "export required"})
                return
        elif route and route[1] == ["continuation"]:
            goal = _load(route[0]) if _GOAL_ID.fullmatch(route[0]) else None
            if (not goal or not _chronology_access(goal, principal)
                    or goal["agent"] != principal["agent"] or principal.get("write") is not True):
                _send(self, 403, {"ok": False, "error": "writer required"})
                return
        elif self.headers.get("Idempotency-Key") is None or self.headers.get("X-Goal-Revision") is None:
            _send(self, 400, {"ok": False, "error": "command key and revision required"})
            return
        super().do_POST()


def main() -> None:
    if not _scope_id(CHRONOLOGY_PROJECT) or not CHRONOLOGY_AUTH_FILE or not Path(CHRONOLOGY_AUTH_FILE).is_file():
        raise SystemExit("Set HOH_CHRONOLOGY_PROJECT and HOH_CHRONOLOGY_AUTH_FILE")
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(DATA, 0o700)
    goals_dir = DATA / "goals"
    goals_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(goals_dir, 0o700)
    binding = DATA / "project"
    if not binding.exists():
        with binding.open("x", encoding="utf-8") as file:
            file.write(CHRONOLOGY_PROJECT)
    if binding.read_text(encoding="utf-8") != CHRONOLOGY_PROJECT:
        raise SystemExit("Use a separate data directory for each project")
    for goal_path in goals_dir.glob("g-*.json"):
        if goal_path.is_symlink() or json.loads(goal_path.read_text(encoding="utf-8")).get("project") != CHRONOLOGY_PROJECT:
            raise SystemExit("Goal outside project scope")
        if goal_path.is_file() and not goal_path.is_symlink():
            os.chmod(goal_path, 0o600)
    server = ThreadingHTTPServer((HOST, PORT), AuthenticatedHandler)
    print(f"goal-kernel {VERSION} http {HOST}:{PORT} data={DATA}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
