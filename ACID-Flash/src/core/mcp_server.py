"""Read-only MCP server + CLI s JSON výstupem (balíček 2).

MCP: JSON-RPC 2.0 přes stdio (initialize, tools/list, tools/call).
Všechny nástroje jsou read-only; žádné zápisy do zařízení.
"""
from __future__ import annotations

import json
import sys

from src import __version__
from src.core.automation_community import COMMUNITY_PROCEDURES, fault_expert
from src.core.diagnostics_backup import HW_TESTS, REPAIR_CATALOG
from src.core.workflow_center import connection_guide, explain_error, next_steps

TOOLS = [
    {"name": "acid_flash_version", "description": "Verze ACID FLASH",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "connection_guide", "description": "Průvodce připojením telefonu",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["adb", "fastboot", "edl", "ios", "retro"]}}}},
    {"name": "next_steps", "description": "Doporučené další kroky podle stavu zařízení",
     "inputSchema": {"type": "object", "properties": {
         "state": {"type": "string"}, "mode": {"type": "string"}}}},
    {"name": "explain_error", "description": "Lidské vysvětlení chyby ADB/fastboot",
     "inputSchema": {"type": "object", "properties": {
         "message": {"type": "string"}}, "required": ["message"]}},
    {"name": "fault_expert", "description": "Pravidlový expert na časté závady",
     "inputSchema": {"type": "object", "properties": {
         "symptom": {"type": "string"}}, "required": ["symptom"]}},
    {"name": "hw_tests", "description": "Seznam HW testů",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "repair_catalog", "description": "EU opravitelnost a katalog dílů",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "procedures", "description": "Komunitní katalog postupů",
     "inputSchema": {"type": "object", "properties": {}}},
]


def call_tool(name: str, arguments: dict | None = None):
    args = arguments or {}
    if name == "acid_flash_version":
        return {"version": __version__}
    if name == "connection_guide":
        return connection_guide(args.get("kind", "adb"))
    if name == "next_steps":
        return next_steps(args.get("state", ""), args.get("mode", ""))
    if name == "explain_error":
        return explain_error(args.get("message", ""))
    if name == "fault_expert":
        return fault_expert(args.get("symptom", ""))
    if name == "hw_tests":
        return [{"id": i, "title": t} for i, t in HW_TESTS]
    if name == "repair_catalog":
        return REPAIR_CATALOG
    if name == "procedures":
        return COMMUNITY_PROCEDURES
    raise ValueError(f"Neznámý nástroj: {name}")


def handle_request(payload: dict) -> dict | None:
    method = payload.get("method", "")
    request_id = payload.get("id")
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05",
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "acid-flash", "version": __version__}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = payload.get("params") or {}
        try:
            value = call_tool(params.get("name", ""), params.get("arguments"))
            result = {"content": [{"type": "text",
                                   "text": json.dumps(value, ensure_ascii=False)}],
                      "isError": False}
        except Exception as exc:
            result = {"content": [{"type": "text", "text": str(exc)}],
                      "isError": True}
    elif method.startswith("notifications/"):
        return None
    else:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32601, "message": f"Neznámá metoda {method}"}}
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        response = handle_request(payload)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def cli(argv: list[str] | None = None) -> int:
    """CLI s JSON výstupem: acid-flash-cli <nástroj> [json-argumenty]."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in {"-h", "--help"}:
        print(json.dumps({"tools": [t["name"] for t in TOOLS]},
                         ensure_ascii=False))
        return 0
    arguments = json.loads(argv[1]) if len(argv) > 1 else {}
    print(json.dumps(call_tool(argv[0], arguments), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
