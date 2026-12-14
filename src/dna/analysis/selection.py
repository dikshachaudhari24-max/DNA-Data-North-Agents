"""Deterministic, bounded selection of application evidence for local models."""

import json
import re
from typing import Any


def select_context(
    requirement: str,
    context: dict[str, Any],
    *,
    context_limit: int,
    output_budget: int,
    reserved_tokens: int = 512,
) -> dict[str, Any]:
    """Return compact relevant evidence and explicit budgeting diagnostics.

    Token counts use a conservative four-UTF8-bytes-per-token estimate, rounded up.
    The complete candidate set is ranked by deterministic lexical relevance; tied
    competing controls are retained together or reported as over-budget.
    """
    controls = context.get("controls", [])
    terms = {x.casefold() for x in re.findall(r"[\w.-]+", requirement) if len(x) > 1}
    scored = []
    for index, row in enumerate(controls):
        static, runtime = row.get("static") or {}, row.get("runtime") or {}
        haystack = " ".join(
            str(static.get(k, ""))
            for k in (
                "object_name",
                "declared_text",
                "accessible_name",
                "owning_window",
                "source_file",
            )
        )
        haystack += " " + " ".join(
            str(runtime.get(k, ""))
            for k in ("automation_id", "accessible_name", "control_type", "parent_automation_id")
        )
        overlaps = terms.intersection(x.casefold() for x in re.findall(r"[\w.-]+", haystack))
        if overlaps or row.get("match_status") in {"AMBIGUOUS", "INSUFFICIENT_EVIDENCE"}:
            scored.append((len(overlaps), index, sorted(overlaps)))
    scored.sort(
        key=lambda x: (-x[0], json.dumps(controls[x[1]], sort_keys=True, ensure_ascii=False))
    )
    available = max(0, context_limit - output_budget - reserved_tokens)
    original = _tokens(controls)
    chosen: list[dict[str, Any]] = []
    reasons: list[dict[str, Any]] = []
    used = 0
    for score, index, found in scored:
        row = controls[index]
        ambiguity_group = row.get("runtime_candidates", [])
        group = [row]
        if ambiguity_group:
            group = [
                r
                for r in controls
                if r.get("match_status") == "AMBIGUOUS"
                and any(c in r.get("runtime_candidates", []) for c in ambiguity_group)
            ] or [row]
        additions = [r for r in group if r not in chosen]
        size = _tokens(additions)
        if used + size > available:
            reasons.append({"control": _reference(row, index), "reason": "context_budget"})
            continue
        chosen.extend(additions)
        used += size
        reasons.extend(
            {
                "control": _reference(r, controls.index(r)),
                "reason": "matched_terms" if score else "ambiguity_preserved",
                "terms": found,
            }
            for r in additions
        )
    compact = [
        {
            "ref": _reference(row, controls.index(row)),
            "status": row.get("match_status"),
            "static": row.get("static"),
            "runtime": row.get("runtime"),
            "runtime_candidates": row.get("runtime_candidates", []),
            "uncertainty": row.get("uncertainty", []),
        }
        for row in chosen
    ]
    encoded = json.dumps(compact, ensure_ascii=False, sort_keys=True)
    return {
        "context": compact,
        "diagnostics": {
            "original_tokens_estimate": original,
            "selected_tokens_estimate": _tokens(encoded),
            "available_tokens": available,
            "selected_control_count": len(compact),
            "excluded_control_count": max(0, len(controls) - len(compact)),
            "reasons": reasons,
            "truncated": len(compact) < len(controls),
            "unresolved_ambiguity": any(r.get("match_status") == "AMBIGUOUS" for r in chosen),
            "budget_exceeded": bool(scored and not compact),
        },
    }


def _tokens(value: Any) -> int:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return (len(raw.encode("utf-8")) + 3) // 4


def _reference(row: dict[str, Any], index: int) -> str:
    return "C" + str(index + 1).zfill(4)
