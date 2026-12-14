"""Read-only production Windows UIA inventory diagnostic for an authorized project PID."""

import argparse
import json
from pathlib import Path

from dna.services.desktop import inspect_project_runtime


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--pid", type=int, required=True)
    a = p.parse_args()
    root = a.project.resolve(strict=True)
    print(json.dumps(inspect_project_runtime(root, a.pid), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
