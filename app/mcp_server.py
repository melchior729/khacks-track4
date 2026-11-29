"""MCP (Model Context Protocol) server for the Fergie town portal.

Implements MCP Streamable HTTP (JSON-RPC 2.0) via ``handle_mcp_request`` and a
standalone newline-delimited stdio runner (``python -m app.mcp_server``).

Every tool and resource is strictly read-only and reads exclusively through
``app.public_slice.PublicSlice`` — never touching private resident records,
emails, moderation queues, ownership claims, or activity logs.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION: str = "2025-03-26"

SERVER_INFO: dict[str, str] = {
    "name": "fergie-town-portal",
    "version": "1.0.0",
}

SERVER_CAPABILITIES: dict[str, Any] = {
    "tools": {"listChanged": False},
    "resources": {"listChanged": False},
}

SERVER_INSTRUCTIONS: str = (
    "Read-only public slice of the Town of Fergie, Ontario portal. "
    "Use the available tools and resources to look up public local businesses "
    "(including live open/closed hours and provenance), upcoming community events, "
    "active municipal notices, and moderator-approved community board posts. "
    "No private resident accounts, emails, review queues, ownership claims, "
    "activity logs, or removed posts are exposed. Cite source provenance and "
    "canonical URLs when answering questions."
)

TOOL_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
}

RESOURCES_SPEC: list[dict[str, str]] = [
    {
        "uri": "fergie://town/info",
        "name": "Fergie Town Overview",
        "description": "Town overview, categories, timezone, and public directory summary for Fergie, Ontario.",
        "mimeType": "application/json",
    },
    {
        "uri": "fergie://town/manifest",
        "name": "Fergie Safe-Slice Privacy Manifest",
        "description": "Privacy boundary manifest describing what public town data AI clients can read and what is never exposed.",
        "mimeType": "application/json",
    },
    {
        "uri": "fergie://notices/active",
        "name": "Active Fergie Town Notices",
        "description": "Active municipal notices, road closures, service advisories, and public alerts in Fergie, Ontario.",
        "mimeType": "application/json",
    },
]

# Fallback tool catalog used only if app.public_slice is unavailable (e.g. isolated unit tests).
_FALLBACK_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "get_town_info",
        "description": "Get overview metadata, categories, and public counts for Fergie, Ontario.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "search_businesses",
        "description": "Search public local businesses in Fergie by keyword, category, or open-now status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "Search query (name, subcategory, services)."},
                "category": {"type": "string", "description": "Category slug (e.g. food-drink, shopping)."},
                "open_now": {"type": "boolean", "description": "Filter to businesses currently open."},
                "limit": {"type": "integer", "description": "Maximum results to return."},
            },
        },
    },
    {
        "name": "get_business",
        "description": "Get full public details, weekly hours, live open status, and provenance for a single business.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "business_id": {"type": "string", "description": "Business identifier."},
            },
            "required": ["business_id"],
        },
    },
    {
        "name": "list_upcoming_events",
        "description": "List upcoming public town and community events in Fergie.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Number of days ahead to include."},
                "free_only": {"type": "boolean", "description": "Only return free events."},
                "q": {"type": "string", "description": "Optional search keyword."},
            },
        },
    },
    {
        "name": "list_town_notices",
        "description": "List active municipal notices, road closures, and service alerts in Fergie.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "Optional search keyword."},
            },
        },
    },
    {
        "name": "search_community_board",
        "description": "Search moderator-approved posts on the Fergie community board.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "Search query."},
                "kind": {"type": "string", "description": "Optional board post kind (e.g. lost_found, general)."},
            },
        },
    },
    {
        "name": "get_board_post",
        "description": "Get a single moderator-approved community board post and its approved replies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "post_id": {"type": "string", "description": "Community board post identifier."},
            },
            "required": ["post_id"],
        },
    },
]

# JSON-RPC 2.0 & MCP error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002


def _is_valid_id(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    return isinstance(value, (str, int))


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": result,
    }


def _jsonrpc_error(
    req_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": error,
    }


def _get_tools_spec(public_slice: Any) -> list[dict[str, Any]]:
    slice_spec = getattr(public_slice, "TOOLS_SPEC", None)
    if isinstance(slice_spec, (list, tuple)):
        return list(slice_spec)
    try:
        from app.public_slice import TOOLS_SPEC as module_tools_spec

        if isinstance(module_tools_spec, (list, tuple)):
            return list(module_tools_spec)
    except ImportError:
        pass
    return list(_FALLBACK_TOOLS_SPEC)


def _annotate_tool(tool: dict[str, Any]) -> dict[str, Any]:
    annotated = dict(tool)
    existing = annotated.get("annotations")
    merged = dict(existing) if isinstance(existing, dict) else {}
    merged.update(TOOL_ANNOTATIONS)
    annotated["annotations"] = merged
    return annotated


def _negotiate_protocol_version(params: dict[str, Any]) -> str:
    requested = params.get("protocolVersion")
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return DEFAULT_PROTOCOL_VERSION


def _read_resource(public_slice: Any, uri: str) -> tuple[dict[str, Any] | None, str | None]:
    if uri == "fergie://town/info":
        return public_slice.get_town_info(), None
    if uri == "fergie://town/manifest":
        return public_slice.slice_manifest(), None
    if uri == "fergie://notices/active":
        return public_slice.call_tool("list_town_notices", {}), None
    return None, f"Resource not found: {uri}"


def _handle_single_request(
    public_slice: Any,
    req: Any,
) -> tuple[dict[str, Any] | None, int]:
    if not isinstance(req, dict):
        return _jsonrpc_error(None, INVALID_REQUEST, "Invalid Request: expected a JSON object"), 400

    has_id = "id" in req
    req_id = req.get("id")
    if has_id and not _is_valid_id(req_id):
        return (
            _jsonrpc_error(None, INVALID_REQUEST, "Invalid Request: 'id' must be a string, integer, or null"),
            400,
        )

    err_id = req_id if has_id else None

    if req.get("jsonrpc") != "2.0":
        return _jsonrpc_error(err_id, INVALID_REQUEST, "Invalid Request: 'jsonrpc' must be '2.0'"), 400

    method = req.get("method")
    if not isinstance(method, str) or not method.strip():
        return (
            _jsonrpc_error(err_id, INVALID_REQUEST, "Invalid Request: 'method' must be a non-empty string"),
            400,
        )

    if "params" in req and req["params"] is not None and not isinstance(req["params"], (dict, list)):
        return (
            _jsonrpc_error(err_id, INVALID_REQUEST, "Invalid Request: 'params' must be an object or array"),
            400,
        )

    raw_params = req.get("params")
    if raw_params is None:
        params: dict[str, Any] | list[Any] = {}
    else:
        params = raw_params

    # Notifications receive no JSON-RPC response body (HTTP 202 Accepted).
    if method == "notifications/initialized":
        return None, 202
    if method.startswith("notifications/") and not has_id:
        return None, 202

    # Standard MCP methods expect named parameters (object) when provided.
    if isinstance(params, list):
        if not has_id:
            return None, 202
        return _jsonrpc_error(req_id, INVALID_PARAMS, "Invalid params: expected an object"), 200

    if method == "initialize":
        result = {
            "protocolVersion": _negotiate_protocol_version(params),
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False},
            },
            "serverInfo": dict(SERVER_INFO),
            "instructions": SERVER_INSTRUCTIONS,
        }
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, result), 200)

    if method == "ping":
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, {}), 200)

    if method == "tools/list":
        tools = [_annotate_tool(tool) for tool in _get_tools_spec(public_slice)]
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, {"tools": tools}), 200)

    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name.strip():
            return (
                (None, 202)
                if not has_id
                else (_jsonrpc_error(req_id, INVALID_PARAMS, "Invalid params: 'name' must be a non-empty string"), 200)
            )
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        elif not isinstance(arguments, dict):
            return (
                (None, 202)
                if not has_id
                else (_jsonrpc_error(req_id, INVALID_PARAMS, "Invalid params: 'arguments' must be an object"), 200)
            )

        try:
            tool_data = public_slice.call_tool(name, arguments)
        except (ValueError, TypeError) as exc:
            if not has_id:
                return None, 202
            return _jsonrpc_error(req_id, INVALID_PARAMS, str(exc) or f"Invalid tool call: {name}"), 200
        except Exception as exc:  # pragma: no cover - defensive execution guard
            if not has_id:
                return None, 202
            err_payload = {"error": str(exc)}
            return (
                _jsonrpc_result(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(err_payload, ensure_ascii=False, indent=2),
                            }
                        ],
                        "structuredContent": err_payload,
                        "isError": True,
                    },
                ),
                200,
            )

        tool_result = {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(tool_data, ensure_ascii=False, indent=2),
                }
            ],
            "structuredContent": tool_data,
            "isError": False,
        }
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, tool_result), 200)

    if method == "resources/list":
        resources = [dict(res) for res in RESOURCES_SPEC]
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, {"resources": resources}), 200)

    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            return (
                (None, 202)
                if not has_id
                else (_jsonrpc_error(req_id, INVALID_PARAMS, "Invalid params: 'uri' must be a non-empty string"), 200)
            )

        try:
            resource_data, err_msg = _read_resource(public_slice, uri)
        except Exception as exc:  # pragma: no cover - defensive guard
            if not has_id:
                return None, 202
            return _jsonrpc_error(req_id, INTERNAL_ERROR, f"Failed to read resource: {exc}"), 200

        if err_msg is not None:
            if not has_id:
                return None, 202
            return _jsonrpc_error(req_id, RESOURCE_NOT_FOUND, err_msg, data={"uri": uri}), 200

        resource_result = {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(resource_data, ensure_ascii=False, indent=2),
                }
            ]
        }
        return (None, 202) if not has_id else (_jsonrpc_result(req_id, resource_result), 200)

    # Unknown method
    if not has_id:
        return None, 202
    return _jsonrpc_error(req_id, METHOD_NOT_FOUND, f"Method not found: {method}"), 200


def handle_mcp_request(
    public_slice: Any,
    payload: dict[str, Any] | list[Any],
) -> tuple[dict[str, Any] | list[dict[str, Any]] | None, int]:
    """Handle a single or batched MCP JSON-RPC 2.0 request.

    Returns ``(response_body, http_status)``. Notifications return ``(None, 202)``.
    """
    if isinstance(payload, list):
        if len(payload) == 0:
            return _jsonrpc_error(None, INVALID_REQUEST, "Invalid Request: batch must not be empty"), 400
        responses: list[dict[str, Any]] = []
        for item in payload:
            resp, _status = _handle_single_request(public_slice, item)
            if resp is not None:
                responses.append(resp)
        if not responses:
            return None, 202
        return responses, 200

    if isinstance(payload, dict):
        return _handle_single_request(public_slice, payload)

    return _jsonrpc_error(None, INVALID_REQUEST, "Invalid Request: expected a JSON object or array"), 400


def run_stdio_server(
    public_slice: Any,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> None:
    """Run an MCP server over newline-delimited JSON-RPC on stdin/stdout."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err = _jsonrpc_error(None, PARSE_ERROR, f"Parse error: {exc.msg}")
            out_stream.write(json.dumps(err, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue

        response, _status = handle_mcp_request(public_slice, payload)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()


def _main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from app.db import Town
    from app.public_slice import PublicSlice

    town = Town()
    base_url = os.environ.get("FERGIE_BASE_URL", "")
    public_slice = PublicSlice(town, base_url=base_url)
    run_stdio_server(public_slice)


if __name__ == "__main__":
    _main()
