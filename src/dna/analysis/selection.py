"""Requirement-aware, compact selection of application evidence for local models."""

import json
import re
from typing import Any, cast

from dna.analysis.context import correspondence_issue

_ACTION_ROLES = {
    "click": {"QPushButton", "QToolButton", "QCommandLinkButton", "Button", "ToolButton"},
    "set_text": {"QLineEdit", "QTextEdit", "QPlainTextEdit", "Edit", "TextField", "TextArea"},
}
_READABLE_ROLES = {
    "QLabel",
    "Label",
    "QTextBrowser",
    "QLineEdit",
    "QTextEdit",
    "QPlainTextEdit",
    "Text",
    "Edit",
    "Document",
    "ControlType.Text",
    "ControlType.Edit",
}
_GENERIC = {
    "the",
    "a",
    "an",
    "is",
    "when",
    "should",
    "must",
    "be",
    "displayed",
    "shown",
    "value",
    "text",
    "click",
    "clicked",
    "press",
    "pressed",
    "button",
    "control",
    "output",
    "label",
    "result",
}
_OUTPUT_HINTS = {"output", "result", "display", "readout", "status", "value"}


def select_context(
    requirement: str,
    context: dict[str, Any],
    *,
    context_limit: int,
    output_budget: int,
    reserved_tokens: int = 512,
    actions: list[dict[str, Any]] | None = None,
    observation_property: str | None = None,
    observation_target: str | None = None,
    observation_targets: list[str] | None = None,
    expected_value: Any = None,
) -> dict[str, Any]:
    """Select compact evidence while preserving each required semantic role.

    Expected values are accepted only so callers can prove their separation; they
    are deliberately never inspected or used as identity terms. Token estimates
    use a conservative four UTF-8 bytes per token.
    """
    del expected_value
    controls = sorted(
        context.get("controls", []),
        key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False),
    )
    refs = {i: _control_ref(i) for i in range(len(controls))}
    action_intents = actions or _infer_actions(requirement)
    if not observation_property:
        observation_property = (
            "text"
            if re.search(
                r"\b(display\w*|shown|visible|read|verify|observe|output|result)\b",
                requirement,
                re.I,
            )
            else None
        )

    required: list[dict[str, Any]] = []
    optional: list[tuple[int, int, str, list[str]]] = []
    coverage: list[dict[str, Any]] = []
    for action in action_intents:
        kind = str(action.get("action", ""))
        target = str(action.get("target", ""))
        compatible = _ACTION_ROLES.get(kind, set())
        scored = [
            (score, i, "identity_match")
            for i, row in enumerate(controls)
            if (score := _identity_score(target, row)) > 0 and _role(row) in compatible
        ]
        best = max((score for score, _, _ in scored), default=0)
        candidates = sorted(i for score, i, _ in scored if score == best) if best else []
        required.extend(
            {"index": i, "role": f"action:{kind}", "target": target} for i in candidates
        )
        coverage.append(
            {
                "role": f"action:{kind}",
                "target": target,
                "candidate_refs": [refs[i] for i in candidates],
                "found": bool(candidates),
            }
        )
        for score, i, reason in scored:
            optional.append((score, i, f"action:{kind}:{reason}", []))

    if observation_property:
        readable = [(i, row) for i, row in enumerate(controls) if _readable(row)]
        targets: list[str | None]
        if observation_targets is not None:
            targets = list(observation_targets)
        elif observation_target:
            targets = [observation_target]
        else:
            targets = [None]
        for observation_target_value in targets:
            if observation_target_value:
                scored_observations = [
                    (score, i)
                    for i, row in readable
                    if (score := _identity_score(observation_target_value, row)) > 0
                ]
                best_observation = max((score for score, _ in scored_observations), default=0)
                observation_candidates = (
                    sorted(i for score, i in scored_observations if score == best_observation)
                    if best_observation
                    else []
                )
            else:
                stable_scores = [
                    (score, i) for i, row in readable if (score := _output_score(row)) > 0
                ]
                best_observation = max((score for score, _ in stable_scores), default=0)
                observation_candidates = (
                    sorted(i for score, i in stable_scores if score == best_observation)
                    if best_observation
                    else [i for i, _ in readable]
                )
            target_name = observation_target_value or "readable output"
            required.extend(
                {"index": i, "role": f"observation:{observation_property}", "target": target_name}
                for i in observation_candidates
            )
            coverage.append(
                {
                    "role": f"observation:{observation_property}",
                    "target": target_name,
                    "candidate_refs": [refs[i] for i in observation_candidates],
                    "found": bool(observation_candidates),
                }
            )
        for i, row in readable:
            score = _output_score(row)
            if score:
                optional.append((score, i, "observation:stable_identity", []))

    essential_indices = list(dict.fromkeys(item["index"] for item in required))
    evidence_index: dict[str, dict[str, Any]] = {refs[i]: row for i, row in enumerate(controls)}
    runtime_descriptors = sorted(
        {
            json.dumps(candidate, sort_keys=True, ensure_ascii=False)
            for row in controls
            for candidate in row.get("runtime_candidates", [])
        }
    )
    runtime_refs = {serialized: f"R{i + 1:04d}" for i, serialized in enumerate(runtime_descriptors)}
    for serialized, ref in runtime_refs.items():
        evidence_index[ref] = json.loads(serialized)

    def compact(index: int) -> dict[str, Any]:
        row = controls[index]
        static, runtime = row.get("static") or {}, row.get("runtime") or {}
        role = _role(row) or runtime.get("control_type") or static.get("qt_class") or "unknown"
        runtime_candidates = row.get("runtime_candidates", [])
        candidate_refs = [
            runtime_refs[json.dumps(c, sort_keys=True, ensure_ascii=False)]
            for c in runtime_candidates
        ]
        return {
            "ref": refs[index],
            "selector": static.get("object_name"),
            "label": _human_label(static, runtime, role),
            "runtime_id": runtime.get("automation_id"),
            "role": role,
            "supported_actions": runtime.get("supported_actions", []),
            "supported_observations": runtime.get("supported_observations", []),
            "window": static.get("owning_window") or _window(runtime),
            "container": static.get("parent") or runtime.get("parent_automation_id"),
            "enabled": runtime.get("enabled"),
            "unavailable": bool(
                runtime and (not runtime.get("enabled", True) or runtime.get("is_offscreen", False))
            ),
            "status": row.get("match_status"),
            "identity_conflict": correspondence_issue(row) == "CONFLICT",
            "candidate_provenance": {"runtime_candidate_refs": candidate_refs},
            "ambiguity": {"runtime_candidate_refs": candidate_refs}
            if correspondence_issue(row) == "AMBIGUOUS"
            else None,
        }

    available = max(0, context_limit - output_budget - reserved_tokens)
    chosen: list[int] = []
    reasons: list[dict[str, Any]] = []
    essential_over_budget: list[int] = []
    for i in essential_indices:
        size = _tokens([compact(index) for index in [*chosen, i]])
        if size <= available:
            chosen.append(i)
            reasons.append({"control": refs[i], "reason": "essential_role_evidence"})
        else:
            essential_over_budget.append(i)
    chosen_set = set(chosen)
    for _score, i, reason, _ in sorted(optional, key=lambda x: (-x[0], refs[x[1]], x[2])):
        if i in chosen_set:
            continue
        size = _tokens([compact(index) for index in [*chosen, i]])
        if size <= available:
            chosen.append(i)
            chosen_set.add(i)
            reasons.append({"control": refs[i], "reason": reason})

    selected = [compact(i) for i in chosen]
    included = set(chosen)
    missing_roles = [
        {
            "role": item["role"],
            "target": item["target"],
            "candidate_ref": refs[item["index"]],
            "reason": "essential_context_budget",
        }
        for item in required
        if item["index"] not in included
    ]
    missing_roles.extend(
        {"role": item["role"], "target": item["target"], "reason": "no_compatible_candidate"}
        for item in coverage
        if not item["found"]
    )
    return {
        "context": selected,
        "evidence_index": evidence_index,
        "diagnostics": {
            "original_tokens_estimate": _tokens(controls),
            "selected_tokens_estimate": _tokens(selected),
            "available_tokens": available,
            "selected_control_count": len(selected),
            "excluded_control_count": len(controls) - len(selected),
            "reasons": reasons,
            "semantic_coverage": coverage,
            "semantic_complete": not missing_roles,
            "missing_required_evidence": missing_roles,
            "unresolved_ambiguity": any(
                correspondence_issue(controls[i]) == "AMBIGUOUS" for i in chosen
            ),
            "optional_evidence_excluded": max(
                0,
                len(controls)
                - len(essential_indices)
                - sum(i not in essential_indices for i in chosen),
            ),
            "budget_exceeded": bool(essential_over_budget),
            "insufficient_planning_context": bool(missing_roles),
        },
    }


