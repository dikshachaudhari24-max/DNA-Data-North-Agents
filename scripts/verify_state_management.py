"""Read-only production state compatibility and bounded strategy proposals."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.core.config import Settings
from dna.llm.gateway import ModelGateway
from dna.requirements.loader import load_requirements
from dna.services.desktop import _bridge, capabilities, inspect_project_runtime
from dna.services.state import compatibility, inspect_state, propose_strategy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    args = parser.parse_args()
    facts = capabilities(args.project)
    try:
        runtime = inspect_project_runtime(args.project, args.pid)
    except (OSError, ValueError) as exc:
        print(
            json.dumps({"dispatched": False, "status": "ENVIRONMENT_BLOCKED", "reason": str(exc)})
        )
        return
    facts["application_context"] = build_application_context(args.project, facts, runtime)
    identity = {k: runtime[k] for k in ("pid", "path", "stamp", "handle", "module", "major")}
    settings = Settings()
    gateway = ModelGateway(settings)
    rows = []
    for item in load_requirements(args.requirements).requirements:
        if not item.state_policy:
            rows.append({"requirement": item.requirement_id, "status": "NO_EXPLICIT_STATE_POLICY"})
            continue
        snapshot = inspect_state(facts, identity, item.state_policy.conditions, _bridge)
        choice, diagnostic = propose_strategy(
            item.state_policy, settings, gateway, snapshot.model_dump()
        )
        rows.append(
            {
                "requirement": item.requirement_id,
                "snapshot": snapshot.model_dump(),
                "compatibility": compatibility(snapshot, item.state_policy.conditions, identity),
                "strategy": choice,
                "planning": diagnostic,
                "authorized": False,
            }
        )
    print(json.dumps({"dispatched": False, "requirements": rows}, indent=2))


if __name__ == "__main__":
    main()
