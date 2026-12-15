"""Transient, reviewable desktop proposals. The model has no assertion or verdict fields."""

import hashlib
import json
import time
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from dna.core.config import Settings
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelRequest
from dna.planning import references as refs
from dna.planning.analysis import Outcome, analyze
from dna.planning.interpretation import Interpretation, interpret, normalize
from dna.requirements.loader import RequirementSet
from dna.requirements.models import Requirement, RequirementStatus
from dna.services.desktop import ADAPTERS, unsupported
from dna.testing.models import StrictModel


class Step(StrictModel):
    action: Literal["click", "set_text"]
    target: str = Field(min_length=1, max_length=101)
    value: str | None = Field(default=None, max_length=512)


class Proposal(StrictModel):
    steps: list[Step] = Field(min_length=1, max_length=8)
    output: str = Field(min_length=1, max_length=101)
    outputs: list[str] = Field(default_factory=list, max_length=8)
    reference_plan: refs.ReferencePlan | None = None
    binding: str | None = None


def _content_hash(requirements: RequirementSet) -> str:
    rows = [
        row.model_dump(mode="json", exclude={"source_file"}) for row in requirements.requirements
    ]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode()).hexdigest()


class Review(StrictModel):
    state_strategies: dict[str, str] = Field(default_factory=dict)
    state_diagnostics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    reference_scope: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    analysis: list[Outcome] = Field(default_factory=list, max_length=500)
    analysis_calls: int = Field(default=0, ge=0, le=10)
    interpretations: list[Interpretation]
    normalized_hash: str
    content_hash: str
    source: str = Field(pattern=r"^[0-9a-f]{64}$")
    oracle: str = Field(pattern=r"^[0-9a-f]{64}$")
    proposals: dict[str, Proposal] = Field(default_factory=dict, max_length=10)
    blocked: dict[str, str] = Field(default_factory=dict)
    context_diagnostics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    proposal_diagnostics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    application_context_fingerprint: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    context_process_id: int | None = Field(None, strict=True, gt=0, le=2147483647)
    calls: int = Field(default=0, ge=0, le=10)
    elapsed_ms: float = Field(default=0, ge=0)


class DesktopBatch(StrictModel):
    state_confirmed: bool = False
    typed: str | None = Field(None, min_length=1, max_length=8000)
    review: Review
    pid: int = Field(strict=True, gt=0, le=2147483647)
    selected: list[str]
    session: str = Field(pattern=r"^dashboard_[a-f0-9]{32}$")
    trusted: Literal[True]
    confirmed: Literal[True]

    def authorization(self) -> str:
        data = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()


_ROLES = {
    "click": {"QPushButton", "QToolButton", "Button", "ToolButton", "RoundButton"},
    "set_text": {"QLineEdit", "QPlainTextEdit", "QTextEdit", "TextField", "TextArea", "TextEdit"},
}
_OUTPUT = _ROLES["set_text"] | {"QLabel", "Label", "Text"}


def can_apply_missing_steps(item: Requirement) -> bool:
    if (
        item.instructions
        or item.status != RequirementStatus.INCOMPLETE
        or item.diagnostics
        or not item.description
        or item.dependencies
        or item.preconditions
        or item.test_cases
        or not 1 <= len(item.assertions) <= 8
    ):
        return False
    return all(
        assertion.get("property") == "text"
        and assertion.get("operator") == "equals"
        and isinstance(assertion.get("expected"), str)
        and bool(assertion["expected"].strip())
        and not any(
            v is not None
            for k, v in assertion.items()
            if k not in {"target", "property", "operator", "expected"}
        )
        for assertion in item.assertions
    )


