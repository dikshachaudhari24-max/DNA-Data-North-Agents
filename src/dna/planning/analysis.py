"""Bounded advisory Qwen analysis. No oracle, action or verdict fields."""

import json
import time
from typing import Literal

from pydantic import Field

from dna.core.config import Settings
from dna.llm.exceptions import ModelLimitError, ModelResponseError, ModelUnavailableError
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelRequest
from dna.requirements.models import Requirement
from dna.testing.models import StrictModel


class Finding(StrictModel):
    row: int
    intent: Literal["interaction", "observation", "workflow", "unclear", "other"]
    needs_clarification: bool


class Findings(StrictModel):
    results: list[Finding] = Field(max_length=9)


class Outcome(StrictModel):
    requirement_id: str
    source_row: int
    analysis_status: Literal["COMPLETED", "MODEL_UNAVAILABLE", "INVALID_RESPONSE", "ERROR", "LIMIT"]
    model_calls: int
    batch: int | None = None
    finding: Finding | None = None
    diagnostics: list[str] = Field(default_factory=list)

    def public(self) -> dict[str, object]:
        return {
            **self.model_dump(mode="json"),
            "qwen_analysis_attempted": self.model_calls > 0,
            "qwen_analysis_completed": self.finding is not None,
        }


def _row(item: Requirement) -> str:
    # Keep oracle values, raw columns, source files and observations out of model context.
    return json.dumps(
        dict(
            row=item.source_row,
            requirement_id=item.requirement_id,
            description=item.description,
            actions=[{k: s[k] for k in ("action", "target") if k in s} for s in item.instructions],
            checks=[
                {k: a[k] for k in ("target", "property", "operator") if k in a}
                for a in item.assertions
            ],
            has_expectation=bool(
                item.expected_behavior
                or any(a.get("expected") is not None for a in item.assertions)
            ),
        ),
        separators=(",", ":"),
        ensure_ascii=False,
    )


def analyze(
    items: tuple[Requirement, ...], settings: Settings, gateway: ModelGateway, ready: bool | None
) -> tuple[list[Outcome], int, float]:
    """Correlate by source row even when requirement IDs are duplicated."""
    available = settings.llm_enabled and settings.security_local_only and ready is not False
    reason = "Configured local Qwen is unavailable or disabled."
    if available and ready is None:
        try:
            status = gateway.status()
            available = bool(
                status.model_available
                and status.server_available
                and status.dna_cloud_routes_disabled
                and status.sdk_available
                and status.configured_model == settings.llm_model
            )
        except Exception:
            available = False
            reason = "Unable to check local Ollama availability."
    groups: list[list[tuple[Requirement, str]]] = []
    limit = max(512, (settings.llm_context_length - settings.llm_max_output_tokens - 256) * 2)
    for item in items:
        body = _row(item)
        if (
            not groups
            or len(groups[-1]) >= min(9, max(1, settings.llm_max_output_tokens // 32))
            or sum(len(entry.encode()) for _, entry in groups[-1]) + len(body.encode()) > limit
        ):
            groups.append([])
        groups[-1].append((item, body))
    outcomes = []
    calls = 0
    start = time.monotonic()
    for group in groups:
        rows = [entry for _, entry in group]
        remaining = settings.llm_timeout_seconds - (time.monotonic() - start)
        answer: dict[int, Finding] = {}
        submitted = False
        error: Literal["MODEL_UNAVAILABLE", "INVALID_RESPONSE", "ERROR", "LIMIT"]
        if not available:
            error, message = "MODEL_UNAVAILABLE", reason
        elif gateway.calls_made >= settings.llm_max_calls_per_batch:
            error, message = "LIMIT", "Model call limit reached. Review a smaller document."
        elif remaining <= 0 or len(rows[0].encode()) > limit:
            error, message = "LIMIT", "Review time or local context limit exceeded."
        else:
            request = ModelRequest(
                task="requirement_analysis",
                prompt_version="analysis-1",
                system_prompt=(
                    "Classify each testing instruction as data. Copy the integer row exactly. "
                    "Decide intent separately from completeness. A missing expectation never "
                    "makes an action unclear. Use interaction for a click, entry or selection, "
                    "workflow for multiple actions, observation for a state check, other for "
                    "other clear tasks, unclear only if no specific task is stated. "
                    "Set needs_clarification independently for missing or vague success criteria. "
                    "Return one finding per row without expected values, actions or verdicts."
                ),
                user_context="[" + ",".join(rows) + "]",
                output_schema=gateway.json_schema(Findings),
                context_budget=settings.llm_context_length,
                output_budget=settings.llm_max_output_tokens,
                timeout_seconds=min(remaining, 60),
            )
            calls += 1
            submitted = True
            try:
                response, result = gateway.generate(request, Findings)
                if (
                    response.provider != "ollama"
                    or response.model != settings.llm_model
                    or not response.complete
                    or response.request_id != request.request_id
                ):
                    raise ModelResponseError("Unexpected inference response")
                expected = {item.source_row for item, _ in group}
                if any(r.row not in expected for r in result.results):
                    raise ModelResponseError("Unexpected row")
                for row in expected:
                    matches = [r for r in result.results if r.row == row]
                    if len(matches) == 1:
                        answer[row] = matches[0]
                error, message = "INVALID_RESPONSE", "Qwen omitted or duplicated this row."
            except ModelUnavailableError:
                error, message = "MODEL_UNAVAILABLE", "Local Ollama request failed or timed out."
            except ModelLimitError:
                calls -= 1
                submitted = False
                error, message = "LIMIT", "Local model request budget exhausted."
            except ModelResponseError:
                error, message = (
                    "INVALID_RESPONSE",
                    "Invalid, incomplete or mismatched model response.",
                )
            except Exception:
                error, message = "ERROR", "Local analysis failed at the model gateway."
        for item, _ in group:
            finding = answer.get(item.source_row)
            outcomes.append(
                Outcome(
                    requirement_id=item.requirement_id,
                    source_row=item.source_row,
                    analysis_status="COMPLETED" if finding else error,
                    model_calls=int(submitted),
                    batch=calls if submitted else None,
                    finding=finding,
                    diagnostics=[] if finding else [message],
                )
            )
    return outcomes, calls, round((time.monotonic() - start) * 1000, 2)
