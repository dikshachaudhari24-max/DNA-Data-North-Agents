from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ToolInfo:
    name: str
    status: str
    path: str | None = None
    version: str | None = None
    required: bool = False
    detail: str | None = None


@dataclass
class EnvironmentReport:
    operating_system: str
    python_version: str
    tools: list[ToolInfo]

    def to_dict(self) -> dict[str, Any]:
        return {
            "operating_system": self.operating_system,
            "python_version": self.python_version,
            "tools": [asdict(tool) for tool in self.tools],
        }
