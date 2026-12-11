import hashlib
import json
from pathlib import Path

from dna.core.exceptions import IntegrityViolationError


def fingerprint(
    project: Path,
    exclusions: tuple[str, ...] = (
        ".git",
        ".venv",
        ".qtcreator",
        ".idea",
        ".vscode",
        "build",
        "debug",
        "release",
    ),
) -> dict[str, str]:
    root = project.resolve(strict=True)
    result: dict[str, str] = {}
    for path in root.rglob("*"):
        if (
            not path.is_file()
            or path.is_symlink()
            or any(part in exclusions for part in path.relative_to(root).parts)
        ):
            continue
        try:
            result[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        except OSError as exc:
            raise IntegrityViolationError(f"Could not fingerprint {path}: {exc}") from exc
    return result


def snapshot(project: Path, baseline: Path) -> dict[str, str]:
    data = fingerprint(project)
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(
        json.dumps({"project": str(project.resolve()), "files": data}, indent=2), encoding="utf-8"
    )
    return data


def verify(project: Path, baseline: Path) -> dict[str, list[str] | bool]:
    try:
        saved = json.loads(baseline.read_text(encoding="utf-8"))["files"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise IntegrityViolationError(f"Invalid integrity baseline: {exc}") from exc
    current = fingerprint(project)
    modified = sorted(k for k in saved.keys() & current.keys() if saved[k] != current[k])
    deleted = sorted(saved.keys() - current.keys())
    added = sorted(current.keys() - saved.keys())
    return {
        "ok": not (modified or deleted or added),
        "modified": modified,
        "deleted": deleted,
        "added": added,
    }
