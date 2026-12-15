"""Synthetic native evidence for deterministic adapter tests; never production data."""


def native_evidence(request, values, initial=None):
    initial = initial if initial is not None else ["initial"] * len(values)
    actions = [
        {
            "index": i,
            "target": s["target"],
            "operation": s["action"],
            "input_value": s.get("value"),
            "attempted": True,
            "returned": True,
            "validated": True,
            "runtime": {
                "process_id": request["pid"],
                "window_handle": request.get("handle"),
                "runtime_id": s["target"],
                "automation_id": s["target"],
            },
            "start_ms": 10 + i,
            "end_ms": 11 + i,
        }
        for i, s in enumerate(request["steps"])
    ]
    samples = []
    for phase, at, observed in [
        ("initial", 0, initial),
        ("final", 150, values),
        ("final", 300, values),
        ("final", 450, values),
    ]:
        samples.append(
            {
                "phase": phase,
                "at_ms": at,
                "read_success": True,
                "values": [
                    {
                        "target": target,
                        "property": "text",
                        "value": value,
                        "runtime_id": target,
                        "automation_id": target,
                        "process_id": request["pid"],
                        "window_handle": request.get("handle"),
                    }
                    for target, value in zip(request["outputs"], observed, strict=False)
                ],
            }
        )
    return {
        "execution_evidence": {
            "binding": request["evidenceBinding"],
            "actions": actions,
            "samples": samples,
            "outcome": "OBSERVED",
        },
        "resolution": {"dispatched": True, "dispatch_count": len(actions)},
        "observation": values,
    }
