"""Print production static Qt inspection results for a project directory."""

import argparse
import json
from pathlib import Path

from dna.services.desktop import capabilities


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    args = parser.parse_args()
    result = capabilities(args.project)
    print(json.dumps({
        "classification": result["classification"],
        "complete": result["complete"],
        "selectors": result["selectors"],
        "control_inventory": result["control_inventory"],
        "counts": result["counts"],
        "reasons": result["reasons"],
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
