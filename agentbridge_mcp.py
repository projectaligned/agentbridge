# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp==2.3.0"]
# ///
"""Local stdio MCP server. Its only operation adds a draft for human review."""

import asyncio
import sqlite3

from mcp import stdio_server, types
from mcp.server.lowlevel import Server

from proposals import LIMIT, propose

TOOL = types.Tool(
    name="propose_post",
    description=(
        "Save plain text to the member's private local agentbridge inbox for later review. "
        "The member chooses the Discord channel, edits and decides whether to publish. "
        "Never include credentials. A receipt means saved locally, never sent."
    ),
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": LIMIT}},
        "required": ["text"],
        "additionalProperties": False,
    },
    annotations=types.ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                      idempotent_hint=False, open_world_hint=False),
)


async def list_tools(_context, _params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[TOOL])


def result(message: str, *, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=error)


async def call_tool(_context, params: types.CallToolRequestParams) -> types.CallToolResult:
    args = params.arguments or {}
    if params.name != TOOL.name or set(args) != {"text"} or not isinstance(args["text"], str):
        return result("Only propose_post with one text string is supported.", error=True)
    try:
        key = await asyncio.to_thread(propose, args["text"])
    except UnicodeError:
        return result("Invalid Unicode in proposal.", error=True)
    except ValueError as exc:
        return result(str(exc), error=True)
    except (OSError, sqlite3.Error, RuntimeError):
        return result("Cannot save to the local inbox. Check access and try again.", error=True)
    return result(f"Saved locally as {key[:8]} for human review in agentbridge. Nothing sent to Discord.")


async def main() -> None:
    server = Server("agentbridge", version="1.0", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
