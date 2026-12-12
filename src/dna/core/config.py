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
    qt_kit_metadata: Path | None = None
    qmake_path: Path | None = None
    compiler_path: Path | None = None
    make_path: Path | None = None
    subprocess_timeout: float = Field(default=10, gt=0, le=3600)
    mcp_startup_timeout_seconds: float = Field(default=15, gt=0, le=120)
    mcp_initialize_timeout_seconds: float = Field(default=15, gt=0, le=120)
    mcp_tool_discovery_timeout_seconds: float = Field(default=15, gt=0, le=120)
    mcp_tool_call_timeout_seconds: float = Field(default=960, gt=0, le=7200)
    mcp_cleanup_timeout_seconds: float = Field(default=10, gt=0, le=120)
    agent_run_timeout_seconds: float = Field(default=1200, gt=0, le=7200)
    build_timeout_seconds: float = Field(default=300, gt=0, le=7200)
    test_timeout_seconds: float = Field(default=90, gt=0, le=3600)
    max_qt_xml_bytes: int = Field(default=10_485_760, gt=0, le=100_000_000)
    test_suite_dir: Path = Path("test_suites")
    max_output_bytes: int = Field(default=1_048_576, gt=0, le=100_000_000)
    inspection_exclusions: tuple[str, ...] = DEFAULT_EXCLUSIONS
    llm_enabled: bool = True
    llm_provider: str = "ollama"
    llm_model: str = "qwen3.5:4b-q4_K_M"
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_context_length: int = Field(default=2048, ge=1024, le=8192)
    llm_max_output_tokens: int = Field(default=768, ge=32, le=2048)
    llm_temperature: float = Field(default=0.1, ge=0, le=1)
    llm_thinking_enabled: bool = False
    llm_timeout_seconds: float = Field(default=180, gt=0, le=600)
    llm_max_concurrent_requests: int = Field(default=1, ge=1, le=1)
    llm_max_plan_corrections: int = Field(default=1, ge=0, le=1)
    llm_max_calls_per_batch: int = Field(default=3, ge=1, le=10)
    llm_keep_alive: str = "5m"
    llm_allow_cloud: bool = False
    llm_fallback_enabled: bool = False
    agent_orchestrator: str = "langgraph"
    mcp_enabled: bool = True
    mcp_transport: str = "stdio"
    agent_max_gui_workers: int = Field(default=1, ge=1, le=1)
    agent_checkpoint_enabled: bool = True
    agent_event_streaming_enabled: bool = True
    recovery_max_attempts_per_error: int = Field(default=2, ge=0, le=2)
    recovery_max_ai_diagnostic_calls_per_error: int = Field(default=1, ge=0, le=1)
    recovery_max_repairs_per_error: int = Field(default=1, ge=0, le=1)
    recovery_max_attempts_per_run: int = Field(default=10, ge=0, le=10)
    security_allow_remote_mcp: bool = False
    security_local_only: bool = True
    security_allow_external_inference: bool = False
    security_allow_arbitrary_commands: bool = False
    security_allow_source_modification: bool = False
    security_allow_oracle_modification: bool = False
    context_max_bytes: int = Field(default=32768, ge=1024, le=131072)
    context_source_file_bytes: int = Field(default=12000, ge=256, le=65536)
    context_exclusions: tuple[str, ...] = (
        "*.env",
        "*secret*",
        "*credential*",
        "*password*",
        "*token*",
        "*.pem",
        "*.key",
    )

    @field_validator("llm_base_url")
    @classmethod
    def local_ollama_endpoint(cls, value: str) -> str:
        from urllib.parse import urlsplit

        parsed = urlsplit(value)
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or parsed.port != 11434
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError("LLM endpoint must be http://127.0.0.1:11434")
        return "http://127.0.0.1:11434"

    @field_validator("llm_provider")
    @classmethod
    def approved_provider(cls, value: str) -> str:
        if value != "ollama":
            raise ValueError("Phase 4 supports only the local Ollama provider")
        return value

    @field_validator("llm_model")
    @classmethod
    def approved_model(cls, value: str) -> str:
        if value != "qwen3.5:4b-q4_K_M":
            raise ValueError("Phase 4 permits only qwen3.5:4b-q4_K_M")
        return value

    @field_validator("llm_allow_cloud", "llm_fallback_enabled", "security_allow_external_inference")
    @classmethod
    def forbidden_cloud_routes(cls, value: bool) -> bool:
        if value:
            raise ValueError("Cloud inference and provider fallback are disabled")
        return value

    @field_validator("security_local_only")
    @classmethod
    def require_local_only(cls, value: bool) -> bool:
        if not value:
            raise ValueError("DNA Phase 4 requires local-only inference")
        return value

    @field_validator(
        "security_allow_arbitrary_commands",
        "security_allow_source_modification",
        "security_allow_oracle_modification",
    )
    @classmethod
    def forbidden_permissions(cls, value: bool) -> bool:
        if value:
            raise ValueError(
                "Model-generated commands, source edits and oracle edits are prohibited"
            )
        return value

    @field_validator("agent_orchestrator")
    @classmethod
    def supported_orchestrator(cls, value: str) -> str:
        if value != "langgraph":
            raise ValueError("Phase 5 supports only LangGraph orchestration")
        return value

    @field_validator("mcp_transport")
    @classmethod
    def local_mcp_transport(cls, value: str) -> str:
        if value != "stdio":
            raise ValueError("Phase 5 supports only local stdio MCP")
        return value

    @field_validator("security_allow_remote_mcp")
    @classmethod
    def forbid_remote_mcp(cls, value: bool) -> bool:
        if value:
            raise ValueError("Remote MCP servers are prohibited")
        return value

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
