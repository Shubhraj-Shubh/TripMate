# assistant-backend/tools/identity.py
"""
Session identity for the FastMCP tool servers.

The tools take no token argument, so neither the model nor any MCP client can
choose "who the user is" through a tool call. The caller's Clerk token comes
from the session, in this order:
  1. SESSION_TOKEN, set by the assistant's MCP client for the current chat
     request (the in-memory MCP session inherits this context variable)
  2. the Authorization header of the MCP HTTP request (streamable-HTTP transport)
  3. TRIPMATE_USER_TOKEN, for a single-user STDIO session (e.g. Claude Desktop)

SplitMate verifies that token with Clerk on every call, so a tool can only read
or change data the real user is allowed to touch.
"""
import os
from contextvars import ContextVar

SESSION_TOKEN: ContextVar[str] = ContextVar("tripmate_session_token", default="")


def resolve_token() -> str:
    token = SESSION_TOKEN.get()
    if token:
        return token
    try:
        from fastmcp.server.dependencies import get_http_headers
        header = get_http_headers(include={"authorization"}).get("authorization", "")
        if header:
            return header
    except Exception:
        pass
    return os.getenv("TRIPMATE_USER_TOKEN", "")


def auth_headers() -> dict:
    clean = resolve_token().replace("Bearer ", "").strip()
    return {"Authorization": f"Bearer {clean}", "Content-Type": "application/json"}
