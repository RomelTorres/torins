"""The Torins tools as an MCP server (stdio), for any agent: Claude Code, OpenCode, Codex ...

    python -m torins_core.mcp_server PROJECT.house

Tools: the edit tools (validated; every change is a commit, so undo works) plus the context
tools (get_selection, show) that connect the agent to the open Torins window.
"""

from __future__ import annotations

import base64
import sys
from collections.abc import Callable

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from torins_core import __version__
from torins_core.agents import SERVER_NAME
from torins_core.context import CONTEXT_TOOLS
from torins_core.drawings import DRAWING_TOOLS
from torins_core.edit import EDIT_TOOLS
from torins_core.extract import EXTRACT_TOOLS
from torins_core.material_tools import MATERIAL_TOOLS
from torins_core.project import Project
from torins_core.tools import ToolResult, run_tool, tool_specs


def project_tools() -> dict:
    return {**CONTEXT_TOOLS, **EDIT_TOOLS, **EXTRACT_TOOLS, **DRAWING_TOOLS, **MATERIAL_TOOLS}


def build_server(specs: list[dict], runner: Callable[[str, dict], ToolResult], instructions: str | None = None) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[types.Tool(name=s["name"], description=s["description"], input_schema=s["input_schema"]) for s in specs]
        )

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        res = await anyio.to_thread.run_sync(runner, params.name, dict(params.arguments or {}))
        content: list = [types.TextContent(type="text", text=res.text or "(no output)")]
        for p in res.images:
            content.append(
                types.ImageContent(
                    type="image",
                    data=base64.standard_b64encode(p.read_bytes()).decode(),
                    mime_type="image/jpeg" if p.suffix == ".jpg" else "image/png",
                )
            )
        return types.CallToolResult(content=content, is_error=res.is_error)

    return Server(SERVER_NAME, version=__version__, instructions=instructions, on_list_tools=list_tools, on_call_tool=call_tool)


def server_for(root: str) -> Server:
    from torins_core.agents import AGENT_PROMPT

    pj = Project(root)
    tools = project_tools()
    return build_server(tool_specs(tools), lambda n, a: run_tool(tools, pj, n, a), AGENT_PROMPT)


async def _main(root: str) -> None:
    server = server_for(root)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python -m torins_core.mcp_server PROJECT.house", file=sys.stderr)
        sys.exit(2)
    anyio.run(_main, sys.argv[1])


if __name__ == "__main__":
    main()