def resolve_context_ref(selection: dict[str, Any], reference: str) -> dict[str, Any]:
    """Resolve compact refs to retained complete evidence, never to authority."""
    try:
        return cast(dict[str, Any], selection["evidence_index"][reference])
    except (KeyError, TypeError) as exc:
        raise ValueError("Unknown application context reference") from exc


def _infer_actions(requirement: str) -> list[dict[str, str]]:
    found = [
        {"action": "click", "target": match.group(1).strip()}
        for match in re.finditer(
            r"\bclick\s+(?:the\s+)?(.+?)(?=\s+and\s+(?:click|press|verify|check|observe)\b|[,.;]|$)",
            requirement,
            re.I,
        )
    ]
    found.extend(
        {"action": "click", "target": match.group(1).strip()}
        for match in re.finditer(
            r"\bwhen\s+(?:the\s+)?(.+?)\s+(?:button\s+)?is\s+clicked\b", requirement, re.I
        )
    )
    if found:
        return found
    match = re.search(
        r"\b(?:enter|type)\s+.+?\s+(?:in|into)\s+(?:the\s+)?(.+?)\s+field\b", requirement, re.I
    )
    if match:
        return [{"action": "set_text", "target": match.group(1).strip()}]
    return []


def _identity_score(target: str, row: dict[str, Any]) -> int:
    target_norm = _norm(target)
    if not target_norm:
        return 0
    static, runtime = row.get("static") or {}, row.get("runtime") or {}
    role = _role(row)
    labels = [
        _norm(value)
        for value in (
            static.get("declared_text"),
            static.get("accessible_name"),
            static.get("object_name"),
        )
        if not (
            role in _READABLE_ROLES and re.fullmatch(r"\s*[+-]?\d+(?:\.\d+)?\s*", str(value or ""))
        )
    ]
    if role not in _READABLE_ROLES:
        labels.append(_norm(runtime.get("accessible_name")))
    if target_norm in labels:
        return 100
    target_numbers = re.findall(r"\d+", target_norm)
    target_words = set(target_norm.split()) - _GENERIC
    best = 0
    for label in filter(None, labels):
        label_numbers = re.findall(r"\d+", label)
        if target_numbers and label_numbers and target_numbers != label_numbers:
            continue
        words = set(label.split())
        overlap = target_words & words
        if target_words and target_words <= words:
            best = max(best, 85)
        elif overlap:
            best = max(best, 50 + 10 * len(overlap))
        elif not target_words and words & set(target_norm.split()):
            best = max(best, 20)
    return best


