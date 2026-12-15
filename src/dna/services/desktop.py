"""Read-only project inspection and one-shot Windows UI Automation observations."""

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from dna.analysis.analyzer import resource_hints
from dna.analysis.desktop import digest, inspect_project
from dna.build.policy import build_capabilities
from dna.requirements.documents import fingerprint, load_oracle


class InvalidInput(ValueError):
    """No action dispatched because input integrity could not be established."""


@dataclass(frozen=True)
class DesktopAdapter:
    technology: str
    module: str
    actions: tuple[str, ...]
    requirement: str

    def accepts(self, runtime: dict[str, Any], majors: list[str]) -> bool:
        return (
            runtime["module"] == self.module
            and runtime["major"] in ("5", "6")
            and (not majors or runtime["major"] in majors)
        )


ADAPTERS = {
    adapter.technology: adapter
    for adapter in (
        DesktopAdapter(
            "Qt Widgets",
            "Widgets",
            ("click", "set_text"),
            "Requires accessible Windows Button, Edit or Text controls with unique IDs.",
        ),
        DesktopAdapter(
            "Qt Quick",
            "Quick",
            ("click", "set_text"),
            "Requires Qt Quick accessibility roles, unique AutomationIds and UIA patterns.",
        ),
    )
}


def capabilities(root: Path) -> dict[str, Any]:
    facts = inspect_project(root)
    adapter = ADAPTERS.get(facts["classification"])
    systems = set(facts.get("build_systems", []))
    issues = []
    if not adapter:
        issues.append("No adapter for ambiguous or mixed runtime technologies.")
    if not systems.intersection({"qmake", "CMake"}):
        issues.append("No supported project description detected.")
    if set(facts.get("qt_majors", [])) - {"5", "6"}:
        issues.append("Unsupported Qt major detected. Runtime checks cover only Qt 5 and 6.")
    if not facts["complete"]:
        issues.append("Incomplete inspection. Resolve file limits or unreadable inputs.")
    if facts["resource_hints"]:
        issues.append("Unverified external resources. Native actions are blocked.")
    return {
        **facts,
        "project": str(root.resolve(strict=True)),
        "supported": not issues,
        "build_capabilities": build_capabilities(facts),
        "qt_version": " / ".join(facts.get("qt_majors", [])) or "unknown until runtime",
        "adapters": [adapter.module + " UI Automation"] if adapter else [],
        "actions": list(adapter.actions) if adapter else [],
        "limitations": [
            *issues,
            *([adapter.requirement] if adapter else []),
            "Runtime verification required. No kit, hardware, custom gesture or signal tests.",
        ],
        "blockers": issues,
    }


def project_reference(facts: dict[str, Any]) -> dict[str, Any]:
    return {key: facts[key] for key in ("classification", "supported", "adapters")}


def _text(value: Any) -> bool:
    return (
        isinstance(value, str) and bool(value.strip()) and len(value) <= 512 and "\x00" not in value
    )


def unsupported(item: Any, adapter: DesktopAdapter | None = None) -> str:
    if not item.expected_behavior and not any(
        a.get("expected") is not None for a in item.assertions
    ):
        return "Unresolved expectation. Clarify in chat using instruction => expected text."
    if (
        item.status.value != "EXECUTABLE"
        or not 1 <= len(item.instructions) <= 8
        or not 1 <= len(item.assertions) <= 8
    ):
        return "Requires 1-8 structured actions and 1-8 independent text assertions."
    if resource_hints(item.description) or "hardware" in item.description.lower():
        return "External hardware or resource prerequisite is unverified."
    if item.diagnostics or item.preconditions or item.dependencies or item.test_cases:
        return "Review requirements diagnostics, dependencies or compound test cases."
    for step in item.instructions:
        action = step.get("action")
        allowed = {"action", "target", "value"} if action == "set_text" else {"action", "target"}
        if (
            action not in (adapter.actions if adapter else ("click", "set_text"))
            or set(step) != allowed
            or not _text(step.get("target"))
            or (action == "set_text" and not _text(step.get("value")))
        ):
            return "Requires a supported click or set_text and an exact AutomationId."
    seen = set()
    for check in item.assertions:
        if (
            set(check) != {"target", "property", "operator", "expected"}
            or check.get("property") != "text"
            or check.get("operator") != "equals"
            or not _text(check.get("target"))
            or not _text(check.get("expected"))
            or check["target"] in seen
        ):
            return "Requires distinct targets and explicit exact text expectations."
        seen.add(check["target"])
    if item.expected_behavior and (
        len(item.assertions) != 1 or item.expected_behavior != item.assertions[0]["expected"]
    ):
        return "Review conflicting expected behavior and assertion."
    return ""


