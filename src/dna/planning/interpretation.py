"""Validate explicit result clauses independently of the model and runtime."""

import builtins
import re
from typing import Literal

from pydantic import Field

from dna.planning.analysis import ActionHint, Finding
from dna.requirements.models import Requirement, RequirementStatus
from dna.testing.models import StrictModel
from dna.testing.test_ir import AssertionOperator


class Interpretation(StrictModel):
    oracle_validation: Literal["VALIDATED", "UNRESOLVED", "CONFLICT", "UNSUPPORTED"]
    source_evidence: str | None = None
    expected: str | int | float | None = None
    operator: str | None = None
    property: str | None = None
    provenance: Literal["structured", "description", "none"] = "none"
    reason: str = ""
    actions: list[ActionHint] = Field(default_factory=list)
    condition: str | None = None
    diagnostics: list[str] = Field(default_factory=list)

    @builtins.property
    def needs_clarification(self) -> bool:
        return self.oracle_validation in ("UNRESOLVED", "CONFLICT")


# Match complete result clauses. Do not search arbitrary numeric tokens in prose.
_NUMBER = r"[+-]?\d+(?:\.\d+)?"
_PASSIVE = re.compile(
    r"(?:value\s+)?(.+?)\s+(?:(?:should|must|shall)\s+be|is)\s+(?:displayed|shown)", re.I
)
_ACTIVE = re.compile(r"(?:[\w -]+?\s+)?(?:should|must|shall)\s+(?:display|show)\s+(.+)", re.I)
_COMPARE = re.compile(
    r"[\w -]+?\s+(?:should|must|shall)\s+be\s+(less|greater)\s+than\s+(" + _NUMBER + r")", re.I
)
_UNCHANGED = re.compile(r"[\w -]+?\s+(?:remains?|(?:must|should|shall)\s+remain)\s+unchanged", re.I)
_TRANSITION = re.compile(
    r"[\w -]+?\s+(?:(?:should|must|shall)\s+)?changes?\s+from\s+(.+?)\s+to\s+(.+)", re.I
)
_ACTION = re.compile(
    r"\b(?:enter\s+(?P<input>[^,]+?)\s+(?:in|into)\s+(?:the )?(?P<field>[^,]+?)\s+field|"
    r"click\s+(?:the )?(?P<target>[^,]+?))(?=,| and |$)",
    re.I,
)
_CLICK = re.compile(r"(?:the )?(.+?)(?: button)? is clicked", re.I)


def _literal(value: str) -> str | None:
    value = value.strip()
    if not 0 < len(value) <= 512:
        return None
    if re.fullmatch(r'"[^"]+"|\'[^\']+\'', value):
        return value[1:-1]
    if re.search(
        r"\b(and|or|either|then|unless|if|when|before|after|not|the|a|an|"
        r"some|any|correct|valid|appropriate|something|properly|input|enter|click|"
        r"button|field|label|value|message|result|number|output|should|must|shall|current|"
        r"expected|greater|less|than|between|approximately|around|about|up|at|least|most|over|under|is|was|be)\b",
        value,
        re.I,
    ):
        return None
    if re.fullmatch(_NUMBER, value) or re.fullmatch(r"[\w-]+(?: [\w-]+){0,7}", value):
        return value
    return None