def _role(row: dict[str, Any]) -> str | None:
    static, runtime = row.get("static") or {}, row.get("runtime") or {}
    role = str(static.get("qt_class") or "")
    aliases = {
        "QPushButton": "QPushButton",
        "QToolButton": "QToolButton",
        "QCommandLinkButton": "QCommandLinkButton",
        "QLineEdit": "QLineEdit",
        "QTextEdit": "QTextEdit",
        "QPlainTextEdit": "QPlainTextEdit",
        "QLabel": "QLabel",
        "QTextBrowser": "QTextBrowser",
        "ControlType.Button": "Button",
        "ControlType.Edit": "Edit",
        "ControlType.Text": "Text",
    }
    return aliases.get(role, role or runtime.get("control_type"))


def _readable(row: dict[str, Any]) -> bool:
    role = _role(row)
    runtime = row.get("runtime") or {}
    return role in _READABLE_ROLES or "text" in runtime.get("supported_observations", [])


def _output_score(row: dict[str, Any]) -> int:
    static = row.get("static") or {}
    # Never inspect runtime accessible text here: it is an observation, not identity.
    stable = " ".join(str(static.get(k) or "") for k in ("object_name", "accessible_name"))
    words = set(_norm(stable).split())
    return 20 * len(words & _OUTPUT_HINTS)


def _human_label(static: dict[str, Any], runtime: dict[str, Any], role: str) -> str:
    label = static.get("declared_text") or static.get("accessible_name")
    if role not in _READABLE_ROLES and not label:
        label = runtime.get("accessible_name")
    if (
        label is not None
        and role in _READABLE_ROLES
        and re.fullmatch(r"\s*[+-]?\d+(?:\.\d+)?\s*", str(label))
    ):
        label = None
    return (
        str(label)
        if label
        else _pretty(str(static.get("object_name") or runtime.get("automation_id") or role))
    )


def _window(runtime: dict[str, Any]) -> Any:
    return (runtime.get("window") or {}).get("automation_id")


def _norm(value: Any) -> str:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(value or ""))
    return " ".join(re.findall(r"[a-z]+|\d+", text.casefold()))


def _pretty(value: str) -> str:
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", value).replace("_", " ")


def _control_ref(index: int) -> str:
    return f"C{index + 1:04d}"


def _tokens(value: Any) -> int:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return (len(raw.encode("utf-8")) + 3) // 4