def _bridge(payload: dict[str, Any]) -> tuple[str, Any]:
    if os.name != "nt":
        return "BLOCKED", "Windows UI Automation is required."
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).with_name("observe.ps1").read_text(encoding="utf-8")
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
        input=(json.dumps(payload, ensure_ascii=True) + "\n").encode("ascii"),
        capture_output=True,
        timeout=8,
        check=True,
        cwd=shell.parent,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    value = json.loads(result.stdout)
    return value["state"], value["detail"]


def candidates(root: Path) -> list[dict[str, Any]]:
    """Only list visible processes belonging to this project. Never invoke a control."""
    state, found = _bridge({"discoveryRoot": str(root)})
    if state != "CANDIDATES" or not isinstance(found, list):
        raise ValueError("Cannot check running Windows applications")
    result = []
    for item in found:
        exe = Path(item["path"])
        if exe.is_file() and exe.resolve(strict=True).is_relative_to(root):
            result.append({"pid": int(item["pid"]), "name": exe.name, "path": str(exe)})
    return result


def inspect_runtime(
    pid: int, *, expected_path: str | None = None, expected_stamp: str | None = None
) -> dict[str, Any]:
    """Read accessible controls from one process after validating its identity."""
    if not 0 < pid <= 2147483647:
        raise ValueError("A valid process ID is required")
    if expected_path is None or expected_stamp is None:
        state, identity = _bridge({"pid": pid})
        if state != "READY" or not isinstance(identity, dict):
            raise ValueError(
                str(identity) if isinstance(identity, str) else "Process identity unavailable"
            )
        if expected_path is not None and identity.get("path") != expected_path:
            raise ValueError("Process executable is outside the authorized project")
        expected_path = expected_path or identity.get("path")
        expected_stamp = expected_stamp or identity.get("stamp")
        if not expected_path or not expected_stamp:
            raise ValueError("Process identity response is incomplete")
    before = (expected_path, expected_stamp)
    state, detail = _bridge(
        {"inspectPid": pid, "expectedPath": expected_path, "expectedStamp": expected_stamp}
    )
    if state != "INSPECTED" or not isinstance(detail, dict):
        raise ValueError(str(detail) if isinstance(detail, str) else "Runtime inspection blocked")
    if (
        detail.get("pid") != pid
        or detail.get("path") != before[0]
        or detail.get("stamp") != before[1]
        or not isinstance(detail.get("controls"), list)
    ):
        raise ValueError("Runtime inspection returned invalid identity")
    required = {
        "automation_id": str,
        "accessible_name": str,
        "control_type": str,
        "process_id": int,
        "parent_automation_id": (str, type(None)),
        "parent_accessible_name": (str, type(None)),
        "parent_control_type": (str, type(None)),
        "hierarchy": list,
        "window": dict,
        "enabled": bool,
        "is_offscreen": bool,
        "supported_patterns": list,
        "supported_actions": list,
        "supported_observations": list,
        "read_only": (bool, type(None)),
        "runtime_id": str,
        "evidence_type": str,
    }
    for descriptor in detail["controls"]:
        if not isinstance(descriptor, dict) or any(
            key not in descriptor or not isinstance(descriptor[key], cast(Any, kind))
            for key, kind in required.items()
        ):
            raise ValueError("Runtime inspection returned a malformed control descriptor")
        if len(descriptor["hierarchy"]) > 16 or any(
            len(descriptor[key]) > 512 for key in ("automation_id", "accessible_name", "runtime_id")
        ):
            raise ValueError("Runtime inspection exceeded hierarchy or metadata limits")
        if descriptor["process_id"] != pid or descriptor["evidence_type"] != "runtime_uia":
            raise ValueError("Runtime control ownership or evidence is invalid")
        if not all(
            isinstance(node, dict)
            and all(
                isinstance(node.get(key), str)
                for key in ("automation_id", "accessible_name", "control_type")
            )
            for node in descriptor["hierarchy"]
        ):
            raise ValueError("Runtime control hierarchy is malformed")
        if not all(
            isinstance(value, str)
            for key in ("automation_id", "accessible_name", "runtime_id")
            for value in [descriptor[key]]
        ):
            raise ValueError("Runtime control identifiers are malformed")
        if not all(
            isinstance(value, str)
            for key in ("supported_patterns", "supported_actions", "supported_observations")
            for value in descriptor[key]
        ):
            raise ValueError("Runtime capability metadata is malformed")
    if not isinstance(detail.get("complete"), bool) or not isinstance(
        detail.get("limitations"), list
    ):
        raise ValueError("Runtime inspection completeness metadata is malformed")
    if len(detail["controls"]) > 500 or any(
        not isinstance(x, str) or len(x) > 256 for x in detail["limitations"]
    ):
        raise ValueError("Runtime inspection exceeded bounded inventory limits")
    state, after = _bridge({"pid": pid})
    if (
        state != "READY"
        or not isinstance(after, dict)
        or (after.get("path"), after.get("stamp")) != before
    ):
        raise ValueError("Process identity changed during runtime inspection")
    return detail


