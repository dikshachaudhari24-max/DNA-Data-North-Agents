"""One transient desktop graph per approved chat run."""

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from langsmith import tracing_context

from dna.analysis.desktop import digest
from dna.core.config import Settings
from dna.mcp_server.client import DNAClient
from dna.orchestration.state import AgentState
from dna.planning.desktop import DesktopBatch, resolve
from dna.requirements.documents import load_oracle
from dna.services.desktop import ADAPTERS, unsupported


def reconcile(state: AgentState, batch: DesktopBatch) -> dict[str, Any]:
    """Recompute verdicts from the input oracle after the untrusted boundary."""
    report: dict[str, Any] = dict(state.get("report", {}))
    inspection: dict[str, Any] = dict(state.get("inspection", {}))
    review = batch.review
    integrity: dict[str, Any] = {"source_before": review.source, "oracle_before": review.oracle}
    integrity["normalized_hash"] = review.normalized_hash
    rows = []
    issues = []
    status = "BLOCKED"
    try:
        integrity["source_after"] = digest(Path(state["project"]))
        requirements = load_oracle(
            Path(state["requirements"]) if state["requirements"] else None, batch.typed
        )
        integrity["oracle_after"] = requirements.fingerprint
        if (
            integrity["source_after"] != review.source
            or requirements.fingerprint != review.oracle
            or report.get("operation_status") == "INVALID"
        ):
            raise ValueError("Integrity failure")
        if state.get("error"):
            issues.append(state["error"])
            status = (
                "INVALID" if state.get("error_stage") in {"preflight", "planning"} else "BLOCKED"
            )
        else:
            items = resolve(review, requirements, inspection)
            adapter = ADAPTERS[inspection["classification"]]
            raw = report.get("requirement_results", [])
            ids = state["planned_ids"]
            uncertain = (
                report.get("operation_status") not in {"PASS", "FAIL", "BLOCKED", "UNKNOWN_OUTCOME"}
                or not isinstance(raw, list)
                or len(raw) != len(ids)
                or any(
                    not isinstance(r, dict) or r.get("requirement_id") != key
                    for key, r in zip(ids, raw, strict=False)
                )
            )
            if uncertain:
                issues.append("Batch response missing or uncertain. No action was replayed.")
            for i, key in enumerate(ids):
                item = items[key]
                expected = [a.get("expected") for a in item.assertions]
                oracle = expected[0] if len(expected) == 1 else expected or item.expected_behavior
                evidence = {} if uncertain else raw[i]
                actual = evidence.get("actual")
                note = review.blocked.get(key) or unsupported(item, adapter)
                verdict = evidence.get("status")
                reference = evidence.get("evidence_reference")
                from dna.services.observation import evaluate, oracle_digest

                binding = evidence.get("evidence_binding", {})
                if not isinstance(binding, dict):
                    binding = {}
                valid_binding = (
                    binding.get("requirement_id") == key
                    and binding.get("source") == review.source
                    and binding.get("oracle") == review.oracle
                    and binding.get("review") == review.normalized_hash
                    and binding.get("assertions") == oracle_digest(item)
                    and binding.get("pid") == batch.pid
                    and binding.get("session") == batch.session
                    and binding.get("approval") == batch.authorization()
                    and binding.get("context") == review.application_context_fingerprint
                )
                evaluated = (
                    evaluate(item, evidence.get("execution_evidence"), binding)
                    if valid_binding
                    else {
                        "status": "UNKNOWN_OUTCOME",
                        "diagnostics": ["Missing or mismatched execution evidence"],
                    }
                )
                verdict = evaluated["status"]
                if (
                    evidence.get("status") == "BLOCKED"
                    and not evidence.get("execution_evidence", {}).get("actions")
                    and not (evidence.get("resolution") or {}).get("dispatched")
                    and not (evidence.get("execution_evidence") or {}).get("dispatch_uncertain")
                ):
                    verdict = "BLOCKED"
                note = note or "; ".join(evaluated.get("diagnostics", []))
                actual = evaluated.get("actual")
                rows.append(
                    {
                        "requirement_id": key,
                        "expected": oracle,
                        "actual": actual,
                        "status": verdict,
                        "evidence_reference": reference,
                        "resolution": evidence.get("resolution"),
                        "state_management": evidence.get("state_management"),
                        "cleanup": evidence.get("cleanup"),
                        "execution_evidence": evidence.get("execution_evidence"),
                        "evidence_binding": binding,
                        "assertion_results": evaluated.get("assertion_results", []),
                        "initial": evaluated.get("initial"),
                        "state_change": evaluated.get("state_change"),
                        "stability": evaluated.get("stability"),
                        "diagnostics": [note] if note else evidence.get("diagnostics", []),
                    }
                )
            verdicts = {row["status"] for row in rows}
            uncertain = uncertain or any(
                cast(dict[str, Any], row.get("cleanup") or {}).get("attempted")
                and cast(dict[str, Any], row.get("cleanup") or {}).get("status") != "SATISFIED"
                for row in rows
            )
            status = (
                "UNKNOWN_OUTCOME"
                if uncertain or "UNKNOWN_OUTCOME" in verdicts
                else "FAIL"
                if "FAIL" in verdicts
                else "PASS"
                if verdicts == {"PASS"}
                else "BLOCKED"
            )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        rows = []
        retained_rows = report.get("requirement_results")
        for raw_row in retained_rows[:500] if isinstance(retained_rows, list) else []:
            if not isinstance(raw_row, dict):
                continue
            execution = raw_row.get("execution_evidence") or {}
            action_rows = execution.get("actions") if isinstance(execution, dict) else None
            attempted = isinstance(execution, dict) and (
                execution.get("dispatch_uncertain")
                or any(
                    isinstance(action, dict) and action.get("attempted")
                    for action in (action_rows if isinstance(action_rows, list) else [])
                )
            )
            if attempted:
                rows.append(
                    {
                        "requirement_id": raw_row.get("requirement_id"),
                        "status": "UNKNOWN_OUTCOME",
                        "actual": None,
                        "execution_evidence": execution,
                        "resolution": raw_row.get("resolution"),
                        "diagnostics": [
                            "Integrity failed after possible dispatch; "
                            "evidence retained but not accepted as a verdict."
                        ],
                    }
                )
        status = (
            "UNKNOWN_OUTCOME"
            if rows or report.get("operation_status") == "UNKNOWN_OUTCOME"
            else "INVALID"
        )
        issues = ["Source, document or reviewed plan integrity failed. No results accepted."]
    integrity.update(
        requirement_source=Path(state["requirements"]).name or "Chat",
        local_inference={
            "planner": state["planner"],
            "model_calls": review.calls,
            "analysis_calls": review.analysis_calls,
            "analysis": [outcome.public() for outcome in review.analysis],
            "total_inference_ms": review.elapsed_ms,
        },
    )
    return {
        "stage": "done",
        "status": status,
        "report": {
            "status": status,
            "requirement_results": rows,
            "functional_report": integrity,
            "diagnostics": issues,
            "qt_runtime": report.get("analysis", {}).get("qt_runtime"),
        },
    }


