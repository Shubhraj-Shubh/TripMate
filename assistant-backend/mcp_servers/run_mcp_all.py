"""
Standalone runner for the TripMate FastMCP servers.

  python run_mcp_all.py trip                 # STDIO (e.g. Claude Desktop)
  python run_mcp_all.py trip --http 9101     # streamable HTTP on /mcp

Identity:
  STDIO  - set TRIPMATE_USER_TOKEN to the user's Clerk session token
  HTTP   - send the token as "Authorization: Bearer <token>" on every request
Tools never take a token argument (see tools/identity.py), and every write tool
is annotated destructiveHint=True so MCP hosts ask the user before running it.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.trip_tools import trip_mcp
from tools.friend_tools import friend_mcp
from tools.planner_tools import planner_mcp

SERVERS = {"trip": trip_mcp, "friend": friend_mcp, "planner": planner_mcp}

if __name__ == "__main__":
    args = sys.argv[1:]
    server_name = args[0] if args and not args[0].startswith("--") else "trip"
    server = SERVERS.get(server_name)
    if server is None:
        print(f"Unknown server '{server_name}'. Available: {', '.join(SERVERS)}", file=sys.stderr)
        sys.exit(1)

    if "--http" in args:
        idx = args.index("--http")
        port = int(args[idx + 1]) if idx + 1 < len(args) else 9101
        print(f"Starting TripMate MCP server '{server_name}' on http://127.0.0.1:{port}/mcp", file=sys.stderr)
        server.run(transport="http", host="127.0.0.1", port=port)
    else:
        # stdout is the STDIO protocol channel, so log to stderr only
        print(f"Starting TripMate MCP server '{server_name}' over STDIO", file=sys.stderr)
        server.run()
