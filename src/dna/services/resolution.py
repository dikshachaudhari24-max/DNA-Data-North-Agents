"""Trusted runtime target contracts shared by dispatch and read-only diagnostics."""

from typing import Any

from dna.analysis.context import correspondence_issue


class ResolutionError(ValueError):
    pass


def target_contracts(facts: dict[str, Any], targets: list[str]) -> dict[str, Any]:
    """Retain structural evidence, never expected values or accessible output text."""
    context = facts.get("application_context", {})
    result = {}
    for target in dict.fromkeys(targets):
        records = [
            r
            for r in context.get("controls", [])
            if (r.get("static") or {}).get("object_name") == target
        ]
        sources = [s for s in facts.get("control_inventory", []) if s.get("object_name") == target]
        if len(records) > 1 or len(sources) > 1:
            raise ResolutionError("AMBIGUOUS: duplicate static target")
        record = records[0] if records else {}
        if correspondence_issue(record):
            raise ResolutionError("HIERARCHY_CONFLICT: unresolved correspondence")
        source = record.get("static") or (sources[0] if sources else {})
        runtime = record.get("runtime") or {}
        result[target] = {
            "static_id": target,
            "hierarchy": source.get("hierarchy", []),
            "window_id": source.get("owning_window"),
            "runtime": {
                k: runtime[k]
                for k in (
                    "automation_id",
                    "runtime_id",
                    "process_id",
                    "control_type",
                    "parent_automation_id",
                    "hierarchy",
                    "window",
                )
                if k in runtime
            },
        }
        # Hierarchy labels can contain live output text. Keep structural identity only.
        if runtime:
            result[target]["runtime"]["hierarchy"] = [
                {"automation_id": p.get("automation_id"), "control_type": p.get("control_type")}
                for p in runtime.get("hierarchy", [])
            ]
            result[target]["runtime"]["window"] = {
                "automation_id": runtime.get("window", {}).get("automation_id")
            }
    return result


def resolution_request(
    facts: dict[str, Any], identity: dict[str, Any], steps: list[dict[str, Any]], outputs: list[str]
) -> dict[str, Any]:
    targets = [s["target"] for s in steps] + outputs
    if not 1 <= len(steps) <= 8 or not 1 <= len(outputs) <= 8:
        raise ResolutionError("UNSUPPORTED_CAPABILITY: bounded actions and observations required")
    if any(s.get("action") not in {"click", "set_text"} for s in steps):
        raise ResolutionError("UNSUPPORTED_CAPABILITY: unknown action")
    runtime_identity = facts.get("application_context", {}).get("runtime_identity")
    if facts.get("application_context", {}).get("runtime_complete") is False and runtime_identity:
        raise ResolutionError("INCOMPLETE_EVIDENCE: runtime inspection was partial")
    if runtime_identity and any(
        runtime_identity.get(k) != identity.get(k) for k in ("pid", "path", "stamp", "handle")
    ):
        raise ResolutionError("STALE_IDENTITY: reviewed process or window changed")
    return {
        **identity,
        "steps": steps,
        "outputs": outputs,
        "controls": target_contracts(facts, targets),
    }
