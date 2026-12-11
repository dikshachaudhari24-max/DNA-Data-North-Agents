"""Central settings. Precedence: defaults < default.json < .env < process env < CLI."""

import json
import os
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from dna.core.constants import APP_NAME, DEFAULT_EXCLUSIONS
from dna.core.exceptions import ConfigurationError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DNA_", env_file=".env", extra="ignore")
    app_name: str = APP_NAME
    app_version: str = "0.1.0"
    environment: str = "development"
    log_level: str = "INFO"
    workspace_dir: Path = Path("workspaces")
    report_dir: Path = Path("reports")
    qt_installation: Path | None = None
    qmake_path: Path | None = None
    compiler_path: Path | None = None
    make_path: Path | None = None
    subprocess_timeout: float = Field(default=10, gt=0, le=3600)
    build_timeout_seconds: float = Field(default=300, gt=0, le=7200)
    test_timeout_seconds: float = Field(default=90, gt=0, le=3600)
    max_qt_xml_bytes: int = Field(default=10_485_760, gt=0, le=100_000_000)
    test_suite_dir: Path = Path("test_suites")
    max_output_bytes: int = Field(default=1_048_576, gt=0, le=100_000_000)
    inspection_exclusions: tuple[str, ...] = DEFAULT_EXCLUSIONS

    @field_validator("log_level")
    @classmethod
    def valid_level(cls, value: str) -> str:
        if value.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
        return value.upper()


def load_settings(
    config_file: Path | None = None, overrides: dict[str, Any] | None = None
) -> Settings:
    path = config_file or Path("configs/default.json")
    file_values: dict[str, Any] = {}
    try:
        if path.is_file():
            file_values = json.loads(path.read_text(encoding="utf-8"))
        environment_settings = Settings()
        values = environment_settings.model_dump()
        environment_names = {name.upper() for name in os.environ}
        for key, value in file_values.items():
            if f"DNA_{key}".upper() not in environment_names:
                values[key] = value
        values.update(overrides or {})
        return Settings(**values)
    except (OSError, json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise ConfigurationError(f"Invalid configuration: {exc}") from exc
