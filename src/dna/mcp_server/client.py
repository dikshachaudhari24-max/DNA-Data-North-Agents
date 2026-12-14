"""Bounded stdio MCP client lifecycle for one authorized agent run."""

import asyncio
import json
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dna.core.config import Settings

T = TypeVar("T")
_APPROVED_TOOLS = {"inspect_application", "execute_requirement_batch"}


def event(
    run_id: str,
    event_type: str,
    stage: str,
    message: str,
    ref: str | None = None,
    *,
    status: str = "completed",
) -> dict[str, object]:
    return {
        "event_id": f"evt_{uuid4().hex}",
        "run_id": run_id,
        "type": event_type,
        "stage": stage,
        "status": status,
        "timestamp": datetime.now(UTC).isoformat(),
        "message": message,
        "artifact_ref": ref,
    }


class MCPStageError(RuntimeError):
    """Safe MCP lifecycle error with the failing stage attached."""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(f"MCP stage {stage} failed: {message}")
        self.stage = stage


class MCPStageTimeoutError(TimeoutError):
    """Bounded MCP stage timeout."""

    def __init__(self, stage: str, timeout_seconds: float) -> None:
        super().__init__(f"MCP stage {stage} timed out after {timeout_seconds:.2f}s")
        self.stage = stage
        self.timeout_seconds = timeout_seconds


class _BoundedTextSink:
    """Bounded thread-safe stderr sink passed to the MCP stdio transport."""

    def __init__(
        self, run_id: str, on_event: Callable[[dict[str, object]], None], max_chars: int = 8192
    ) -> None:
        self._run_id = run_id
        self._max_chars = max_chars
        self._on_event = on_event
        self._buffer = ""
        self._lock = threading.Lock()
        read_fd, write_fd = os.pipe()
        self._read_fd = read_fd
        self.stream = os.fdopen(write_fd, "wb", buffering=0)
        self._reader = threading.Thread(target=self._drain, daemon=True)
        self._reader.start()

    def _drain(self) -> None:
        try:
            while chunk := os.read(self._read_fd, 2048):
                value = chunk.decode("utf-8", errors="replace")
                with self._lock:
                    self._buffer = (self._buffer + value)[-self._max_chars :]
                for line in value.splitlines():
                    if not line.startswith("DNA_EVENT "):
                        continue
                    try:
                        payload = json.loads(line.removeprefix("DNA_EVENT "))
                    except json.JSONDecodeError:
                        continue
                    stage, status, message = (
                        payload.get("stage"),
                        payload.get("status"),
                        payload.get("message"),
                    )
                    if (
                        stage
                        not in {
                            "batch_execution",
                            "desktop",
                            "toolchain_check",
                            "git_probe",
                            "build",
                            "qt_test",
                            "result_parsing",
                        }
                        or status
                        not in {
                            "started",
                            "completed",
                            "failed",
                            "timed_out",
                            "unknown",
                            "cancelled",
                        }
                        or not isinstance(message, str)
                    ):
                        continue
                    self._on_event(
                        event(
                            self._run_id,
                            f"NATIVE_{str(stage).upper()}_{str(status).upper()}",
                            str(stage),
                            message[:300],
                            status=str(status),
                        )
                    )
        except OSError:
            return

    def close_writer(self) -> None:
        if not self.stream.closed:
            self.stream.close()

    def finish(self) -> None:
        self.close_writer()
        self._reader.join(timeout=1)
        if self._reader.is_alive():
            try:
                os.close(self._read_fd)
            except OSError:
                pass

    @property
    def length(self) -> int:
        with self._lock:
            return len(self._buffer)


