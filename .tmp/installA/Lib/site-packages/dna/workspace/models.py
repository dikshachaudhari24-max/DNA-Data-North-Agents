from dataclasses import dataclass
from pathlib import Path


@dataclass
class Workspace:
    run_id: str
    path: Path
