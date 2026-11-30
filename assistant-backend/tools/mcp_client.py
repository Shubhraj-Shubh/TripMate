# assistant-backend/tools/mcp_client.py
"""
The assistant consumes its tools through the Model Context Protocol, not by
calling the Python functions directly.

Each call opens a FastMCP client on the in-memory transport: the request and
response are real MCP JSON-RPC messages (initialize, tools/call), the same ones
a STDIO or HTTP client would send, only without a process or network hop. The
same servers can be started on their own with mcp_servers/run_mcp_all.py.

Identity: the user's verified Clerk token is put in SESSION_TOKEN before the
session opens, so every tool in that session acts as that user. The token is
never a tool argument, so the model cannot pick or change it.
"""
import asyncio
import json
import threading
from typing import Any, Dict

from fastmcp import Client

from tools.identity import SESSION_TOKEN
from tools.trip_tools import trip_mcp
from tools.friend_tools import friend_mcp
from tools.planner_tools import planner_mcp

SERVERS = {"trip": trip_mcp, "friend": friend_mcp, "planner": planner_mcp}


def _run_sync(coro):
    """Runs a coroutine from sync code, also when the caller's thread already has a loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    box: Dict[str, Any] = {}

    def worker():
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # re-raised in the caller's thread
            box["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


class MCPToolSession:
    """One per chat request. Calls tools on the TripMate MCP servers as one user."""

    def __init__(self, token: str):
        self.token = token
        self.calls = []  # (server, tool) log, handy for debugging and traces

    def call(self, server: str, tool: str, **arguments) -> Any:
        clean_args = {k: v for k, v in arguments.items() if v is not None}
        self.calls.append((server, tool))
        return _run_sync(self._call(server, tool, clean_args))

    async def _call(self, server: str, tool: str, arguments: Dict[str, Any]) -> Any:
        if server not in SERVERS:
            return {"error": f"Unknown MCP server '{server}'"}
        SESSION_TOKEN.set(self.token)
        async with Client(SERVERS[server]) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)

        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content or [])
            return {"error": text or f"MCP tool '{tool}' failed"}
        if result.data is not None:
            return result.data
        if result.structured_content is not None:
            return result.structured_content
        text = "".join(getattr(c, "text", "") for c in result.content or [])
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return text

    async def list_tools(self, server: str):
        async with Client(SERVERS[server]) as client:
            return await client.list_tools()
