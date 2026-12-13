"""Read-only project inspection and one-shot Windows UI Automation observations."""

import hashlib
import json
import os
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dna.analysis.analyzer import resource_hints
from dna.analysis.models import ApplicationAnalysis
from dna.requirements.loader import load_requirements
from dna.security.integrity import fingerprint


def capabilities(analysis: ApplicationAnalysis) -> dict[str, Any]:
    widgets = analysis.classification == "Qt Widgets" and not analysis.qml_files
    eligible = widgets and bool(
        {"qmake", "cmake"} & {str(b).lower() for b in analysis.build_systems}
    )
    return {
        "supported": eligible,
        "resource_hints": [resource.kind.value for resource in analysis.resources],
        "classification": analysis.classification,
        "build_systems": list(analysis.build_systems),
        "qt_version": analysis.qt_version or "unspecified",
        "controls": sorted({widget.class_name for widget in analysis.widgets}),
        "forms": len(analysis.ui_files),
        "connections": len(analysis.signal_slot_connections),
        "resources": len(analysis.resources),
        "dependencies": len(analysis.third_party_dependencies),
        "adapters": ["Windows UI Automation"] if eligible else [],
        "limitations": [
            "Running Qt 5/6 Widgets only. Kit and build unverified. "
            "One accessible Button invocation and changed Text per row."
            if eligible
            else "Requires a Widgets-only qmake or CMake. QML is blocked.",
            "No hardware, custom controls, keyboard, dialogs, navigation or signal verification.",
        ],
    }


def unsupported(item: Any) -> str:
    if (
        item.status.value != "EXECUTABLE"
        or len(item.instructions) != 1
        or len(item.assertions) != 1
    ):
        return "Provide one click and one assertion. This adapter has no AI planning."
    if resource_hints(item.description) or "hardware" in item.description.lower():
        return "External hardware or resource prerequisite is unverified."
    if item.diagnostics:
        return "Review CSV diagnostics before execution."
    if item.preconditions or item.dependencies or item.test_cases:
        return "Dependent steps, preconditions and compound tests are unsupported."
    step, check = item.instructions[0], item.assertions[0]
    if set(step) != {"action", "target"} or step.get("action") != "click":
        return "Only a single click is supported."
    if set(check) != {"target", "property", "operator", "expected"} or (
        check["property"],
        check["operator"],
    ) != ("text", "equals"):
        return "Only exact text equality is supported."
    if not all(
        isinstance(x, str) and x.strip() and len(x) <= 512
        for x in (step["target"], check["target"], check["expected"])
    ):
        return "Missing or invalid accessibility IDs or expected text."
    if item.expected_behavior and item.expected_behavior != check["expected"]:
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


def digest(root: Path) -> str:
    files = fingerprint(root)
    if not files:
        raise ValueError("No source files available for verification")
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def execute(
    record: dict[str, Any],
    root: Path,
    csv: Path,
    reviewed: str,
    pid: int,
    progress: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    start = time.monotonic()
    before = digest(root)
    requirements = load_requirements(csv)
    if requirements.diagnostics or reviewed != requirements.fingerprint:
        raise ValueError("CSV changed before dispatch")
    rows: list[dict[str, Any]] = []
    issue = ""
    identity: dict[str, Any] = {}
    try:
        state, info = _bridge({"pid": pid})
        if state != "READY":
            issue = str(info)
        elif not Path(info["path"]).resolve(strict=True).is_relative_to(root):
            issue = "Selected process executable is outside this project."
        else:
            identity = {"pid": pid, "stamp": info["stamp"], "path": info["path"]}
            record["analysis"]["qt_runtime"] = info["qt"] or "unknown"
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        issue = "Could not verify running application before dispatch."
    uncertain = False
    for index, item in enumerate(requirements.requirements, 1):
        progress(
            {
                **record,
                "events": [
                    {
                        "stage": "Execute",
                        "status": "started",
                        "message": f"Checking {index} of {len(requirements.requirements)}",
                    }
                ],
            }
        )
        reason = unsupported(item) or record.get("prerequisite") or issue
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
            button = item.instructions[0]["target"]
            label = item.assertions[0]["target"]
            try:
                state, value = _bridge({**identity, "button": button, "label": label})
            except Exception:
                state, value = "UNKNOWN_OUTCOME", "Lost UI Automation response."
            if state == "OBSERVED" and isinstance(value, str) and value:
                row.update(
                    actual=value,
                    status="PASS" if value == expected else "FAIL",
                    evidence_reference=f"UIA Button {button} invoked, Text {label} stabilized.",
                )
                continue
            if state != "BLOCKED":
                uncertain = True
                row["status"] = "UNKNOWN_OUTCOME"
            reason = str(value)
        row["diagnostics"] = [reason]
    after = oracle_after = None
    try:
        after = digest(root)
        oracle_after = load_requirements(csv).fingerprint
    except Exception:
        record["diagnostics"] = ["Could not complete integrity verification."]
    if after != before or reviewed != oracle_after:
        for row in rows:
            if row["status"] != "UNKNOWN_OUTCOME":
                row["status"] = "BLOCKED"
            row["diagnostics"].append("Source or CSV integrity verification failed.")
        record["diagnostics"] = ["Source or CSV integrity verification failed."]
        status = "FAIL"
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
            "requirement_source": csv.name,
            "local_inference": {
                "planner": "deterministic",
                "model_calls": 0,
                "total_inference_ms": 0,
            },
        },
    }
