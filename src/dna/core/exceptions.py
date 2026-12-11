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
    pass


class CommandTimeoutError(CommandExecutionError):
    def __init__(self, message: str, stdout: str = "", stderr: str = "") -> None:
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr


class WorkspaceError(DNAError):
    pass


class PathValidationError(DNAError):
    pass


class IntegrityViolationError(DNAError):
    pass
