"""Inspect and correlate static project and authorized runtime UI evidence."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.analysis.selection import select_context
from dna.core.config import Settings
from dna.services.desktop import capabilities, inspect_project_runtime


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--requirement", default="")
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    static = capabilities(root)
    # Runtime inspection must first be checked against this selected project's executable root.
    runtime_error = None
    try:
        runtime = inspect_project_runtime(root, args.pid)
    except (OSError, ValueError) as exc:
        runtime = None
        runtime_error = str(exc)
    context = build_application_context(root, static, runtime)
    settings = Settings()
    selection = select_context(
        args.requirement,
        context,
        context_limit=settings.llm_context_length,
        output_budget=settings.llm_max_output_tokens,
    )
    print(
        json.dumps(
            {
                "project": str(root),
                "static_control_count": context["static_count"],
                "runtime_control_count": context["runtime_count"],
                "runtime_authorization_or_inspection_error": runtime_error,
                "matched_count": context["matched_count"],
                "ambiguous_count": context["ambiguous_count"],
                "static_only_count": context["static_only_count"],
                "runtime_only_count": context["runtime_only_count"],
                "process_identity": context["runtime_identity"],
                "controls": context["controls"],
                "selected_context": selection["context"],
                "context_budget": selection["diagnostics"],
                "limitations": context["limitations"],
                "fingerprint": context["fingerprint"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
