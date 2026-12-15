"""Bounded CSV ingestion with deterministic aliases and row diagnostics."""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dna.requirements.classifier import classify_requirement
from dna.requirements.models import Requirement, RequirementStatus

MAX_REQUIREMENTS_BYTES = 5_000_000
ALIASES = {
    "req_id": "requirement_id",
    "id": "requirement_id",
    "expected_output": "expected",
    "expected_behavior": "expected",
    "feature": "module",
    "test_phase": "phase",
    "requirement_group": "group",
    "steps": "instructions",
    "action_steps": "instructions",
    "assertions_json": "assertions",
    "tests": "test_cases",
}
CANONICAL = {
    "requirement_id",
    "description",
    "phase",
    "module",
    "priority",
    "preconditions",
    "state_policy",
    "dependencies",
    "expected",
    "action",
    "target",
    "property",
    "operator",
    "instructions",
    "assertions",
    "tolerance",
    "value",
    "parameters",
    "timeout_seconds",
    "group",
    "expected_type",
    "test_cases",
}


@dataclass(frozen=True)
class RequirementSet:
    source: Path | None
    fingerprint: str
    requirements: tuple[Requirement, ...]
    diagnostics: tuple[str, ...]
    column_mapping: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": str(self.source) if self.source else None,
            "fingerprint": self.fingerprint,
            "requirements": [item.model_dump(mode="json") for item in self.requirements],
            "diagnostics": list(self.diagnostics),
            "column_mapping": self.column_mapping,
        }


def load_requirements(
    path: Path,
    *,
    column_mapping: dict[str, str] | None = None,
    max_bytes: int = MAX_REQUIREMENTS_BYTES,
) -> RequirementSet:
    """Load CSV as UTF-8/BOM, preserving raw cell strings and source fingerprint."""
    source = path.resolve(strict=True)
    with source.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    return parse_rows(data, source, column_mapping=column_mapping, max_bytes=max_bytes)


