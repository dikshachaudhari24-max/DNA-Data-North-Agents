"""Persistent local stdio MCP client lifecycle for one agent run."""

import os
import sys
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class DNAClient:
    def __init__(self, project: Path, requirements: Path, run_id: str) -> None:
        env = os.environ.copy()
        env.update(
            {
                "DNA_MCP_RUN_ID": run_id,
                "DNA_MCP_PROJECT": str(project),
                "DNA_MCP_REQUIREMENTS": str(requirements),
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
        self.tools: set[str] = set()

    async def __aenter__(self) -> "DNAClient":
        read, write = await self.stack.enter_async_context(stdio_client(self.parameters))
        self.session = await self.stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        listing = await self.session.list_tools()
        self.tools = {tool.name for tool in listing.tools}
        approved = {"inspect_application", "execute_requirement_batch"}
        if self.tools != approved:
            raise RuntimeError("MCP server exposed an unexpected tool inventory")
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.stack.aclose()

    async def call(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float = 30
    ) -> dict[str, Any]:
        if name not in self.tools or name not in {
            "inspect_application",
            "execute_requirement_batch",
        }:
            raise PermissionError("MCP tool is not approved")
        if self.session is None:
            raise RuntimeError("MCP client is not connected")
        response = await self.session.call_tool(
            name, arguments, read_timeout_seconds=timedelta(seconds=timeout_seconds)
        )
        if response.isError:
            message = "; ".join(item.text for item in response.content if hasattr(item, "text"))
            raise RuntimeError(f"MCP {name} failed: {message}")
        for item in response.content:
            if hasattr(item, "text"):
                import json

                value = json.loads(item.text)
                if isinstance(value, dict):
                    return value
        raise ValueError("MCP response did not contain a structured object")