def inspect_project_runtime(root: Path, pid: int) -> dict[str, Any]:
    """Authorize a PID against the canonical selected project before reading UIA."""
    project = root.resolve(strict=True)
    if not project.is_dir():
        raise ValueError("Project directory required")
    authorized = next((item for item in candidates(project) if item["pid"] == pid), None)
    if authorized is None:
        raise ValueError("Selected process is not an authorized project candidate")
    return inspect_runtime(pid, expected_path=authorized["path"])


def requested_ids(prompt: str, requirements: Any) -> list[str]:
    """Only an explicit scope can narrow a reviewed requirements."""
    if not prompt.strip().startswith("/"):
        return []
    command, _, argument = prompt.strip().partition(" ")
    ids = list(dict.fromkeys(filter(None, re.split(r"[,\s]+", argument))))
    known = {row.requirement_id for row in requirements.requirements}
    if command != "/only" or not ids or not set(ids) <= known:
        raise ValueError("Use /only followed by existing requirements requirement IDs.")
    return ids


def execute(
    record: dict[str, Any],
    root: Path,
    csv: Path | None,
    reviewed: str,
    pid: int,
    progress: Callable[[dict[str, Any]], None],
    *,
    review: Any = None,
    typed: str | None = None,
) -> dict[str, Any]:
    start = time.monotonic()
    baseline = record["analysis"].get("source_fingerprint")
    try:
        before = digest(root)
        requirements = load_oracle(csv, typed)
    except (ValueError, OSError) as exc:
        raise InvalidInput("Cannot verify project or requirements") from exc
    adapter = ADAPTERS.get(record["analysis"].get("classification", ""))
    if requirements.diagnostics or reviewed != requirements.fingerprint:
        raise InvalidInput("requirements changed before dispatch")
    rows: list[dict[str, Any]] = []
    if baseline and before != baseline:
        raise InvalidInput("Source changed before dispatch")
    selected = set(record.get("selected_ids", []))
    items = requirements.requirements
    if review is not None:
        from dna.analysis.context import build_application_context
        from dna.planning.desktop import resolve

        facts = capabilities(root)
        runtime_context = inspect_project_runtime(root, pid) if review.context_process_id else None
        if review.application_context_fingerprint:
            facts["application_context"] = build_application_context(root, facts, runtime_context)
        items = tuple(resolve(review, requirements, facts).values())
    planned = [row for row in items if not selected or row.requirement_id in selected]
    issue = ""
    identity: dict[str, Any] = {}
    info: Any
    try:
        if adapter is None:
            state, info = "BLOCKED", "No verified runtime adapter."
        elif any(not unsupported(row, adapter) for row in planned):
            state, info = _bridge({"pid": pid})
        else:
            state, info = "BLOCKED", "No supported actions"
        if state != "READY":
            issue = str(info)
        elif not adapter or not isinstance(info, dict):
            issue = "Runtime probe did not return a verified identity."
        elif not adapter.accepts(info, record["analysis"].get("qt_majors", [])):
            issue = "Runtime technology or Qt major differs from the inspected project."
        elif not Path(info["path"]).resolve(strict=True).is_relative_to(root):
            issue = "Selected process executable is outside this project."
        else:
            identity = {
                "pid": pid,
                "stamp": info["stamp"],
                "handle": info.get("handle"),
                "path": info["path"],
                "module": adapter.module,
                "major": info["major"],
            }
            record["analysis"]["qt_runtime"] = info["qt"] or "unknown"
    except subprocess.TimeoutExpired:
        issue = "Process identity probe timed out before dispatch."
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        issue = "Process probe could not verify the executable or runtime identity."
    uncertain = False
    invalid = False
    for index, item in enumerate(planned, 1):
        progress(
            {
                **record,
                "events": [
                    {
                        "stage": "Execute",
                        "status": "started",
                        "message": f"Checking {index} of {len(planned)}",
                    }
                ],
            }
        )
        reason = (
            (review.blocked.get(item.requirement_id) if review else None)
            or unsupported(item, adapter)
            or record.get("prerequisite")
            or issue
        )
        if invalid:
            reason = "Integrity check failed. Execution stopped."
        if uncertain:
            reason = "Stopped after uncertain action. Reconcile manually."
        elif time.monotonic() - start > 50:
            reason = "Execution budget exhausted before dispatch."
        expected = (
            item.assertions[0].get("expected")
            if len(item.assertions) == 1
            else [a.get("expected") for a in item.assertions] or item.expected_behavior
        )
        row = {
            "requirement_id": item.requirement_id,
            "expected": expected,
            "status": "BLOCKED",
            "actual": None,
            "diagnostics": [],
            "evidence_reference": None,
        }
        rows.append(row)
        if not reason:
            try:
                invalid = digest(root) != before or fingerprint(csv, typed) != reviewed
            except (OSError, ValueError):
                invalid = True
            if invalid:
                row["diagnostics"] = ["Integrity check failed before action."]
                continue
            if time.monotonic() - start > 50:
                row["diagnostics"] = ["Execution budget exhausted before dispatch."]
                continue
            if item.state_policy:
                from dna.services.state import prepare

                try:
                    managed = prepare(
                        item.state_policy,
                        facts if review is not None else record["analysis"],
                        identity,
                        bool(record.get("state_authorized")),
                        _bridge,
                        review.state_strategies.get(item.requirement_id) if review else None,
                    )
                except Exception as exc:
                    managed = {
                        "status": "STATE_UNOBSERVABLE",
                        "attempted": False,
                        "diagnostic": type(exc).__name__,
                    }
                row["state_management"] = managed
                managed["inherited_from"] = rows[-2]["requirement_id"] if len(rows) > 1 else None
                try:
                    state_integrity = digest(root) == before and fingerprint(csv, typed) == reviewed
                except (OSError, ValueError):
                    state_integrity = False
                if not state_integrity:
                    managed["status"] = "INTEGRITY_CHANGED_AFTER_SETUP"
                if managed["status"] != "SATISFIED":
                    row["diagnostics"] = [managed["status"]]
                    if managed.get("attempted"):
                        row["status"] = "UNKNOWN_OUTCOME"
                        uncertain = True
                    continue
            targets = [check["target"] for check in item.assertions]
            try:
                from dna.services.resolution import ResolutionError, resolution_request

                payload = resolution_request(
                    facts if review is not None else record["analysis"],
                    identity,
                    list(item.instructions),
                    targets,
                )
                if item.state_policy:
                    from dna.services.resolution import target_contracts

                    payload["requiredState"] = [
                        c.model_dump() for c in item.state_policy.conditions
                    ]
                    payload["controls"].update(
                        target_contracts(
                            facts if review is not None else record["analysis"],
                            [c.target for c in item.state_policy.conditions],
                        )
                    )
                payload["reportResolution"] = True
                from dna.services.observation import evaluate, oracle_digest

                binding = {
                    "execution_id": uuid4().hex,
                    "requirement_id": item.requirement_id,
                    "source": before,
                    "oracle": reviewed,
                    "assertions": oracle_digest(item),
                    "review": review.normalized_hash if review else None,
                    "pid": pid,
                    "handle": identity.get("handle"),
                    "session": record.get("session_id"),
                    "approval": record.get("approval_binding"),
                    "context": review.application_context_fingerprint if review else None,
                    "path": identity.get("path"),
                    "stamp": identity.get("stamp"),
                }
                payload["evidenceBinding"] = binding
                row["evidence_binding"] = binding
            except ResolutionError as exc:
                row["diagnostics"] = [str(exc)]
                continue
            try:
                state, value = _bridge(payload)
            except Exception:
                state, value = "UNKNOWN_OUTCOME", "Lost UI Automation response."
            if isinstance(value, dict) and "resolution" in value:
                row["resolution"] = (
                    value["resolution"] if isinstance(value["resolution"], dict) else {}
                )
            if isinstance(value, dict) and "execution_evidence" in value:
                evidence = value["execution_evidence"]
                if not isinstance(evidence, dict):
                    evidence = {
                        "binding": binding,
                        "outcome": "UNKNOWN_OUTCOME",
                        "actions": [],
                        "samples": [],
                        "dispatch_uncertain": True,
                    }
                row["execution_evidence"] = evidence
                evaluated = evaluate(item, evidence, binding)
                row.update(evaluated)
                if evaluated["status"] in {"PASS", "FAIL"}:
                    row["evidence_reference"] = f"Native UIA execution {binding['execution_id']}"
                    if item.state_policy and item.state_policy.cleanup:
                        from dna.services.state import StatePolicy, Strategy, prepare

                        cleanup = StatePolicy(
                            conditions=item.state_policy.cleanup_conditions,
                            strategies=[
                                Strategy(
                                    reference="S0",
                                    actions=item.state_policy.cleanup,
                                    side_effects="Explicitly approved restoration",
                                )
                            ],
                            inputs=item.state_policy.inputs,
                        )
                        try:
                            row["cleanup"] = prepare(
                                cleanup,
                                facts if review is not None else record["analysis"],
                                identity,
                                bool(record.get("state_authorized")),
                                _bridge,
                            )
                        except Exception:
                            row["cleanup"] = {"status": "CLEANUP_FAILED"}
                        if (
                            cast(dict[str, Any], row["cleanup"]).get("attempted")
                            and cast(dict[str, Any], row["cleanup"])["status"] != "SATISFIED"
                        ):
                            uncertain = True
                    continue
                if (
                    state == "BLOCKED"
                    and not evidence.get("actions")
                    and not evidence.get("dispatch_uncertain")
                    and not cast(dict[str, Any], row.get("resolution") or {}).get("dispatched")
                ):
                    row["status"] = "BLOCKED"
                else:
                    state = "UNKNOWN_OUTCOME"
                value = "; ".join(evaluated["diagnostics"])
            elif state != "BLOCKED":
                row["execution_evidence"] = {
                    "binding": binding,
                    "outcome": "UNKNOWN_OUTCOME",
                    "actions": [],
                    "samples": [],
                    "dispatch_uncertain": True,
                }
                state, value = (
                    "UNKNOWN_OUTCOME",
                    "Native evidence is missing; dispatch may have occurred. Do not replay.",
                )
            if state != "BLOCKED":
                uncertain = True
                row["status"] = "UNKNOWN_OUTCOME"
            reason = str(value)
        row["diagnostics"] = [reason]
    after = oracle_after = None
    try:
        after = digest(root)
        oracle_after = fingerprint(csv, typed)
    except Exception:
        record["diagnostics"] = ["Could not complete integrity verification."]
    if invalid or after != before or reviewed != oracle_after:
        for row in rows:
            execution = row.get("execution_evidence") or {}
            attempted = (
                execution.get("dispatch_uncertain")
                or any(
                    action.get("attempted")
                    for action in execution.get("actions", [])
                    if isinstance(action, dict)
                )
                or (row.get("resolution") or {}).get("dispatched")
            )
            if attempted:
                row["status"] = "UNKNOWN_OUTCOME"
                uncertain = True
            elif row["status"] != "UNKNOWN_OUTCOME":
                row["status"] = "BLOCKED"
            row["diagnostics"].append("Source or requirements integrity verification failed.")
        record["diagnostics"] = ["Source or requirements integrity verification failed."]
        status = "UNKNOWN_OUTCOME" if uncertain else "INVALID"
    elif uncertain:
        status = "UNKNOWN_OUTCOME"
    elif any(row["status"] == "FAIL" for row in rows):
        status = "FAIL"
    elif not rows or any(row["status"] == "BLOCKED" for row in rows):
        status = "BLOCKED"
    else:
        status = "PASS"
    return {
        **record,
        "status": status,
        "requirement_results": rows,
        "created_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "events": [{"stage": "Execute", "status": status, "message": "UI Automation finished"}],
        "functional_report": {
            "source_before": before,
            "source_after": after,
            "oracle_before": reviewed,
            "oracle_after": oracle_after,
            "requirement_source": csv.name if csv else "Chat",
            "local_inference": {
                "planner": "deterministic",
                "model_calls": 0,
                "total_inference_ms": 0,
            },
        },
    }
