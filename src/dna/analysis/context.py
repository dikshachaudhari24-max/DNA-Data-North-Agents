"""Conservative correlation of static Qt declarations and runtime UIA evidence."""

from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from typing import Any

def _role(qt_class: str | None) -> str | None:
    if not qt_class:
        return None
    if "Button" in qt_class: return "ControlType.Button"
    if qt_class in {"QLabel", "QTextBrowser"}: return "ControlType.Text"
    if qt_class in {"QLineEdit", "QTextEdit", "QPlainTextEdit"}: return "ControlType.Edit"
    return None


def build_application_context(project: Path, static: dict[str, Any], runtime: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build JSON serializable evidence inventory. Never chooses execution targets."""
    root = project.resolve(strict=True)
    if runtime is not None:
        exe = Path(runtime.get("path", "")).resolve(strict=True)
        if not exe.is_relative_to(root):
            raise ValueError("Runtime process is not authorized for this project")
    sources = list(static.get("control_inventory", []))
    lives = list(runtime.get("controls", [])) if runtime else []
    static_used: set[int] = set(); runtime_used: set[int] = set(); controls=[]; ambiguous=[]
    for si, s in enumerate(sources):
        candidates=[]
        obj=s.get("object_name")
        for ri,r in enumerate(lives):
            rid=r.get("automation_id","")
            leaf=rid.rsplit(".",1)[-1] if rid else ""
            id_match=bool(obj and (rid == obj or leaf == obj))
            role_match=_role(s.get("qt_class")) == r.get("control_type")
            name_match=bool(s.get("declared_text") and s["declared_text"] == r.get("accessible_name"))
            if id_match and role_match and (name_match or not s.get("declared_text") or not r.get("accessible_name")):
                candidates.append((ri,"identifier_and_compatible_role"))
            elif name_match and role_match:
                candidates.append((ri,"label_and_compatible_role"))
        available=[c for c in candidates if c[0] not in runtime_used]
        descriptor={"static":s,"runtime_candidates":[lives[i] for i,_ in candidates],"runtime":None,"match_status":"STATIC_ONLY","match_reasons":[],"uncertainty":[]}
        if len(available)==1 and len(candidates)==1:
            ri,why=available[0]; descriptor.update(runtime=lives[ri],match_status="MATCHED",match_reasons=[why]); static_used.add(si); runtime_used.add(ri)
        elif candidates:
            descriptor.update(match_status="AMBIGUOUS",match_reasons=[why for _,why in candidates],uncertainty=["Multiple runtime controls plausibly match; no identity selected."])
            ambiguous.append(descriptor)
        controls.append(descriptor)
    for ri,r in enumerate(lives):
        if ri not in runtime_used and not any(r in c["runtime_candidates"] for c in controls):
            controls.append({"static":None,"runtime":r,"runtime_candidates":[],"match_status":"RUNTIME_ONLY","match_reasons":[],"uncertainty":[]})
    serialized=json.dumps(controls,sort_keys=True,ensure_ascii=False)
    return {"project":str(root),"source_fingerprint":static.get("source_fingerprint"),"runtime_identity":({k:runtime.get(k) for k in ("pid","path","stamp","handle","qt","major","module")} if runtime else None),"static_complete":bool(static.get("complete")),"runtime_complete":bool(runtime and runtime.get("complete")),"created_at":datetime.now(UTC).isoformat(),"static_count":len(sources),"runtime_count":len(lives),"matched_count":sum(c["match_status"]=="MATCHED" for c in controls),"ambiguous_count":len(ambiguous),"static_only_count":sum(c["match_status"]=="STATIC_ONLY" for c in controls),"runtime_only_count":sum(c["match_status"]=="RUNTIME_ONLY" for c in controls),"controls":controls,"limitations":[*static.get("limitations",[]),*(runtime.get("limitations",[]) if runtime else ["Runtime inspection unavailable."]),*( ["Inspection is partial."] if not static.get("complete") or (runtime and not runtime.get("complete")) else [])],"fingerprint":hashlib.sha256(serialized.encode()).hexdigest()}