def apply_proposal(item: Requirement, proposal: Proposal, facts: dict[str, Any]) -> Requirement:
    if not can_apply_missing_steps(item):
        raise ValueError("An independent, unambiguous text expectation is required")
    adapter = ADAPTERS.get(facts.get("classification", ""))
    if not adapter or not facts["supported"]:
        raise ValueError("Unsupported runtime")
    controls = facts["selectors"]
    for step in proposal.steps:
        if (
            step.action not in adapter.actions
            or controls.get(step.target) not in _ROLES[step.action]
        ):
            raise ValueError("Unverified action or target")
        if step.action == "set_text" and (not step.value or step.value not in item.description):
            raise ValueError("Input was not supplied by the requirement")
    outputs = proposal.outputs or [proposal.output]
    if len(outputs) != len(item.assertions) or any(
        controls.get(output) not in _OUTPUT or (check.get("target") and check["target"] != output)
        for output, check in zip(outputs, item.assertions, strict=True)
    ):
        raise ValueError("Output is unavailable or conflicts with requirements")
    result = item.model_copy(
        update={
            "instructions": tuple(step.model_dump(exclude_none=True) for step in proposal.steps),
            "assertions": tuple(
                {
                    "target": output,
                    "property": "text",
                    "operator": "equals",
                    "expected": check["expected"],
                }
                for output, check in zip(outputs, item.assertions, strict=True)
            ),
            "status": RequirementStatus.EXECUTABLE,
        }
    )
    if unsupported(result, adapter):
        raise ValueError("Unsupported action or assertion")
    return result


