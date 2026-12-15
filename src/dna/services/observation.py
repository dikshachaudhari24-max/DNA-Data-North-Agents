"""Independent, evidence-bound desktop assertion evaluation."""

import hashlib
import json
import math
import re
from typing import Any

from dna.requirements.models import Requirement


def oracle_digest(item: Requirement) -> str:
    value: Any = list(item.assertions)
    if item.state_policy:
        value = {"assertions": value, "state_policy": item.state_policy.model_dump()}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def evaluate(item: Requirement, evidence: Any, binding: dict[str, Any]) -> dict[str, Any]:
    """Fail closed. Invocation return is not proof of an action's causal effect."""
    result: dict[str, Any] = {
        "status": "UNKNOWN_OUTCOME",
        "actual": None,
        "assertion_results": [],
        "diagnostics": [],
        "stability": "INCOMPLETE",
        "state_change": ["COULD_NOT_COMPARE"] * len(item.assertions),
    }
    try:
        if not isinstance(evidence, dict) or evidence.get("binding") != binding:
            raise ValueError("Evidence binding is missing or changed")
        if (
            binding.get("assertions") != oracle_digest(item)
            or binding.get("requirement_id") != item.requirement_id
        ):
            raise ValueError("Independent oracle or requirement changed")
        if item.state_policy and item.state_policy.conditions:
            from dna.services.state import StateSnapshot, compatibility

            baseline = StateSnapshot.model_validate(evidence.get("state_baseline"))
            if any(
                baseline.identity.get(k) != binding.get(k)
                for k in ("pid", "path", "stamp", "handle")
            ):
                raise ValueError("Precondition baseline identity mismatch")
            if (
                compatibility(baseline, item.state_policy.conditions, baseline.identity)
                != "SATISFIED"
            ):
                raise ValueError("Required state was not verified before dispatch")
        actions = evidence["actions"]
        samples = evidence["samples"]
        if (
            not isinstance(actions, list)
            or len(actions) > 8
            or not isinstance(samples, list)
            or len(samples) > 13
        ):
            raise ValueError("Malformed evidence bounds")
        if len(actions) != len(item.instructions):
            raise ValueError("Incomplete action sequence; do not replay")
        previous_end = -1.0
        for index, (action, step) in enumerate(zip(actions, item.instructions, strict=True)):
            if (
                action.get("index") != index
                or action.get("target") != step["target"]
                or action.get("operation") != step["action"]
                or action.get("attempted") is not True
                or action.get("returned") is not True
                or action.get("validated") is not True
            ):
                raise ValueError("Action completion is uncertain; do not replay")
            if any(
                type(action[k]) not in (int, float) or not math.isfinite(action[k])
                for k in ("start_ms", "end_ms")
            ):
                raise ValueError("Malformed action timing")
            if not previous_end <= action["start_ms"] <= action["end_ms"]:
                raise ValueError("Invalid action ordering")
            previous_end = action["end_ms"]
            if step["action"] == "set_text" and action.get("input_value") != step.get("value"):
                raise ValueError("Dispatched input differs from the approved input")
            native = action["runtime"]
            if (
                native.get("process_id") != binding["pid"]
                or native.get("window_handle") != binding["handle"]
                or not native.get("runtime_id")
                or not native.get("automation_id")
            ):
                raise ValueError("Action target identity mismatch")
        if len(samples) < 4 or samples[0].get("phase") != "initial":
            raise ValueError("Initial or stable final observation is missing")
        targets = [a["target"] for a in item.assertions]
        last_time = -1.0
        identities = None
        for index, sample in enumerate(samples):
            if sample.get("phase") != ("initial" if index == 0 else "final"):
                raise ValueError("Invalid observation phase")
            if type(sample["at_ms"]) not in (int, float) or not math.isfinite(sample["at_ms"]):
                raise ValueError("Malformed observation timing")
            if not last_time <= sample["at_ms"] <= 8000:
                raise ValueError("Invalid observation ordering")
            last_time = sample["at_ms"]
            values = sample["values"]
            if len(values) != len(targets) or sample.get("read_success") is not True:
                result["stability"] = "UNAVAILABLE"
                result["state_change"] = ["UNAVAILABLE"] * len(targets)
                raise ValueError("Required observation is unavailable")
            current = []
            for value, target in zip(values, targets, strict=True):
                if (
                    value["target"] != target
                    or value["property"] != "text"
                    or not isinstance(value["value"], str)
                    or len(value["value"]) > 512
                    or value["process_id"] != binding["pid"]
                    or value["window_handle"] != binding["handle"]
                    or not value["runtime_id"]
                    or not value["automation_id"]
                ):
                    raise ValueError("Observation target identity mismatch")
                current.append((value["runtime_id"], value["automation_id"]))
            if identities is not None and current != identities:
                raise ValueError("Observation target was replaced")
            identities = current
        if samples[0]["at_ms"] > actions[0]["start_ms"] or samples[1]["at_ms"] < previous_end:
            raise ValueError("Observation does not bracket approved actions")
        final = [v["value"] for v in samples[-1]["values"]]
        initial = [v["value"] for v in samples[0]["values"]]
        stable = all([v["value"] for v in s["values"]] == final for s in samples[-3:])
        if not stable or samples[-1]["at_ms"] - samples[-3]["at_ms"] < 300:
            result["stability"] = "UNSTABLE"
            result["state_change"] = ["UNSTABLE"] * len(targets)
            raise ValueError("Observation is unstable or deadline expired")
        if evidence.get("outcome") != "OBSERVED":
            raise ValueError("Native observation did not complete")
        result.update(
            actual=final[0] if len(final) == 1 else final,
            initial=initial,
            stability="STABLE",
            state_change=[
                "CHANGED" if a != b else "UNCHANGED" for a, b in zip(initial, final, strict=True)
            ],
        )
        # Action-dependent prose requires a distinguishable post-action effect.
        # Explicit structured final-state checks without such prose allow unchanged state.
        effect_required = bool(re.search(r"\bwhen\b|\bafter\b", item.description, re.I))
        if item.state_policy:
            semantics = item.state_policy.semantics
            if semantics in {"FINAL_STATE", "IDEMPOTENT_OPERATION"}:
                effect_required = False
            elif semantics in {"ACTION_EFFECT", "REQUIRED_TRANSITION"}:
                effect_required = True
                if semantics == "REQUIRED_TRANSITION" and not item.state_policy.conditions:
                    raise ValueError("Required transition needs an explicit verified baseline")
        for i, (assertion, actual) in enumerate(zip(item.assertions, final, strict=True)):
            if assertion.get("operator") != "equals" or assertion.get("property") != "text":
                raise ValueError("Unsupported assertion semantics")
            verdict = "PASS" if actual == assertion["expected"] else "FAIL"
            if effect_required and initial[i] == actual:
                verdict = "UNKNOWN_OUTCOME"
            result["assertion_results"].append(
                {
                    **assertion,
                    "observed": actual,
                    "initial": initial[i],
                    "status": verdict,
                    "provenance": "authorized_native_uia",
                }
            )
        verdicts = {a["status"] for a in result["assertion_results"]}
        result["status"] = (
            "UNKNOWN_OUTCOME"
            if "UNKNOWN_OUTCOME" in verdicts
            else "FAIL"
            if "FAIL" in verdicts
            else "PASS"
        )
        if result["status"] == "UNKNOWN_OUTCOME":
            result["diagnostics"] = [
                "Unchanged state does not establish the required action effect; "
                "controlled initial state is needed."
            ]
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as exc:
        result["diagnostics"] = [
            str(exc) if isinstance(exc, ValueError) else "Malformed or incomplete native evidence"
        ]
    return result
