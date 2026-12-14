"""Conservative correlation of static Qt declarations and runtime UIA evidence."""

from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from typing import Any


def _role(qt_class: str | None) -> str | None:
    if not qt_class:
        return None
    if "Button" in qt_class:
        return "ControlType.Button"
    if qt_class in {"QLabel", "QTextBrowser"}:
        return "ControlType.Text"
    if qt_class in {"QLineEdit", "QTextEdit", "QPlainTextEdit"}:
        return "ControlType.Edit"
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
        rpath = _path(runtime, False)
        aid = runtime.get("automation_id") or ""
        if not aid or runtime.get("control_type") != role:
            continue
        reasons = []
        if aid == obj or rpath and rpath[-1] == obj:
            reasons.append("object identifier corresponds")
        elif source.get("declared_text") and source["declared_text"] == runtime.get("accessible_name"):
            # Labels alone do not establish identity. Require parent/window context too.
            parent = runtime.get("parent_automation_id")
            if parent and spath and parent.rsplit(".", 1)[-1] == (spath[-2] if len(spath) > 1 else ""):
                reasons.append("accessible label, role, and parent correspond")
        if reasons:
            if len(spath) > 1 and runtime.get("parent_automation_id"):
                parent_leaf = runtime["parent_automation_id"].rsplit(".", 1)[-1]
                if parent_leaf != spath[-2]:
                    continue
                reasons.append("parent hierarchy corresponds")
            static_window = source.get("owning_window")
            runtime_window = runtime.get("window", {}).get("automation_id", "")
            if static_window and runtime_window and runtime_window.rsplit(".", 1)[-1] != static_window:
                continue
            if static_window and runtime_window:
                reasons.append("owning window corresponds")
            result.append((i, "; ".join(reasons)))
    return result


def build_application_context(
    project: Path, static: dict[str, Any], runtime: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build JSON evidence context. Correlation never grants execution permission."""
    root = project.resolve(strict=True)
    if runtime is not None:
        exe = Path(runtime.get("path", "")).resolve(strict=True)
        if not exe.is_relative_to(root) or runtime.get("pid") is None or runtime.get("stamp") is None:
            raise ValueError("Runtime process is not authorized for this project")
    sources = sorted(static.get("control_inventory", []), key=lambda x: json.dumps(x, sort_keys=True))
    lives = sorted(runtime.get("controls", []), key=lambda x: (x.get("automation_id", ""), x.get("runtime_id", ""))) if runtime else []
    controls = []
    used: set[int] = set()
    for source in sources:
        matches = _candidates(source, lives)
        free = [(i, why) for i, why in matches if i not in used]
        record = {"static": source, "runtime": None, "runtime_candidates": [lives[i] for i, _ in matches], "match_status": "STATIC_ONLY", "match_reasons": [], "uncertainty": []}
        if len(matches) == 1 and len(free) == 1:
            i, why = free[0]
            record.update(runtime=lives[i], match_status="MATCHED", match_reasons=[why])
            used.add(i)
        elif matches:
            record.update(match_status="AMBIGUOUS", match_reasons=[why for _, why in matches], uncertainty=["Multiple static or runtime controls may share this identity."])
        controls.append(record)
    candidate_indices = {i for source in sources for i, _ in _candidates(source, lives)}
    for i, live in enumerate(lives):
        if i not in used and i not in candidate_indices:
            controls.append({"static": None, "runtime": live, "runtime_candidates": [], "match_status": "RUNTIME_ONLY", "match_reasons": [], "uncertainty": []})
    controls.sort(key=lambda c: (c["match_status"], json.dumps(c["static"] or c["runtime"], sort_keys=True)))
    encoded = json.dumps(controls, sort_keys=True, ensure_ascii=False)
    limitations = list(static.get("limitations", []))
    if runtime is None:
        limitations.append("Runtime inspection unavailable.")
    else:
        limitations.extend(runtime.get("limitations", []))
    if not static.get("complete") or runtime is not None and not runtime.get("complete"):
        limitations.append("Inspection is partial.")
    return {
        "project": str(root), "source_fingerprint": static.get("source_fingerprint"),
        "runtime_identity": {k: runtime.get(k) for k in ("pid", "path", "stamp", "handle", "qt", "major", "module")} if runtime else None,
        "static_complete": bool(static.get("complete")), "runtime_complete": bool(runtime and runtime.get("complete")),
        "created_at": datetime.now(UTC).isoformat(), "static_count": len(sources), "runtime_count": len(lives),
        "matched_count": sum(c["match_status"] == "MATCHED" for c in controls),
        "ambiguous_count": sum(c["match_status"] == "AMBIGUOUS" for c in controls),
        "static_only_count": sum(c["match_status"] == "STATIC_ONLY" for c in controls),
        "runtime_only_count": sum(c["match_status"] == "RUNTIME_ONLY" for c in controls),
        "controls": controls, "limitations": sorted(set(limitations)),
        "fingerprint": hashlib.sha256(encoded.encode()).hexdigest(),
    }
