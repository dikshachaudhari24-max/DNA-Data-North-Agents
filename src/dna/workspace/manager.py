import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from dna.core.exceptions import WorkspaceError
from dna.security.path_guard import ensure_within
from dna.workspace.models import Workspace


class WorkspaceManager:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def create(self) -> Workspace:
        self.root.mkdir(parents=True, exist_ok=True)
        run_id = f"run_{uuid.uuid4().hex}"
        path = self.root / run_id
        try:
            path.mkdir()
            for name in ("generated", "build", "logs", "results"):
                (path / name).mkdir()
            (path / "metadata.json").write_text(
                json.dumps(
                    {"run_id": run_id, "created_at": datetime.now(UTC).isoformat()},
                    indent=2,
                ),
                encoding="utf-8",
            )
            return Workspace(run_id, path)
        except OSError as exc:
            raise WorkspaceError(f"Unable to create workspace: {exc}") from exc

    def resolve(self, run_id: str, relative: str = ".") -> Path:
        if not run_id.startswith("run_"):
            raise WorkspaceError("Invalid run identifier")
        return ensure_within(self.root / run_id / relative, self.root / run_id)

    def cleanup(self, run_id: str) -> None:
        path = self.resolve(run_id)
        if path == self.root or path.is_symlink() or not (path / "metadata.json").is_file():
            raise WorkspaceError("Refusing cleanup of an unowned or invalid workspace")
        shutil.rmtree(path)
