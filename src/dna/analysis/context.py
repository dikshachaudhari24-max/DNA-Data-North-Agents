"""Conservative correlation of static Qt declarations and runtime UIA evidence."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _role(qt_class: str | None) -> str | None:
    roles = {
        "QPushButton": "ControlType.Button",
        "QToolButton": "ControlType.Button",
        "QCommandLinkButton": "ControlType.Button",
        "QLabel": "ControlType.Text",
        "QTextBrowser": "ControlType.Text",
        "QLineEdit": "ControlType.Edit",
        "QTextEdit": "ControlType.Edit",
        "QPlainTextEdit": "ControlType.Edit",
        "QCheckBox": "ControlType.CheckBox",
        "QRadioButton": "ControlType.RadioButton",
        "QGroupBox": "ControlType.Group",
        "QMainWindow": "ControlType.Window",
        "QDialog": "ControlType.Window",
    }
    return roles.get(qt_class or "")


def correspondence_issue(record: dict[str, Any]) -> str | None:
    """Classify retained identity evidence, independently of compact display metadata."""
    status = record.get("match_status")
    candidates = record.get("runtime_candidates", [])
    if status == "AMBIGUOUS" or len(candidates) > 1:
        return "AMBIGUOUS"
    if status == "CONFLICT" or record.get("identity_conflict"):
        return "CONFLICT"
    if status == "MATCHED":
        source, runtime = record.get("static"), record.get("runtime")
        if not source or not runtime or candidates and candidates[0] != runtime:
            return "CONFLICT"
        if (
            source.get("hierarchy")
            and runtime.get("hierarchy")
            and not _candidates(source, [runtime])
        ):
            return "CONFLICT"
    return None


def _path(control: dict[str, Any], static: bool) -> tuple[str, ...]:
    if static:
        return tuple(str(v) for v in control.get("hierarchy", []) if v)
    return tuple(
        str(node.get("automation_id"))
        for node in control.get("hierarchy", [])
        if isinstance(node, dict) and node.get("automation_id")
    )


def _candidates(source: dict[str, Any], lives: list[dict[str, Any]]) -> list[tuple[int, str]]:
    obj = source.get("object_name")
    role = _role(source.get("qt_class"))
    if not obj or not role:
        return []
    spath = _path(source, True)
    result = []
    for i, runtime in enumerate(lives):
        aid = runtime.get("automation_id") or ""
        if not aid or runtime.get("control_type") != role:
            continue
        id_match = aid == obj or aid.rsplit(".", 1)[-1] == obj
        parent = runtime.get("parent_automation_id")
        parent_match = bool(len(spath) > 1 and parent and parent.rsplit(".", 1)[-1] == spath[-2])
        # A matching leaf such as ``panel`` is insufficient when its qualified
        # parent points into a different window/root. Runtime UIA supplies that
        # root in the hierarchy and owning-window metadata.
        parent_root = parent.rsplit(".", 1)[0] if parent and "." in parent else None
        hierarchy_root = next(
            (
                str(node.get("automation_id", ""))
                for node in runtime.get("hierarchy", [])[:1]
                if isinstance(node, dict)
            ),
            "",
        )
        runtime_root = runtime.get("window", {}).get("automation_id") or hierarchy_root
        parent_root_conflict = bool(
            parent_match
            and parent_root
            and runtime_root
            and parent_root.rsplit(".", 1)[-1] != runtime_root.rsplit(".", 1)[-1]
        )
        parent_conflict = bool(
            len(spath) > 1 and parent and (not parent_match or parent_root_conflict)
        )
        static_window = source.get("owning_window")
        runtime_window = runtime.get("window", {}).get("automation_id", "")
        window_conflict = bool(
            static_window and runtime_window and runtime_window.rsplit(".", 1)[-1] != static_window
        )
        window_match = bool(
            static_window and runtime_window and runtime_window.rsplit(".", 1)[-1] == static_window
        )
        # Accessible text is dynamic presentation evidence and may change at
        # runtime. It can explain a match but never veto strong structural identity.
        label_match = bool(
            source.get("declared_text")
            and source["declared_text"] == runtime.get("accessible_name")
        )
        # A name alone never binds identity. Require structural corroboration.
        if parent_conflict or window_conflict:
            continue
        if id_match and (parent_match or window_match):
            reasons = ["object identifier corresponds", "compatible control role"]
            if parent_match:
                reasons.append("parent hierarchy corresponds")
            if window_match:
                reasons.append("owning window corresponds")
            if label_match:
                reasons.append("declared and accessible labels correspond")
            result.append((i, "; ".join(reasons)))
        elif label_match and parent_match and window_match:
            result.append((i, "accessible label, compatible role, parent, and window correspond"))
    return result


def build_application_context(
    project: Path, static: dict[str, Any], runtime: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build JSON evidence context. Correlation never grants execution permission."""
    root = project.resolve(strict=True)
    if runtime is not None:
        exe = Path(runtime.get("path", "")).resolve(strict=True)
        if (
            not exe.is_relative_to(root)
            or runtime.get("pid") is None
            or runtime.get("stamp") is None
        ):
            raise ValueError("Runtime process is not authorized for this project")
    sources = sorted(
        static.get("control_inventory", []), key=lambda x: json.dumps(x, sort_keys=True)
    )
    lives = (
        sorted(
            runtime.get("controls", []),
            key=lambda x: (
                x.get("automation_id", ""),
                x.get("runtime_id", ""),
                x.get("process_id", 0),
            ),
        )
        if runtime
        else []
    )
    controls = []
    graph = [_candidates(source, lives) for source in sources]
    runtime_degrees = {
        i: sum(any(j == i for j, _ in edges) for edges in graph) for i in range(len(lives))
    }
    for si, source in enumerate(sources):
        matches = graph[si]
        record = {
            "static": source,
            "runtime": None,
            "runtime_candidates": [lives[i] for i, _ in matches],
            "match_status": "STATIC_ONLY",
            "match_reasons": [],
            "uncertainty": [],
        }
        if len(matches) == 1 and runtime_degrees[matches[0][0]] == 1:
            i, why = matches[0]
            record.update(runtime=lives[i], match_status="MATCHED", match_reasons=[why])
        elif matches:
            record.update(
                match_status="AMBIGUOUS",
                match_reasons=[why for _, why in matches],
                uncertainty=["Multiple static or runtime controls may share this identity."],
            )
        elif (
            source.get("object_name")
            and _role(source.get("qt_class"))
            and any(
                source.get("object_name") == (live.get("automation_id") or "").rsplit(".", 1)[-1]
                for live in lives
            )
        ):
            record.update(
                identity_conflict=True,
                uncertainty=[
                    "Runtime identity resembles this declaration but structural evidence conflicts."
                ],
            )
        controls.append(record)
    matched_indices = {
        i
        for record in controls
        if record["match_status"] == "MATCHED"
        for i, r in enumerate(lives)
        if record["runtime"] == r
    }
    candidate_indices = {i for edges in graph for i, _ in edges}
    for i, live in enumerate(lives):
        if i not in matched_indices and i not in candidate_indices:
            controls.append(
                {
                    "static": None,
                    "runtime": live,
                    "runtime_candidates": [],
                    "match_status": "RUNTIME_ONLY",
                    "match_reasons": [],
                    "uncertainty": [],
                }
            )
    controls.sort(
        key=lambda c: (c["match_status"], json.dumps(c["static"] or c["runtime"], sort_keys=True))
    )
    limitations = list(static.get("limitations", []))
    if runtime is None:
        limitations.append("Runtime inspection unavailable.")
    else:
        limitations.extend(runtime.get("limitations", []))
    if not static.get("complete") or runtime is not None and not runtime.get("complete"):
        limitations.append("Inspection is partial.")
    semantic_evidence = {
        "project": str(root),
        "source_fingerprint": static.get("source_fingerprint"),
        "runtime_identity": {
            k: runtime.get(k) for k in ("pid", "path", "stamp", "handle", "qt", "major", "module")
        }
        if runtime
        else None,
        "runtime_window_identity": sorted(
            {json.dumps(c.get("window", {}), sort_keys=True) for c in lives}
        ),
        "static_complete": bool(static.get("complete")),
        "runtime_complete": bool(runtime and runtime.get("complete")),
        "controls": controls,
        "limitations": sorted(set(limitations)),
    }
    encoded = json.dumps(semantic_evidence, sort_keys=True, ensure_ascii=False)
    return {
        "project": str(root),
        "source_fingerprint": static.get("source_fingerprint"),
        "runtime_identity": {
            k: runtime.get(k) for k in ("pid", "path", "stamp", "handle", "qt", "major", "module")
        }
        if runtime
        else None,
        "runtime_window_identity": sorted(
            {json.dumps(c.get("window", {}), sort_keys=True) for c in lives}
        ),
        "static_complete": bool(static.get("complete")),
        "runtime_complete": bool(runtime and runtime.get("complete")),
        "created_at": datetime.now(UTC).isoformat(),
        "static_count": len(sources),
        "runtime_count": len(lives),
        "matched_count": sum(c["match_status"] == "MATCHED" for c in controls),
        "ambiguous_count": sum(c["match_status"] == "AMBIGUOUS" for c in controls),
        "static_only_count": sum(c["match_status"] == "STATIC_ONLY" for c in controls),
        "runtime_only_count": sum(c["match_status"] == "RUNTIME_ONLY" for c in controls),
        "controls": controls,
        "limitations": sorted(set(limitations)),
        "fingerprint": hashlib.sha256(encoded.encode()).hexdigest(),
    }