def _extract(description: str) -> Interpretation:
    text = description.strip().removesuffix(".").strip()
    if len(text) > 2000 or "\n" in text or "=>" in text:
        return Interpretation(oracle_validation="UNRESOLVED", reason="Clarify the result clause.")
    clause = text
    condition = None
    prefix = ""
    when = re.fullmatch(r"when ([^,]+),\s*(.+)", text, re.I)
    if when:
        condition, clause = when.groups()
    elif re.search(r"\s+when\s+", text, re.I):
        clause, condition = re.split(r"\s+when\s+", text, maxsplit=1, flags=re.I)
    verify = re.fullmatch(r"(?:(.*?)\s+and\s+)?verify that (.+)", clause, re.I)
    if verify:
        prefix, clause = verify.groups()
    actions = []
    for m in _ACTION.finditer(prefix or ""):
        if m["field"]:
            actions.append(
                ActionHint(action="set_text", target=m["field"][:160], value=m["input"][:512])
            )
        else:
            actions.append(ActionHint(action="click", value=None, target=m["target"][:160]))
    if condition and (click := _CLICK.fullmatch(condition)):
        actions.append(ActionHint(action="click", value=None, target=click[1][:160]))
    base = Interpretation(
        oracle_validation="UNRESOLVED",
        actions=actions,
        condition=condition,
        reason="Clarify the missing or ambiguous expected result.",
    )
    if re.search(
        r"\b(?:if|unless|otherwise|before|after|provided|not|either|or|and|while)\b", clause, re.I
    ):
        return base
    if condition and re.search(
        r"\b(?:or|otherwise|unless|should|must|shall|displayed)\b", condition, re.I
    ):
        return base
    evidence = dict(source_evidence=clause, provenance="description")
    if comparison := _COMPARE.fullmatch(clause):
        number = comparison[2]
        operator = (
            AssertionOperator.LESS_THAN
            if comparison[1].lower() == "less"
            else AssertionOperator.GREATER_THAN
        )
        if len(number) > 40:
            return base
        return base.model_copy(
            update={
                **evidence,
                "oracle_validation": "UNSUPPORTED",
                "expected": float(number) if "." in number else int(number),
                "operator": operator.value,
                "property": "value",
                "reason": "Desktop execution requires numeric comparison support.",
            }
        )
    if _UNCHANGED.fullmatch(clause) or _TRANSITION.fullmatch(clause):
        relation = "unchanged" if _UNCHANGED.fullmatch(clause) else "transition"
        return base.model_copy(
            update={
                **evidence,
                "oracle_validation": "UNSUPPORTED",
                "operator": relation,
                "property": "state",
                "reason": f"Requires {relation} verification with before and after observations.",
            }
        )
    match = _ACTIVE.fullmatch(clause) or _PASSIVE.fullmatch(clause)
    if not match or not (value := _literal(match[1])):
        return base
    return base.model_copy(
        update={
            **evidence,
            "oracle_validation": "VALIDATED",
            "expected": value,
            "operator": AssertionOperator.EQUALS.value,
            "property": "text",
            "reason": "",
        }
    )


def interpret(item: Requirement, finding: Finding | None) -> Interpretation:
    result = _extract(item.description)
    notes = []
    if finding and (
        finding.expected is not None or finding.evidence or finding.operator or finding.property
    ):
        if not finding.evidence or finding.evidence not in item.description:
            notes.append("Qwen evidence is missing or absent from the original description.")
        elif (
            not result.source_evidence
            or result.source_evidence not in finding.evidence
            or (finding.expected is not None and finding.expected != str(result.expected))
            or (finding.operator and finding.operator != result.operator)
            or (finding.property and finding.property != result.property)
        ):
            notes.append(
                "Qwen interpretation does not match the independently verified result clause."
            )
    result = result.model_copy(update={"diagnostics": notes})
    checks = item.assertions
    values = [c.get("expected") for c in checks]
    if not checks and item.expected_behavior is None and not item.test_cases:
        return result
    explicit: str | int | float | None = item.expected_behavior
    if explicit is None and len(values) == 1 and isinstance(values[0], (str, int, float)):
        explicit = values[0]
    op = checks[0].get("operator") if len(checks) == 1 else None
    prop = checks[0].get("property") if len(checks) == 1 else None
    conflict = (
        item.expected_behavior is not None and bool(checks) and values != [item.expected_behavior]
    )
    if result.source_evidence and (explicit is not None or values):
        conflict = conflict or (
            result.expected != explicit
            or (bool(op) and result.operator != op)
            or (bool(prop) and result.property != prop)
        )
    if conflict:
        return result.model_copy(
            update={
                "oracle_validation": "CONFLICT",
                "reason": "Conflicting expectations. Clarify the source input.",
            }
        )
    if explicit is None and not any(v is not None for v in values):
        return result.model_copy(
            update={
                "oracle_validation": "UNRESOLVED",
                "reason": "Clarify the incomplete structured expectation.",
            }
        )
    return result.model_copy(
        update={
            "oracle_validation": "VALIDATED",
            "provenance": "structured",
            "expected": explicit,
            "operator": op,
            "property": prop,
            "reason": "",
            "source_evidence": result.source_evidence or "Structured expected value or assertion",
        }
    )


def normalize(item: Requirement, decision: Interpretation) -> Requirement:
    """Restore the exact reviewed assertion without running inference or extraction."""
    if decision.oracle_validation != "VALIDATED":
        return item.model_copy(
            update={
                "diagnostics": (*item.diagnostics, decision.reason),
                "status": RequirementStatus.UNSUPPORTED
                if decision.oracle_validation == "UNSUPPORTED"
                else RequirementStatus.UNRESOLVED,
            }
        )
    if decision.provenance != "description":
        return item
    if item.assertions or item.expected_behavior is not None or item.test_cases:
        raise ValueError("Cannot replace a structured oracle")
    return item.model_copy(
        update={
            "expected_behavior": decision.expected,
            "oracle_provenance": "description",
            "assertions": (
                {
                    "target": "",
                    "property": decision.property,
                    "operator": decision.operator,
                    "expected": decision.expected,
                },
            ),
        }
    )