async def run(
    settings: Settings,
    record: dict[str, Any],
    root: Path,
    csv: Path | None,
    batch: DesktopBatch,
    publish: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    from dna.orchestration.graph import build_graph

    run_id = "agent_" + uuid4().hex
    state: AgentState = {
        "run_id": run_id,
        "project": str(root),
        "requirements": str(csv) if csv else "",
        "workspace": "",
        "planner": "auto",
        "events": [],
        "stage": "preflight",
        "status": "RUNNING",
    }
    start = time.monotonic()
    steps: list[dict[str, str]] = []
    submitted = False
    result: dict[str, Any] = {}

    def progress(item: dict[str, object]) -> None:
        publish(
            {
                **record,
                "events": [
                    *steps,
                    {
                        "stage": "execute_batch",
                        "status": "started",
                        "message": str(item["message"]),
                    },
                ],
            }
        )

    try:
        if not settings.mcp_enabled or settings.mcp_transport != "stdio":
            raise ValueError("Local MCP is disabled")
        client = DNAClient(root, csv, run_id, settings)
        client.authorize_desktop(batch.authorization(), progress)
        with tracing_context(enabled=False):
            async with asyncio.timeout(min(settings.agent_run_timeout_seconds, 150)), client:
                graph = build_graph(settings, client, batch)
                async for update in graph.astream(
                    state, config={"recursion_limit": 12}, stream_mode="updates"
                ):
                    for name, values in update.items():
                        outcome = values.get("status") or values.get("report", {}).get(
                            "operation_status"
                        )
                        failed = bool(values.get("error")) or outcome == "INVALID"
                        stage_status = "failed" if failed else "completed"
                        if outcome == "UNKNOWN_OUTCOME":
                            stage_status = "unknown"
                        steps.append(
                            {
                                "stage": name,
                                "status": stage_status,
                                "message": str(values.get("error") or outcome or name),
                            }
                        )
                        if name == "route_planning" and not failed:
                            submitted = True
                        if name == "finalize":
                            result = values["report"]
                        publish({**record, "events": list(steps)})
    except Exception as exc:
        if not result:
            result = {
                "status": "UNKNOWN_OUTCOME" if submitted else "BLOCKED",
                "diagnostics": [f"Graph interrupted ({type(exc).__name__}). No retry."],
            }
        else:
            result.setdefault("diagnostics", []).append("MCP cleanup reported a problem.")
    runtime = result.pop("qt_runtime", None)
    return {
        **record,
        **result,
        "analysis": {**record["analysis"], "qt_runtime": runtime},
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "created_at": datetime.now(UTC).isoformat(),
        "events": steps,
    }
