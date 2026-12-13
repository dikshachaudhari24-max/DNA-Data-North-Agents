from pathlib import Path

from dna.core.exceptions import PathValidationError


def ensure_within(path: Path, *roots: Path) -> Path:
    # Reject link components before resolution; otherwise a symlinked workspace can
    # make both the candidate and its apparent authorized root resolve elsewhere.
    absolute = Path(path.absolute())
    components = [absolute, *absolute.parents]
    for component in components[:-1]:
        if component.is_symlink() or (
            hasattr(component, "is_junction") and component.is_junction()
        ):
            raise PathValidationError(f"Path crosses a symbolic link or junction: {component}")
    target = absolute.resolve()
    for root in roots:
        base = root.resolve()
        try:
            target.relative_to(base)
            return target
        except ValueError:
            continue
    raise PathValidationError(f"Path is outside authorized roots: {path}")