def parse_rows(
    data: bytes,
    source: Path | None,
    *,
    column_mapping: dict[str, str] | None = None,
    max_bytes: int = MAX_REQUIREMENTS_BYTES,
    desktop: bool = False,
) -> RequirementSet:
    if len(data) > max_bytes:
        raise ValueError(f"Requirements CSV exceeds the {max_bytes} byte limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Requirements CSV must be UTF-8 encoded") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=desktop)
    if not reader.fieldnames:
        raise ValueError("Requirements CSV is empty or has no header")
    if desktop and (
        len(reader.fieldnames) > 40 or len(set(reader.fieldnames)) != len(reader.fieldnames)
    ):
        raise ValueError("Expected up to 40 distinct column names")
    mapping: dict[str, str] = {}
    diagnostics: list[str] = []
    for original in reader.fieldnames:
        key = (original or "").strip().lower()
        canonical = (column_mapping or {}).get(original, ALIASES.get(key, key))
        if canonical not in CANONICAL:
            continue
        if canonical in mapping:
            diagnostics.append(
                f"Conflicting columns map to {canonical}: {mapping[canonical]} and {original}"
            )
        else:
            mapping[canonical] = original
    if "requirement_id" not in mapping:
        raise ValueError("Requirements CSV requires a requirement_id column")
    items: list[Requirement] = []
    seen: set[str] = set()
    rows: list[tuple[int, dict[str, str]]] = []
    for row_num, raw_row in enumerate(reader, 2):
        if desktop and (row_num > 501 or None in raw_row or None in raw_row.values()):
            raise ValueError("Check column counts and the 500 requirement limit")
        raw = {str(key): (value or "") for key, value in raw_row.items() if key is not None}
        rows.append((row_num, raw))
    for row_num, raw in rows:

        def value(name: str, row: dict[str, str] = raw) -> str:
            column = mapping.get(name)
            return row.get(column, "").strip() if column else ""

        req_id = value("requirement_id")
        row_diags: list[str] = []
        if not req_id:
            req_id = f"row_{row_num}"
            row_diags.append("Missing requirement identifier")
        if req_id in seen:
            row_diags.append("Duplicate requirement identifier")
        seen.add(req_id)
        description = raw.get(mapping.get("description", ""), "")
        expected = value("expected") or None
        if desktop and "expected" in mapping:
            literal = raw.get(mapping["expected"], "")
            if literal != literal.strip():
                row_diags.append("Clarify leading or trailing whitespace in the expected value")
                expected = literal
        instructions: tuple[dict[str, Any], ...] = ()
        assertions: tuple[dict[str, Any], ...] = ()
        test_cases: tuple[dict[str, Any], ...] = ()
        try:
            if value("instructions"):
                parsed = json.loads(value("instructions"))
                if not isinstance(parsed, list) or not all(
                    isinstance(step, dict) for step in parsed
                ):
                    raise ValueError("instructions must be a JSON array of objects")
                instructions = tuple(parsed)
            elif value("action") or value("target"):
                step: dict[str, Any] = {"action": value("action"), "target": value("target")}
                if mapping.get("value"):
                    step["value"] = value("value")
                if value("parameters"):
                    step["parameters"] = json.loads(value("parameters"))
                if value("timeout_seconds"):
                    step["timeout_seconds"] = float(value("timeout_seconds"))
                instructions = (step,)
            if value("assertions"):
                parsed_assertions = json.loads(value("assertions"))
                if not isinstance(parsed_assertions, list) or not all(
                    isinstance(item, dict) for item in parsed_assertions
                ):
                    raise ValueError("assertions must be a JSON array of objects")
                assertions = tuple(parsed_assertions)
            elif value("property") or expected is not None:
                assertions = (
                    {
                        "target": value("target"),
                        "property": value("property") or "text",
                        "operator": value("operator") or "equals",
                        "expected": expected,
                        "expected_type": value("expected_type") or None,
                        "tolerance": value("tolerance") or None,
                    },
                )
            if value("test_cases"):
                if instructions or assertions:
                    raise ValueError(
                        "test_cases cannot be combined with row-level action/assertion fields"
                    )
                parsed_cases = json.loads(value("test_cases"))
                if not isinstance(parsed_cases, list) or not all(
                    isinstance(case, dict) for case in parsed_cases
                ):
                    raise ValueError("test_cases must be a JSON array of objects")
                test_cases = tuple(parsed_cases)
        except (json.JSONDecodeError, ValueError) as exc:
            row_diags.append(str(exc))
        state_policy = None
        if value("state_policy"):
            try:
                from dna.services.state import StatePolicy, validate_policy

                state_policy = StatePolicy.model_validate_json(value("state_policy"))
                validate_policy(state_policy)
            except ValueError as exc:
                row_diags.append(str(exc))
        dependencies = tuple(
            part.strip() for part in value("dependencies").split(";") if part.strip()
        )
        preconditions = tuple(
            part.strip() for part in value("preconditions").split(";") if part.strip()
        )
        phase = value("phase") or None
        priority = value("priority").lower() or None
        if priority and priority not in {"low", "medium", "high", "critical"}:
            row_diags.append(f"Unsupported priority: {priority}")
        if not description and not expected and not test_cases:
            row_diags.append("Missing requirement description and expected behavior")
        category = classify_requirement(instructions, assertions, test_cases)
        unsupported_message = "Structured instruction uses an unsupported operation"
        if category.value == "UNSUPPORTED" and not row_diags:
            row_diags.append(unsupported_message)
        status = (
            RequirementStatus.UNSUPPORTED
            if category.value == "UNSUPPORTED" and row_diags == [unsupported_message]
            else RequirementStatus.INVALID
            if row_diags
            else (
                RequirementStatus.EXECUTABLE
                if instructions and assertions or test_cases
                else RequirementStatus.INCOMPLETE
                if expected or description
                else RequirementStatus.INVALID
            )
        )
        items.append(
            Requirement(
                requirement_id=req_id,
                description=description,
                source_file=str(source) if source else "Chat",
                source_row=row_num,
                phase=phase,
                module=value("module") or "default",
                group=value("group") or None,
                priority=priority,
                preconditions=preconditions,
                state_policy=state_policy,
                dependencies=dependencies,
                expected_behavior=expected,
                instructions=instructions,
                assertions=assertions,
                test_cases=test_cases,
                status=status,
                category=category,
                diagnostics=tuple(row_diags),
                raw=raw,
            )
        )
    known = {item.requirement_id for item in items}
    updated: list[Requirement] = []
    for item in items:
        missing = sorted(set(item.dependencies) - known)
        if missing:
            updated.append(
                item.model_copy(
                    update={
                        "status": RequirementStatus.INVALID,
                        "diagnostics": (
                            *item.diagnostics,
                            f"Unknown dependencies: {', '.join(missing)}",
                        ),
                    }
                )
            )
        else:
            updated.append(item)
    graph = {item.requirement_id: item.dependencies for item in updated}
    visiting: set[str] = set()
    visited: set[str] = set()
    cycles: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            cycles.update(visiting)
            return
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph.get(node, ()):
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)
    updated = [
        item.model_copy(
            update={
                "status": RequirementStatus.INVALID,
                "diagnostics": (*item.diagnostics, "Requirement dependency cycle detected"),
            }
        )
        if item.requirement_id in cycles
        else item
        for item in updated
    ]
    return RequirementSet(
        source, hashlib.sha256(data).hexdigest(), tuple(updated), tuple(diagnostics), mapping
    )
