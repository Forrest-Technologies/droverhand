"""MCP stub that describes turn tools but never executes them."""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

NOT_HERE = "This tool runs in DroverHand, not in the command line tool."


def answer(tools: list[object], line: str) -> dict[str, Any] | None:
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        return _error(None, -32700, "Parse error")
    if not isinstance(request, dict) or "id" not in request:
        return None
    request_id = request["id"]
    method = request.get("method")
    if method == "initialize":
        parameters = request.get("params")
        version = parameters.get("protocolVersion") if isinstance(parameters, dict) else None
        return _result(
            request_id,
            {
                "protocolVersion": version or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "drover", "version": "1"},
            },
        )
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        return _result(request_id, {"tools": tools})
    if method == "tools/call":
        return _result(
            request_id,
            {"content": [{"type": "text", "text": NOT_HERE}], "isError": True},
        )
    return _error(request_id, -32601, "Method not found")


def _result(request_id: object, result: object) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: object, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


async def serve(tools_file: Path) -> None:
    loaded = json.loads(await asyncio.to_thread(tools_file.read_text, encoding="utf-8"))
    tools = loaded if isinstance(loaded, list) else []
    while line := await asyncio.to_thread(sys.stdin.readline):
        if response := answer(tools, line):
            sys.stdout.write(json.dumps(response, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1])))