def propose(
    requirements: RequirementSet,
    facts: dict[str, Any],
    settings: Settings,
    ready: bool | None = None,
    prompt: str = "",
    gateway: ModelGateway | None = None,
    *,
    allow_proposals: bool = True,
) -> Review:
    proposed: dict[str, Proposal] = {}
    reference_scope = uuid4().hex
    blocked: dict[str, str] = {}
    context_diagnostics: dict[str, dict[str, Any]] = {}
    proposal_diagnostics: dict[str, dict[str, Any]] = {}
    gateway = gateway or ModelGateway(settings)
    coverage, analysis_calls, analysis_ms = analyze(
        requirements.requirements,
        settings,
        gateway,
        ready,
        facts.get("application_context"),
    )
    calls = 0
    elapsed = 0.0
    decisions = [
        interpret(row, o.finding)
        for row, o in zip(requirements.requirements, coverage, strict=True)
    ]
    normalized = [
        normalize(row, d) for row, d in zip(requirements.requirements, decisions, strict=True)
    ]
    for item, outcome, decision in zip(normalized, coverage, decisions, strict=True):
        if decision.reason:
            blocked[item.requirement_id] = decision.reason
            continue
        if not can_apply_missing_steps(item):
            continue
        key = item.requirement_id
        if not outcome.finding:
            blocked[key] = outcome.diagnostics[0]
            continue
        if not allow_proposals:
            blocked[key] = (
                "Structured steps needed. Verify the configured local model and request proposals."
            )
            continue
        if not facts.get("supported") or not facts.get("selectors"):
            blocked[key] = "No supported control evidence for a proposal."
            continue
        if (
            gateway.calls_made >= settings.llm_max_calls_per_batch
            or calls >= settings.llm_max_calls_per_batch
            or elapsed >= 59000
        ):
            blocked[key] = "Local planning budget exhausted."
            continue
        actions = [action.model_dump(exclude_none=True) for action in decision.actions]
        selection = refs.select(item, facts, actions)
        controls = refs.catalog(selection)
        schema = refs.response_schema(selection)
        context = json.dumps(
            {
                "description": item.description[:1000],
                "instruction": prompt[:500],
                "controls": controls,
                "actions": actions,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        budget = refs.request_budget(
            context, schema, settings.llm_max_output_tokens, settings.llm_context_length
        )
        context_diagnostics[key] = {
            **selection["diagnostics"],
            **budget,
            "selected_context": controls,
            "response_schema": schema,
            "available_tokens": settings.llm_context_length - settings.llm_max_output_tokens,
            "selected_tokens_estimate": (len(json.dumps(controls).encode()) + 3) // 4,
        }

        def reject(code: str, detail: str, key: str = key) -> None:
            blocked[key] = detail
            proposal_diagnostics[key] = {
                "planning_status": code,
                "validation": "rejected",
                "diagnostic": detail,
                "runtime_readiness": "NOT_READY",
                "execution_ready": False,
            }

        if budget["budget_exceeded"]:
            reject(
                "BUDGET_LIMITATION",
                "Complete reference request exceeds the configured model budget.",
            )
            continue
        coverage_roles = selection["diagnostics"]["semantic_coverage"]
        if not any(c["role"].startswith("action:") for c in coverage_roles):
            reject(
                "UNSUPPORTED_REQUIREMENT",
                "Current adapter requires independently identified actions.",
            )
            continue
        if selection["diagnostics"]["insufficient_planning_context"]:
            reject("INSUFFICIENT_EVIDENCE", "Required action or observation evidence is missing.")
            continue
        if selection["diagnostics"]["unresolved_ambiguity"] or any(
            len(c["candidate_refs"]) > 1 for c in coverage_roles
        ):
            reject(
                "AMBIGUOUS_CONTROL",
                "Multiple controls satisfy a required role; clarify the target.",
            )
            continue
        request = ModelRequest(
            task="desktop_steps",
            prompt_version="desktop-3-reference-plan",
            system_prompt=refs.SYSTEM,
            user_context=context,
            output_schema=schema,
            context_budget=settings.llm_context_length,
            output_budget=settings.llm_max_output_tokens,
            timeout_seconds=min(settings.llm_timeout_seconds, 30, 60 - elapsed / 1000),
        )
        started = time.monotonic()
        calls += 1
        generated = None
        try:
            response, generated = gateway.generate(request, refs.ReferencePlan)
            if response.model != settings.llm_model or response.provider != "ollama":
                raise ValueError("Unexpected model")
            identity = refs.binding(
                item, facts, requirements.fingerprint, selection, reference_scope
            )
            compiled, readiness = refs.compile_plan(
                generated,
                item,
                facts,
                selection,
                actions,
                expected_binding=identity,
                oracle=requirements.fingerprint,
                review_scope=reference_scope,
            )
            proposal = Proposal(**compiled, reference_plan=generated, binding=identity)
            resolved = apply_proposal(item, proposal, facts)
            proposed[key] = proposal
            proposal_diagnostics[key] = {
                "request_id": request.request_id,
                "model": response.model,
                "parsed_response": generated.model_dump(mode="json"),
                "validation": "accepted",
                "planning_status": "VALID_PLAN",
                "runtime_readiness": readiness,
                "execution_ready": False,
                "binding": identity,
                "compiled_plan": compiled,
                "independent_assertions": list(resolved.assertions),
            }
        except Exception as exc:
            code = exc.code if isinstance(exc, refs.PlanningError) else "INVALID_MODEL_RESPONSE"
            detail = (
                str(exc)
                if isinstance(exc, refs.PlanningError)
                else "Qwen response failed independent plan validation."
            )
            reject(code, detail)
            proposal_diagnostics[key].update(
                {
                    "request_id": request.request_id,
                    "model": settings.llm_model,
                    "parsed_response": generated.model_dump(mode="json") if generated else None,
                }
            )
        finally:
            elapsed += (time.monotonic() - started) * 1000
    for item, decision in zip(normalized, decisions, strict=True):
        key = item.requirement_id
        if key not in proposal_diagnostics:
            proposal_diagnostics[key] = {
                "planning_status": "NEEDS_CLARIFICATION"
                if decision.needs_clarification
                else "UNSUPPORTED_REQUIREMENT"
                if key in blocked
                else "EXPLICIT_PLAN"
                if item.instructions
                else "UNSUPPORTED_REQUIREMENT",
                "diagnostic": blocked.get(key, ""),
                "execution_ready": False,
                "runtime_readiness": "NOT_READY",
            }
    state_strategies = {}
    state_diagnostics = {}
    for item in normalized:
        if item.state_policy:
            from dna.services.state import propose_strategy

            if len(item.state_policy.strategies) > 1 and (
                not ready or gateway.calls_made >= settings.llm_max_calls_per_batch
            ):
                state_diagnostics[item.requirement_id] = {
                    "status": "MANUAL_INTERVENTION_REQUIRED",
                    "calls": 0,
                }
                continue
            observed_state = None
            runtime_identity = facts.get("application_context", {}).get("runtime_identity")
            if runtime_identity:
                from dna.services.desktop import _bridge
                from dna.services.state import inspect_state

                try:
                    observed_state = inspect_state(
                        facts,
                        {
                            k: runtime_identity[k]
                            for k in ("pid", "path", "stamp", "handle", "module", "major")
                        },
                        item.state_policy.conditions,
                        _bridge,
                    ).model_dump()
                except (ValueError, OSError, KeyError):
                    pass
            selected, diagnostic = propose_strategy(
                item.state_policy, settings, gateway, observed_state
            )
            diagnostic["state_snapshot"] = observed_state
            state_diagnostics[item.requirement_id] = diagnostic
            calls += diagnostic.get("calls", 0)
            if selected:
                state_strategies[item.requirement_id] = selected
    return Review(
        state_strategies=state_strategies,
        state_diagnostics=state_diagnostics,
        reference_scope=reference_scope,
        source=facts.get("source_fingerprint", "0" * 64),
        analysis=coverage,
        analysis_calls=analysis_calls,
        oracle=requirements.fingerprint,
        content_hash=_content_hash(requirements),
        interpretations=decisions,
        normalized_hash=_identity(decisions, normalized, proposed),
        proposals=proposed,
        blocked=blocked,
        context_diagnostics=context_diagnostics,
        proposal_diagnostics=proposal_diagnostics,
        application_context_fingerprint=(
            facts.get("application_context", {}).get("fingerprint")
            if facts.get("application_context")
            else None
        ),
        context_process_id=facts.get("context_process_id"),
        calls=calls + analysis_calls,
        elapsed_ms=round(elapsed + analysis_ms, 2),
    )


def _identity(
    decisions: list[Interpretation], items: list[Requirement], plans: dict[str, Proposal]
) -> str:
    payload = [
        [d.model_dump(mode="json") for d in decisions],
        [item.model_dump(mode="json", exclude={"source_file"}) for item in items],
        {k: v.model_dump(mode="json") for k, v in plans.items()},
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()


def reviewed_rows(review: Review, requirements: RequirementSet) -> list[Requirement]:
    if review.oracle != requirements.fingerprint or review.content_hash != _content_hash(
        requirements
    ):
        raise ValueError("Requirement input changed")
    items = [
        normalize(r, d)
        for r, d in zip(requirements.requirements, review.interpretations, strict=True)
    ]
    if _identity(review.interpretations, items, review.proposals) != review.normalized_hash:
        raise ValueError("Reviewed oracle or plan changed")
    return items


def resolve(
    review: Review, requirements: RequirementSet, facts: dict[str, Any]
) -> dict[str, Requirement]:
    if (
        not facts["supported"]
        or review.source != facts["source_fingerprint"]
        or review.oracle != requirements.fingerprint
        or requirements.diagnostics
    ):
        raise ValueError("Project or oracle changed")
    if review.application_context_fingerprint and (
        not facts.get("application_context")
        or review.application_context_fingerprint != facts["application_context"].get("fingerprint")
    ):
        raise ValueError("Application context changed since review")
    items = {item.requirement_id: item for item in reviewed_rows(review, requirements)}
    if len(items) != len(requirements.requirements) or not items:
        raise ValueError("Unique nonempty requirements required")
    for key, proposal in review.proposals.items():
        if proposal.reference_plan is not None:
            decision = next(
                d
                for r, d in zip(requirements.requirements, review.interpretations, strict=True)
                if r.requirement_id == key
            )
            actions = [a.model_dump(exclude_none=True) for a in decision.actions]
            selection = refs.select(items[key], facts, actions)
            compiled, _ = refs.compile_plan(
                proposal.reference_plan,
                items[key],
                facts,
                selection,
                actions,
                expected_binding=proposal.binding or "",
                oracle=review.oracle,
                review_scope=review.reference_scope,
            )
            if (
                compiled["steps"] != [s.model_dump(exclude_none=True) for s in proposal.steps]
                or compiled["outputs"] != proposal.outputs
            ):
                raise ValueError("Compiled reference plan changed")
        items[key] = apply_proposal(items[key], proposal, facts)
    return items
