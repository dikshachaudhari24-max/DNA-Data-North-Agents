from abc import ABC, abstractmethod
from pathlib import Path

from dna.project.models import ProjectInventory
from dna.testing.models import BuildResult, LoadedSuite, ParsedQtRun, TestSuite


class TestingAdapter(ABC):
    adapter_id: str

    @abstractmethod
    def validate_compatibility(self, inventory: ProjectInventory, suite: TestSuite) -> None: ...

    @abstractmethod
    def prepare(
        self, project: Path, inventory: ProjectInventory, suite: LoadedSuite, workspace: Path
    ) -> Path: ...

    @abstractmethod
    def build(self, project_file: Path, workspace: Path) -> BuildResult: ...

    @abstractmethod
    def execute(
        self,
        executable: Path,
        workspace: Path,
        result_xml: Path,
        timeout: float,
        test_functions: tuple[str, ...] = (),
        extra_environment: dict[str, str] | None = None,
    ) -> tuple[int, str, str, float]: ...

    @abstractmethod
    def parse(self, xml_path: Path, suite: TestSuite, stdout: str, stderr: str) -> ParsedQtRun: ...
