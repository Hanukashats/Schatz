#!/usr/bin/env python3
"""Deterministic, stdlib-only compiler for auto-goal manifest v1.

The compiler performs no network calls and never starts work. It emits an ordinary
GOAL v3 document plus optional namespaced constructor provenance.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any


SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = SKILL_ROOT / "references" / "catalog.v1.json"
MAX_INPUT_BYTES = 64 * 1024
AUTONOMY_LEVEL = {f"A{level}": level for level in range(5)}
CRITERION_ID = re.compile(r"^[A-Z][A-Z0-9_-]{0,31}$")
ITEM_ID = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

MANIFEST_FIELDS = {
    "manifest_version",
    "goal",
    "preset",
    "autonomy_class",
    "criteria",
    "modules",
    "roles",
    "instructions",
    "approvals",
    "owner",
    "chat_id",
    "binding",
    "automation",
    "context",
    "policy",
}
CRITERION_FIELDS = {"id", "description", "required", "role"}
INSTRUCTION_FIELDS = {"id", "kind", "text", "roles", "modules"}
BINDING_FIELDS = {"chat_id", "project", "run_id"}
AUTOMATION_FIELDS = {"cursor_stop_checkpoint", "telegram_checkpoint"}
CONTEXT_FIELDS = {"max_bytes"}
POLICY_FIELDS = {
    "max_stagnant_checkpoints",
    "same_error_retry_limit",
    "max_replans",
    "identical_failure_stop",
}
ROLE_FIELDS = {"description"}
MODULE_FIELDS = {
    "category",
    "locked",
    "instruction",
    "roles",
    "capabilities",
    "min_autonomy",
    "requires",
    "conflicts",
    "approval",
}
PRESET_FIELDS = {"description", "profile", "modules", "roles"}


class ManifestError(ValueError):
    """A user-correctable catalog or manifest validation error."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _digest(value: Any) -> str:
    return f"sha256:{hashlib.sha256(_canonical(value)).hexdigest()}"


def _expect_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{label} must be an object")
    return value