class DNAClient:
    def __init__(
        self,
        project: Path,
        requirements: Path | None,
        run_id: str,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or Settings()
        env = os.environ.copy()
        env.pop("DNA_DESKTOP_AUTH", None)
        env.update(
            {
                "DNA_MCP_RUN_ID": run_id,
                "DNA_MCP_PROJECT": str(project),
                "DNA_MCP_REQUIREMENTS": str(requirements) if requirements else "",
                "LANGSMITH_TRACING": "false",
                "LANGCHAIN_TRACING_V2": "false",
                "OLLAMA_NO_CLOUD": "1",
            }
        )
        self.parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "dna.mcp_server"],
            cwd=str(Path.cwd()),
            env=env,
        )
        self.stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self._read_stream: Any = None
        self._write_stream: Any = None
        self.tools: set[str] = set()
        self.events: list[dict[str, object]] = []
        self._event_lock = threading.Lock()
        self.current_stage = "mcp_startup"
        self._run_id = run_id
        self._started = time.monotonic()
        self._deadline = self._started + self.settings.agent_run_timeout_seconds
        self._stderr = _BoundedTextSink(self._run_id, self._record_event)
        self._closed = False
        self.progress: Callable[[dict[str, object]], None] | None = None

    def authorize_desktop(self, digest: str, progress: Callable[[dict[str, object]], None]) -> None:
        if self.session is not None or not self.parameters.env:
            raise RuntimeError("Authorization must precede MCP startup")
        self.parameters.env["DNA_DESKTOP_AUTH"] = digest
        self.parameters.args = ["-I", "-B", "-m", "dna.mcp_server"]
        self.parameters.cwd = str(Path(sys.executable).parent)
        self.progress = progress

    def _record_event(self, item: dict[str, object]) -> None:
        with self._event_lock:
            self.events.append(item)
        if self.progress and item.get("stage") == "desktop":
            self.progress(item)

    def drain_events(self) -> list[dict[str, object]]:
        with self._event_lock:
            pending, self.events = self.events, []
        return pending

    async def __aenter__(self) -> "DNAClient":
        try:
            await self._stage(
                "mcp_startup",
                self.settings.mcp_startup_timeout_seconds,
                self._start_transport,
            )
            await self._stage(
                "mcp_initialize",
                self.settings.mcp_initialize_timeout_seconds,
                self._initialize,
            )
            listing = await self._stage(
                "mcp_tool_discovery",
                self.settings.mcp_tool_discovery_timeout_seconds,
                self._list_tools,
            )
            self.tools = {tool.name for tool in listing.tools}
            if self.tools != _APPROVED_TOOLS:
                raise MCPStageError("mcp_tool_discovery", "Unexpected MCP tool inventory")
            self.events.append(
                event(
                    self._run_id,
                    "MCP_TOOLS_DISCOVERED",
                    "mcp_tool_discovery",
                    "Approved tools discovered: " + ", ".join(sorted(self.tools)),
                )
            )
            return self
        except BaseException:
            await self._close(suppress_errors=True)
            raise

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self._close(suppress_errors=exc is not None)

    async def call(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float | None = None
    ) -> dict[str, Any]:
        if name not in self.tools or name not in _APPROVED_TOOLS:
            raise PermissionError("MCP tool is not approved")
        if self.session is None:
            raise RuntimeError("MCP client is not connected")
        timeout = min(
            timeout_seconds or self.settings.mcp_tool_call_timeout_seconds,
            self.settings.mcp_tool_call_timeout_seconds,
            self._remaining(),
        )
        if timeout <= 0:
            raise MCPStageTimeoutError(f"mcp_call:{name}", 0)
        stage = f"mcp_call:{name}"
        self.current_stage = stage
        started = time.monotonic()
        self.events.append(
            event(
                self._run_id,
                "MCP_TOOL_CALL_STARTED",
                stage,
                f"Approved MCP tool call started ({timeout:.2f}s limit)",
                status="started",
            )
        )
        try:
            async with asyncio.timeout(timeout):
                response = await self.session.call_tool(
                    name,
                    arguments,
                    read_timeout_seconds=timedelta(seconds=timeout),
                )
            if response.isError:
                raise MCPStageError(stage, f"MCP tool {name} returned an error response")
            for item in response.content:
                if hasattr(item, "text"):
                    try:
                        value = json.loads(item.text)
                    except json.JSONDecodeError as exc:
                        raise MCPStageError(
                            stage, "MCP tool returned invalid JSON content"
                        ) from exc
                    if isinstance(value, dict):
                        self.events.append(
                            event(
                                self._run_id,
                                "MCP_TOOL_CALL_COMPLETED",
                                stage,
                                "MCP tool call completed in "
                                f"{(time.monotonic() - started) * 1000:.1f}ms",
                            )
                        )
                        return value
            raise MCPStageError(stage, "MCP response did not contain a structured object")
        except TimeoutError as exc:
            timeout_error = MCPStageTimeoutError(stage, timeout)
            self._failure_event(stage, "MCP_TOOL_CALL_TIMED_OUT", "timed_out", timeout_error)
            raise timeout_error from exc
        except asyncio.CancelledError:
            self.events.append(
                event(
                    self._run_id,
                    "MCP_TOOL_CALL_CANCELLED",
                    stage,
                    "MCP tool call cancelled; external outcome may be unknown",
                    status="cancelled",
                )
            )
            raise
        except Exception as exc:
            if isinstance(exc, MCPStageError):
                error = exc
            else:
                error = MCPStageError(stage, f"MCP tool call failed ({type(exc).__name__})")
            self._failure_event(stage, "MCP_TOOL_CALL_FAILED", "failed", error)
            raise error from exc

    async def _start_transport(self) -> None:
        try:
            self._read_stream, self._write_stream = await self.stack.enter_async_context(
                stdio_client(self.parameters, errlog=self._stderr.stream)  # type: ignore[arg-type]
            )
        finally:
            self._stderr.close_writer()

    async def _initialize(self) -> None:
        if self._read_stream is None or self._write_stream is None:
            raise MCPStageError("mcp_initialize", "MCP stdio transport is not available")
        self.session = await self.stack.enter_async_context(
            ClientSession(self._read_stream, self._write_stream)
        )
        await self.session.initialize()

    async def _list_tools(self) -> Any:
        if self.session is None:
            raise MCPStageError("mcp_tool_discovery", "MCP session is not initialized")
        return await self.session.list_tools()

    async def _stage(
        self,
        name: str,
        configured_timeout: float,
        action: Callable[[], Awaitable[T]],
    ) -> T:
        self.current_stage = name
        timeout = min(configured_timeout, self._remaining())
        if timeout <= 0:
            raise MCPStageTimeoutError(name, 0)
        started = time.monotonic()
        self.events.append(
            event(self._run_id, f"{name.upper()}_STARTED", name, "Stage started", status="started")
        )
        try:
            async with asyncio.timeout(timeout):
                result = await action()
            self.events.append(
                event(
                    self._run_id,
                    f"{name.upper()}_COMPLETED",
                    name,
                    f"Stage completed in {(time.monotonic() - started) * 1000:.1f}ms",
                )
            )
            return result
        except TimeoutError as exc:
            timeout_error = MCPStageTimeoutError(name, timeout)
            self._failure_event(name, f"{name.upper()}_TIMED_OUT", "timed_out", timeout_error)
            raise timeout_error from exc
        except asyncio.CancelledError:
            self.events.append(
                event(
                    self._run_id,
                    f"{name.upper()}_CANCELLED",
                    name,
                    "Stage cancelled",
                    status="cancelled",
                )
            )
            raise
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, MCPStageError)
                else MCPStageError(name, f"Stage failed ({type(exc).__name__})")
            )
            self._failure_event(name, f"{name.upper()}_FAILED", "failed", error)
            raise error from exc

    def _failure_event(self, stage: str, event_type: str, status: str, error: Exception) -> None:
        self.events.append(
            event(
                self._run_id,
                event_type,
                stage,
                f"{error}; stderr captured {self._stderr.length} characters",
                status=status,
            )
        )

    def _remaining(self) -> float:
        return self._deadline - time.monotonic()

    async def _close(self, *, suppress_errors: bool) -> None:
        if self._closed:
            return
        self._closed = True
        stage = "mcp_cleanup"
        started = time.monotonic()
        self.events.append(
            event(
                self._run_id,
                "MCP_CLEANUP_STARTED",
                stage,
                "Closing MCP session and child",
                status="started",
            )
        )
        try:
            async with asyncio.timeout(self.settings.mcp_cleanup_timeout_seconds):
                await self.stack.aclose()
            self._stderr.finish()
            self.events.append(
                event(
                    self._run_id,
                    "MCP_CLEANUP_COMPLETED",
                    stage,
                    f"MCP session and child closed in {(time.monotonic() - started) * 1000:.1f}ms",
                )
            )
        except asyncio.CancelledError:
            self._stderr.finish()
            self.events.append(
                event(
                    self._run_id,
                    "MCP_CLEANUP_CANCELLED",
                    stage,
                    "MCP cleanup was interrupted by cancellation",
                    status="cancelled",
                )
            )
            raise
        except Exception as exc:
            self._stderr.finish()
            message = (
                f"MCP cleanup timed out after {self.settings.mcp_cleanup_timeout_seconds:.2f}s"
                if isinstance(exc, TimeoutError)
                else f"MCP cleanup failed ({type(exc).__name__})"
            )
            self.events.append(
                event(
                    self._run_id,
                    "MCP_CLEANUP_FAILED",
                    stage,
                    message,
                    status="timed_out" if isinstance(exc, TimeoutError) else "failed",
                )
            )
            if not suppress_errors:
                raise MCPStageError(stage, message) from exc
