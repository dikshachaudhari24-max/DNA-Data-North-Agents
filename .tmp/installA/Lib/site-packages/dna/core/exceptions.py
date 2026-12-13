class DNAError(Exception):
    """Base exception for expected DNA failures."""


class ConfigurationError(DNAError):
    pass


class EnvironmentDetectionError(DNAError):
    pass


class ProjectInspectionError(DNAError):
    pass


class UIParsingError(DNAError):
    pass


class CommandExecutionError(DNAError):
    def __init__(
        self,
        message: str,
        *,
        executable: str | None = None,
        errno: int | None = None,
        winerror: int | None = None,
    ) -> None:
        super().__init__(message)
        self.executable = executable
        self.errno = errno
        self.winerror = winerror


class CommandTimeoutError(CommandExecutionError):
    def __init__(
        self,
        message: str,
        stdout: str = "",
        stderr: str = "",
        *,
        executable: str | None = None,
        duration_seconds: float | None = None,
        process_exited: bool | None = None,
        process_tree_exited: bool | None = None,
        readers_exited: bool | None = None,
    ) -> None:
        super().__init__(message, executable=executable)
        self.stdout = stdout
        self.stderr = stderr
        self.duration_seconds = duration_seconds
        self.process_exited = process_exited
        self.process_tree_exited = process_tree_exited
        self.readers_exited = readers_exited


class WorkspaceError(DNAError):
    pass


class PathValidationError(DNAError):
    pass


class IntegrityViolationError(DNAError):
    pass