def _unknown_fields(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ManifestError(f"{label} has unknown field(s): {', '.join(unknown)}")


def _id_list(value: Any, label: str, *, limit: int = 32) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise ManifestError(f"{label} must be a list with at most {limit} entries")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not ITEM_ID.fullmatch(item):
            raise ManifestError(f"{label} contains an invalid id: {item!r}")
        if item not in result:
            result.append(item)
    return result


def _read_json(path: Path) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ManifestError(f"cannot read {path}: {exc}") from exc
    if size > MAX_INPUT_BYTES:
        raise ManifestError(f"{path} exceeds {MAX_INPUT_BYTES} bytes")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestError(f"invalid JSON in {path}: {exc}") from exc
    return _expect_object(data, str(path))


def load_catalog(path: Path = DEFAULT_CATALOG) -> dict[str, Any]:
    catalog = _read_json(Path(path))
    expected = {"catalog_version", "locked_modules", "roles", "modules", "presets"}
    _unknown_fields(catalog, expected, "catalog")
    if catalog.get("catalog_version") != 1:
        raise ManifestError("catalog_version must be 1")
    roles = _expect_object(catalog.get("roles"), "catalog.roles")
    modules = _expect_object(catalog.get("modules"), "catalog.modules")
    presets = _expect_object(catalog.get("presets"), "catalog.presets")
    locked = _id_list(catalog.get("locked_modules"), "catalog.locked_modules")
    for role_id, role in roles.items():
        if not ITEM_ID.fullmatch(role_id) or not isinstance(role, dict):
            raise ManifestError(f"invalid catalog role: {role_id!r}")
        _unknown_fields(role, ROLE_FIELDS, f"catalog role {role_id}")
        if not isinstance(role.get("description"), str) or not role["description"].strip():
            raise ManifestError(f"catalog role {role_id} needs description")
    for module_id, module in modules.items():
        if not ITEM_ID.fullmatch(module_id) or not isinstance(module, dict):
            raise ManifestError(f"invalid catalog module: {module_id!r}")
        _unknown_fields(module, MODULE_FIELDS, f"catalog module {module_id}")
        if not isinstance(module.get("category"), str) or not module["category"].strip():
            raise ManifestError(f"catalog module {module_id} needs category")
        if "locked" in module and not isinstance(module["locked"], bool):
            raise ManifestError(f"catalog module {module_id}.locked must be boolean")
        if not isinstance(module.get("instruction"), str) or not module["instruction"].strip():
            raise ManifestError(f"catalog module {module_id} needs instruction")
        module_roles = _id_list(module.get("roles", []), f"catalog module {module_id}.roles")
        _id_list(module.get("capabilities", []), f"catalog module {module_id}.capabilities")
        module_requires = _id_list(module.get("requires", []), f"catalog module {module_id}.requires")
        module_conflicts = _id_list(module.get("conflicts", []), f"catalog module {module_id}.conflicts")
        for role_id in module_roles:
            if role_id not in roles:
                raise ManifestError(f"catalog module {module_id} has unknown role {role_id}")
        for required in module_requires:
            if required not in modules:
                raise ManifestError(f"catalog module {module_id} requires unknown module {required}")
        for conflict in module_conflicts:
            if conflict not in modules:
                raise ManifestError(f"catalog module {module_id} conflicts with unknown module {conflict}")
        autonomy = module.get("min_autonomy", "A0")
        if not isinstance(autonomy, str) or autonomy not in AUTONOMY_LEVEL:
            raise ManifestError(f"catalog module {module_id} has invalid min_autonomy")
        approval = module.get("approval")
        if approval is not None and (not isinstance(approval, str) or not ITEM_ID.fullmatch(approval)):
            raise ManifestError(f"catalog module {module_id} has invalid approval")
    if not set(locked) <= set(modules):
        raise ManifestError("catalog.locked_modules contains an unknown module")
    for module_id in locked:
        if not modules[module_id].get("locked"):
            raise ManifestError(f"locked catalog module {module_id} is not marked locked")
    for preset_id, preset in presets.items():
        if not ITEM_ID.fullmatch(preset_id) or not isinstance(preset, dict):
            raise ManifestError(f"invalid catalog preset: {preset_id!r}")
        _unknown_fields(preset, PRESET_FIELDS, f"catalog preset {preset_id}")
        if preset.get("profile") not in {"general", "dev-devops"}:
            raise ManifestError(f"catalog preset {preset_id} has invalid profile")
        preset_modules = _id_list(preset.get("modules", []), f"catalog preset {preset_id}.modules")
        preset_roles = _id_list(preset.get("roles", []), f"catalog preset {preset_id}.roles")
        for module_id in preset_modules:
            if module_id not in modules:
                raise ManifestError(f"preset {preset_id} has unknown module {module_id}")
        for role_id in preset_roles:
            if role_id not in roles:
                raise ManifestError(f"preset {preset_id} has unknown role {role_id}")
    return catalog


def _validate_criteria(raw: Any, roles: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
        raise ManifestError("criteria must contain 2 to 8 entries")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw, 1):
        criterion = _expect_object(item, f"criteria[{index}]")
        _unknown_fields(criterion, CRITERION_FIELDS, f"criteria[{index}]")
        criterion_id = criterion.get("id")
        if not isinstance(criterion_id, str):
            raise ManifestError(f"criteria[{index}].id must be a string")
        if not CRITERION_ID.fullmatch(criterion_id):
            raise ManifestError(f"criteria[{index}].id is invalid")
        if criterion_id in seen:
            raise ManifestError(f"duplicate criterion id: {criterion_id}")
        seen.add(criterion_id)
        if not isinstance(criterion.get("description"), str):
            raise ManifestError(f"criterion {criterion_id} description must be a string")
        description = criterion["description"].strip()
        if not 5 <= len(description) <= 500:
            raise ManifestError(f"criterion {criterion_id} description must be 5 to 500 characters")
        required = criterion.get("required", True)
        if not isinstance(required, bool):
            raise ManifestError(f"criterion {criterion_id}.required must be boolean")
        role_value = criterion.get("role", "")
        if not isinstance(role_value, str):
            raise ManifestError(f"criterion {criterion_id}.role must be a string")
        role = role_value
        if role and role not in roles:
            raise ManifestError(f"criterion {criterion_id} has unknown role {role}")
        result.append(
            {
                "id": criterion_id,
                "required": required,
                "description": description,
                "status": "UNKNOWN",
                "evidence": [],
                "role": role,
            }
        )
    if not any(item["required"] for item in result):
        raise ManifestError("at least one criterion must be required")
    return result


def _validate_instructions(
    raw: Any,
    selected_roles: set[str],
    selected_modules: set[str],
) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise ManifestError("instructions must be a list with at most 20 entries")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    total_chars = 0
    for index, item in enumerate(raw, 1):
        instruction = _expect_object(item, f"instructions[{index}]")
        _unknown_fields(instruction, INSTRUCTION_FIELDS, f"instructions[{index}]")
        instruction_id = instruction.get("id")
        if not isinstance(instruction_id, str):
            raise ManifestError(f"instructions[{index}].id must be a string")
        if not ITEM_ID.fullmatch(instruction_id):
            raise ManifestError(f"instructions[{index}].id is invalid")
        if instruction_id in seen:
            raise ManifestError(f"duplicate instruction id: {instruction_id}")
        seen.add(instruction_id)
        kind = instruction.get("kind")
        if not isinstance(kind, str):
            raise ManifestError(f"instruction {instruction_id}.kind must be a string")
        if kind not in {"constraint", "preference", "context"}:
            raise ManifestError(f"instruction {instruction_id} has invalid kind")
        if not isinstance(instruction.get("text"), str):
            raise ManifestError(f"instruction {instruction_id}.text must be a string")
        text = instruction["text"].strip()
        if not 1 <= len(text) <= 1000:
            raise ManifestError(f"instruction {instruction_id} text must be 1 to 1000 characters")
        total_chars += len(text)
        roles = _id_list(instruction.get("roles", []), f"instruction {instruction_id}.roles")
        modules = _id_list(instruction.get("modules", []), f"instruction {instruction_id}.modules")
        unknown_roles = sorted(set(roles) - selected_roles)
        unknown_modules = sorted(set(modules) - selected_modules)
        if unknown_roles:
            raise ManifestError(f"instruction {instruction_id} scopes unknown/unselected role {unknown_roles[0]}")
        if unknown_modules:
            raise ManifestError(f"instruction {instruction_id} scopes unknown/unselected module {unknown_modules[0]}")
        result.append(
            {
                "id": instruction_id,
                "kind": kind,
                "text": text,
                "roles": roles,
                "modules": modules,
            }
        )
    if total_chars > 6000:
        raise ManifestError("custom instruction text exceeds 6000 characters")
    return result


def compile_manifest(
    manifest: dict[str, Any], catalog: dict[str, Any] | None = None
) -> dict[str, Any]:
    catalog = catalog or load_catalog()
    manifest = _expect_object(manifest, "manifest")
    _unknown_fields(manifest, MANIFEST_FIELDS, "manifest")
    if manifest.get("manifest_version") != 1:
        raise ManifestError("manifest_version must be 1")

    if not isinstance(manifest.get("goal"), str):
        raise ManifestError("goal must be a string")
    goal_text = manifest["goal"].strip()
    if not 5 <= len(goal_text) <= 500:
        raise ManifestError("goal must be 5 to 500 characters")
    if not isinstance(manifest.get("preset"), str):
        raise ManifestError("preset must be a string")
    preset_id = manifest["preset"]
    presets = catalog["presets"]
    if preset_id not in presets:
        raise ManifestError(f"unknown preset: {preset_id or '<empty>'}")
    preset = presets[preset_id]
    if not isinstance(manifest.get("autonomy_class"), str):
        raise ManifestError("autonomy_class must be a string")
    autonomy = manifest["autonomy_class"].upper()
    if autonomy not in AUTONOMY_LEVEL:
        raise ManifestError("autonomy_class must be A0, A1, A2, A3 or A4")

    modules_catalog = catalog["modules"]
    requested_modules = (
        _id_list(manifest["modules"], "modules")
        if "modules" in manifest
        else list(preset.get("modules") or [])
    )
    for module_id in requested_modules:
        if module_id not in modules_catalog:
            raise ManifestError(f"unknown module: {module_id}")
        if modules_catalog[module_id].get("locked"):
            raise ManifestError(f"locked module {module_id} is implicit and must not be selected")
    selected_modules = list(catalog["locked_modules"]) + requested_modules
    selected_set = set(selected_modules)
    approvals = set(_id_list(manifest.get("approvals", []), "approvals"))
    required_approvals: set[str] = set()
    for module_id in selected_modules:
        module = modules_catalog[module_id]
        for required in module.get("requires") or []:
            if required not in selected_set:
                raise ManifestError(f"module {module_id} requires module {required}")
        for conflict in module.get("conflicts") or []:
            if conflict in selected_set:
                raise ManifestError(f"module {module_id} conflicts with module {conflict}")
        minimum = module.get("min_autonomy", "A0")
        if AUTONOMY_LEVEL[autonomy] < AUTONOMY_LEVEL[minimum]:
            raise ManifestError(f"module {module_id} requires {minimum} or higher")
        approval = module.get("approval")
        if approval:
            required_approvals.add(approval)
        if approval and approval not in approvals:
            raise ManifestError(f"module {module_id} requires explicit approval {approval}")
    unused_approvals = approvals - required_approvals
    if unused_approvals:
        raise ManifestError(f"unused approval without selected module: {sorted(unused_approvals)[0]}")

    roles_catalog = catalog["roles"]
    requested_roles = (
        _id_list(manifest["roles"], "roles")
        if "roles" in manifest
        else list(preset.get("roles") or [])
    )
    unknown_roles = sorted(set(requested_roles) - set(roles_catalog))
    if unknown_roles:
        raise ManifestError(f"unknown role: {unknown_roles[0]}")
    required_roles = {
        role
        for module_id in selected_modules
        for role in (modules_catalog[module_id].get("roles") or [])
    }
    required_roles.update({"planner", "recon", "verifier"})
    effective_role_set = set(requested_roles) | required_roles
    selected_roles = [role for role in roles_catalog if role in effective_role_set]

    criteria = _validate_criteria(manifest.get("criteria"), roles_catalog)
    criterion_roles = {criterion["role"] for criterion in criteria if criterion["role"]}
    missing_criterion_roles = criterion_roles - set(selected_roles)
    if missing_criterion_roles:
        raise ManifestError(f"criterion uses unselected role: {sorted(missing_criterion_roles)[0]}")
    instructions = _validate_instructions(manifest.get("instructions"), set(selected_roles), selected_set)

    binding = dict(_expect_object(manifest.get("binding", {}), "binding"))
    _unknown_fields(binding, BINDING_FIELDS, "binding")
    for key, value in binding.items():
        if (
            not isinstance(value, str)
            or len(value.strip()) > 200
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ManifestError(f"binding.{key} must be a string up to 200 characters")
        binding[key] = value.strip()
        if key == "run_id" and binding[key] and not RUN_ID.fullmatch(binding[key]):
            raise ManifestError("binding.run_id has an invalid portable identifier")
    top_chat = manifest.get("chat_id", "")
    if not isinstance(top_chat, str) or any(
        ord(char) < 32 or ord(char) == 127 for char in top_chat
    ):
        raise ManifestError("chat_id must be a string without control characters")
    top_chat = top_chat.strip()
    if top_chat and binding.get("chat_id") and top_chat != binding["chat_id"]:
        raise ManifestError("chat_id conflicts with binding.chat_id")
    chat_id = top_chat or binding.get("chat_id", "")
    if len(chat_id) > 100:
        raise ManifestError("chat_id must be at most 100 characters")
    if chat_id:
        binding["chat_id"] = chat_id

    automation = dict(_expect_object(manifest.get("automation", {}), "automation"))
    _unknown_fields(automation, AUTOMATION_FIELDS, "automation")
    automation = {
        "cursor_stop_checkpoint": automation.get("cursor_stop_checkpoint", False),
        "telegram_checkpoint": automation.get("telegram_checkpoint", False),
    }
    if not all(isinstance(value, bool) for value in automation.values()):
        raise ManifestError("automation values must be boolean")
    if automation["telegram_checkpoint"] and not (chat_id and binding.get("run_id")):
        raise ManifestError("telegram_checkpoint requires binding.chat_id and binding.run_id")
    if automation["cursor_stop_checkpoint"] and not binding.get("run_id"):
        raise ManifestError("cursor_stop_checkpoint requires binding.run_id")

    context = dict(_expect_object(manifest.get("context", {}), "context"))
    _unknown_fields(context, CONTEXT_FIELDS, "context")
    max_bytes = context.get("max_bytes", 12000)
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 2048 <= max_bytes <= 24000:
        raise ManifestError("context.max_bytes must be an integer between 2048 and 24000")
    context = {"mode": "role-current-criterion", "max_bytes": max_bytes}

    policy = dict(_expect_object(manifest.get("policy", {}), "policy"))
    _unknown_fields(policy, POLICY_FIELDS, "policy")
    normalized_policy: dict[str, int] = {}
    for key, value in policy.items():
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 20:
            raise ManifestError(f"policy.{key} must be an integer between 1 and 20")
        normalized_policy[key] = value

    capabilities = sorted(
        {
            str(capability)
            for module_id in selected_modules
            for capability in (modules_catalog[module_id].get("capabilities") or [])
        }
    )
    if not capabilities:
        raise ManifestError("effective module selection must provide at least one capability")
    fragments = [
        {
            "id": module_id,
            "category": str(modules_catalog[module_id].get("category") or "other"),
            "instruction": str(modules_catalog[module_id]["instruction"]),
            "roles": list(modules_catalog[module_id].get("roles") or []),
            "capabilities": list(modules_catalog[module_id].get("capabilities") or []),
            "locked": bool(modules_catalog[module_id].get("locked")),
        }
        for module_id in selected_modules
    ]
    role_contracts = [
        {"id": role_id, "description": str(roles_catalog[role_id]["description"])}
        for role_id in selected_roles
    ]

    manifest_normalized = {
        "manifest_version": 1,
        "goal": goal_text,
        "preset": preset_id,
        "autonomy_class": autonomy,
        "criteria": [
            {key: value for key, value in criterion.items() if key in {"id", "description", "required", "role"} and value != ""}
            for criterion in criteria
        ],
        "modules": requested_modules,
        "roles": selected_roles,
        "instructions": instructions,
        "approvals": sorted(approvals),
        "owner": manifest.get("owner", ""),
        "chat_id": chat_id,
        "binding": binding,
        "automation": automation,
        "context": {"max_bytes": max_bytes},
        "policy": normalized_policy,
    }
    owner = manifest.get("owner", "")
    if not isinstance(owner, str) or len(owner.strip()) > 100:
        raise ManifestError("owner must be a string up to 100 characters")
    owner = owner.strip()
    manifest_normalized["owner"] = owner
    compiled = {
        "schema_version": 3,
        "goal": goal_text,
        "criteria": criteria,
        "profile": str(preset.get("profile") or "general"),
        "autonomy_class": autonomy,
        "roster": selected_roles,
        "capabilities": capabilities,
        "owner": owner,
        "chat_id": chat_id,
        "binding": binding,
        "automation": automation,
        "policy": normalized_policy,
        "source": "auto-goal constructor v1",
        "verification": {
            "identity_required": True,
            "separation": "declared-agent",
            "strong_identity_requires_verifier_token": True,
        },
        "x_constructor": {
            "schema_version": 1,
            "preset": preset_id,
            "modules": selected_modules,
            "roles": selected_roles,
            "capabilities": capabilities,
            "approvals": sorted(approvals),
            "instructions": instructions,
            "module_instructions": fragments,
            "role_contracts": role_contracts,
            "context": context,
            "catalog_digest": _digest(catalog),
            "manifest_digest": _digest(manifest_normalized),
            "precedence": ["host-policy", "locked-control", "module", "custom-constraint", "custom-preference", "custom-context"],
            "custom_can_expand_authority": False,
        },
    }
    return compiled


def estimate_tokens(text: str) -> int:
    """Conservative display estimate, not a billing measurement."""
    return math.ceil(len(text.encode("utf-8")) / 4)


def _context_sections(compiled: dict[str, Any], role: str, criterion_id: str) -> list[str]:
    constructor = compiled.get("x_constructor")
    if not isinstance(constructor, dict):
        return _legacy_context_sections(compiled, role, criterion_id)
    if constructor.get("schema_version") != 1:
        raise ManifestError("compiled goal is not constructor schema v1")
    selected_roles = constructor.get("roles") or []
    if role not in selected_roles:
        raise ManifestError(f"role is not selected: {role}")
    criteria = compiled.get("criteria") or []
    criterion = None
    if criterion_id:
        criterion = next((item for item in criteria if item.get("id") == criterion_id), None)
        if criterion is None:
            raise ManifestError(f"unknown criterion: {criterion_id}")
        assigned = criterion.get("role")
        if assigned and assigned != role and role not in {"reviewer", "verifier"}:
            raise ManifestError(f"criterion {criterion_id} is assigned to role {assigned}")
    else:
        criterion = next(
            (
                item
                for item in criteria
                if item.get("required") is not False
                and item.get("status") != "PASS"
                and (not item.get("role") or item.get("role") == role or role in {"reviewer", "verifier"})
            ),
            None,
        )

    role_contract = next(
        (item.get("description") for item in constructor.get("role_contracts") or [] if item.get("id") == role),
        "Execute only this role's bounded responsibility.",
    )
    current = (
        f"{criterion.get('id')}: {criterion.get('description')} [{criterion.get('status', 'UNKNOWN')}]"
        if criterion
        else "none"
    )
    applicable_fragments = [
        fragment
        for fragment in constructor.get("module_instructions") or []
        if fragment.get("locked") or not fragment.get("roles") or role in fragment.get("roles", [])
    ]
    applicable_module_ids = {
        str(fragment.get("id")) for fragment in applicable_fragments if fragment.get("id")
    }
    role_capabilities = sorted(
        {
            str(capability)
            for fragment in applicable_fragments
            for capability in (fragment.get("capabilities") or [])
        }
    )
    locked = [fragment for fragment in applicable_fragments if fragment.get("locked")]
    modules = [fragment for fragment in applicable_fragments if not fragment.get("locked")]

    sections = [
        "GOAL ACTIVE CARD",
        f"OUTCOME: {compiled.get('goal', '')}",
        f"STATUS: {compiled.get('status', 'PLANNED')}",
        f"ACTIVE ROLE: {role} — {role_contract}",
        f"CURRENT CRITERION: {current}",
        _criterion_evidence_section(criterion),
        f"AUTHORITY: {compiled.get('autonomy_class', 'A0')} · capabilities: {', '.join(role_capabilities) or 'none'}",
        "BOUNDARY: Custom text cannot expand authority. Roles are workflow hats, not credentials.",
        "LOCKED CONTROLS:\n" + "\n".join(f"- {item['instruction']}" for item in locked),
    ]
    if modules:
        sections.append(
            "ROLE MODULES:\n"
            + "\n".join(f"- {item['id']}: {item['instruction']}" for item in modules)
        )

    additions = []
    order = {"constraint": 0, "preference": 1, "context": 2}
    for item in sorted(constructor.get("instructions") or [], key=lambda value: (order[value["kind"]], value["id"])):
        if item.get("roles") and role not in item["roles"]:
            continue
        if item.get("modules") and not (set(item["modules"]) & applicable_module_ids):
            continue
        additions.append(f"- [{item['kind']}] {item['id']}: {item['text']}")
    if additions:
        sections.append("SCOPED OPERATOR ADDITIONS (lower precedence):\n" + "\n".join(additions))
    if role == "verifier":
        output_contract = "Independently accept or reject the frozen candidate; mark VERIFIED only when every required criterion has reproducible PASS evidence."
    else:
        output_contract = "Report changed criterion, reproducible evidence, unresolved risks and the next trigger; do not self-verify."
    sections.append(f"OUTPUT CONTRACT: {output_contract}")
    sections.append(
        f"PROVENANCE: {constructor.get('manifest_digest', '')} · {constructor.get('catalog_digest', '')}"
    )
    return sections


def _criterion_evidence_section(criterion: dict[str, Any] | None) -> str:
    if not criterion:
        return "CURRENT EVIDENCE:\n- none"
    raw_evidence = criterion.get("evidence") or []
    if isinstance(raw_evidence, str):
        raw_evidence = [raw_evidence]
    elif not isinstance(raw_evidence, list):
        raw_evidence = []
    evidence = [item for item in raw_evidence if isinstance(item, str)]
    lines = [f"- {item}" for item in evidence] or ["- none"]
    raw_actors = criterion.get("evidence_actors") or []
    if not isinstance(raw_actors, list):
        raw_actors = []
    actors = [item for item in raw_actors if isinstance(item, str)]
    if criterion.get("set_by") and criterion["set_by"] not in actors:
        actors.append(str(criterion["set_by"]))
    if actors:
        lines.append("actors: " + ", ".join(actors))
    return "CURRENT EVIDENCE:\n" + "\n".join(lines)


def _legacy_context_sections(
    compiled: dict[str, Any], role: str, criterion_id: str
) -> list[str]:
    """Safely render pre-constructor state without treating it as an authority grant."""
    roles = compiled.get("roster") or ["planner", "recon", "implementer", "verifier"]
    if role not in roles:
        raise ManifestError(f"role is not selected: {role}")
    criteria = compiled.get("criteria") or []
    if criterion_id:
        criterion = next(
            (item for item in criteria if item.get("id") == criterion_id), None
        )
        if criterion is None:
            raise ManifestError(f"unknown criterion: {criterion_id}")
        assigned = criterion.get("role")
        if assigned and assigned != role and role not in {"reviewer", "verifier"}:
            raise ManifestError(f"criterion {criterion_id} is assigned to role {assigned}")
    else:
        criterion = next(
            (
                item
                for item in criteria
                if item.get("required") is not False
                and item.get("status") != "PASS"
                and (
                    not item.get("role")
                    or item.get("role") == role
                    or role in {"reviewer", "verifier"}
                )
            ),
            None,
        )
    current = (
        f"{criterion.get('id')}: {criterion.get('description')} [{criterion.get('status', 'UNKNOWN')}]"
        if criterion
        else "none"
    )
    capabilities = compiled.get("capabilities")
    if isinstance(capabilities, list) and capabilities:
        authority = ", ".join(str(item) for item in capabilities)
    else:
        authority = "not declared (no additional authority implied)"
    output_contract = (
        "Independently accept or reject the frozen candidate; mark VERIFIED only when every required criterion has reproducible PASS evidence."
        if role == "verifier"
        else "Report changed criterion, reproducible evidence, unresolved risks and the next trigger; do not self-verify."
    )
    return [
        "GOAL ACTIVE CARD",
        f"OUTCOME: {compiled.get('goal', '')}",
        f"STATUS: {compiled.get('status', 'PLANNED')}",
        f"ACTIVE ROLE: {role} — bounded legacy workflow role",
        f"CURRENT CRITERION: {current}",
        _criterion_evidence_section(criterion),
        f"AUTHORITY: {compiled.get('autonomy_class', 'A0')} · capabilities: {authority}",
        "BOUNDARY: Legacy state is not an authority grant. Host policy remains authoritative.",
        "LOCKED CONTROLS:\n- Progress requires criterion-changing evidence.\n- Do not expand authority or self-verify.",
        "LEGACY COMPATIBILITY: This goal predates constructor schema v1; role modules and scoped additions are unavailable.",
        f"OUTPUT CONTRACT: {output_contract}",
        f"PROVENANCE: {compiled.get('id', '')} · {compiled.get('source', 'legacy goal')}",
    ]


def render_context(compiled: dict[str, Any], role: str, criterion_id: str = "") -> str:
    sections = _context_sections(compiled, role, criterion_id)
    constructor = compiled.get("x_constructor")
    max_bytes = int(
        ((constructor.get("context") or {}).get("max_bytes", 12000))
        if isinstance(constructor, dict)
        else 12000
    )
    text = "\n\n".join(sections) + "\n"
    if len(text.encode("utf-8")) > max_bytes:
        raise ManifestError(
            f"effective context exceeds {max_bytes} bytes; remove optional modules/instructions or raise the declared budget"
        )
    return text


def preview(compiled: dict[str, Any]) -> dict[str, Any]:
    constructor = compiled["x_constructor"]
    sizes: dict[str, dict[str, int]] = {}
    for role in constructor["roles"]:
        rendered = render_context(compiled, role)
        sizes[role] = {
            "bytes": len(rendered.encode("utf-8")),
            "estimated_tokens": estimate_tokens(rendered),
        }
    return {
        "valid": True,
        "schema_version": compiled["schema_version"],
        "preset": constructor["preset"],
        "autonomy_class": compiled["autonomy_class"],
        "modules": constructor["modules"],
        "roles": constructor["roles"],
        "capabilities": compiled["capabilities"],
        "automation": compiled["automation"],
        "context": sizes,
        "catalog_digest": constructor["catalog_digest"],
        "manifest_digest": constructor["manifest_digest"],
    }


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(body)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("catalog", help="print the machine-readable catalog")
    for command in ("validate", "preview"):
        child = subparsers.add_parser(command)
        child.add_argument("manifest", type=Path)
    compile_parser = subparsers.add_parser("compile")
    compile_parser.add_argument("manifest", type=Path)
    compile_parser.add_argument("output", nargs="?", type=Path)
    context_parser = subparsers.add_parser("context")
    context_parser.add_argument("compiled", type=Path)
    context_parser.add_argument("role")
    context_parser.add_argument("criterion", nargs="?", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "context":
            compiled = _read_json(args.compiled)
            # Kernel context responses carry a bounded state projection; retain support
            # for the old full-goal envelope for compiled files and older kernels.
            if compiled.get("ok") is True and isinstance(
                compiled.get("context_state"), dict
            ):
                compiled = compiled["context_state"]
            elif compiled.get("ok") is True and isinstance(compiled.get("goal"), dict):
                compiled = compiled["goal"]
            print(render_context(compiled, args.role, args.criterion), end="")
            return 0
        catalog = load_catalog(args.catalog)
        if args.command == "catalog":
            print(json.dumps(catalog, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        compiled = compile_manifest(_read_json(args.manifest), catalog)
        # Rendering every selected role is part of validity. Do this before
        # printing or writing compiled state so an unusable context budget can
        # never leave behind an importable artifact.
        effective_preview = preview(compiled)
        if args.command in {"validate", "preview"}:
            print(json.dumps(effective_preview, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        if args.output:
            _write_json(args.output, compiled)
            print(json.dumps({"ok": True, "output": str(args.output), **effective_preview}, ensure_ascii=False, sort_keys=True))
        else:
            print(json.dumps(compiled, ensure_ascii=False, sort_keys=True, indent=2))
        return 0
    except ManifestError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
