"""Run production static context selection and token-budget diagnostics."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.analysis.selection import select_context
from dna.core.config import Settings
from dna.services.desktop import capabilities


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--requirement", required=True)
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    settings = Settings()
    static = capabilities(root)
    context = build_application_context(root, static)
    selected = select_context(
        args.requirement,
        context,
        context_limit=settings.llm_context_length,
        output_budget=settings.llm_max_output_tokens,
    )
    print(
        json.dumps(
            {
                "project": str(root),
                "selected": selected["context"],
                "diagnostics": selected["diagnostics"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
