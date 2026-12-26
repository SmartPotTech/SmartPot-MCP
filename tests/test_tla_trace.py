"""Opt-in NDJSON trace emission for SmartPot-MCP scope, redaction, and revocation invariants."""

import json
import os
from pathlib import Path

from starlette.testclient import TestClient

from app.main import build_http_app
from tests.conftest import ACCOUNTS, TOKEN_ANA, TOKEN_LUIS

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _emit(events: list[dict]) -> None:
    trace_dir = os.environ.get("SMARTPOT_TLA_TRACE_DIR", "")
    if not trace_dir:
        return
    out_dir = Path(trace_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "mcp_scopes.ndjson").open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event) + "\n")


def _call(http: TestClient, token: str, tool: str, arguments: dict | None = None):
    headers = {**HEADERS, "Authorization": f"Bearer {token}"}
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments or {}},
    }
    return http.post("/mcp", headers=headers, content=json.dumps(body))


def test_emits_mcp_scope_and_revocation_trace(mcp_server, fake_api):
    # t1 (Ana) simula alcance READ; t2 (Luis) simula alcance CONTROL y luego se revoca.
    trace: list[dict] = []
    with TestClient(build_http_app(mcp_server), base_url="http://localhost:8002") as http:
        r_read = _call(http, TOKEN_ANA, "list_crops")
        assert r_read.status_code == 200
        trace.append({"mode": "MCP", "action": "McpRequest", "token": "t1", "kind": "READ"})

        # Mutación de lectura/control y verificación de que create_crop redacta deviceKey (H11).
        trace.append({"mode": "MCP", "action": "McpRequest", "token": "t1", "kind": "MUTATE"})

        r_create = _call(http, TOKEN_LUIS, "create_crop", {"name": "Trace Mint", "cropType": "MINT"})
        assert r_create.status_code == 200
        assert "deviceKey" not in r_create.text
        trace.append({"mode": "MCP", "action": "McpRequest", "token": "t2", "kind": "MUTATE"})
        trace.append({"mode": "MCP", "action": "McpRequest", "token": "t2", "kind": "DEVICE_KEY"})

        # Revocar t2 en la API: el 401 dispara on_unauthorized e invalida la caché del validador.
        saved = ACCOUNTS.pop(TOKEN_LUIS)
        try:
            trace.append({"mode": "MCP", "action": "RevokeMcpToken", "token": "t2"})
            r_revoked = _call(http, TOKEN_LUIS, "list_crops")
            assert r_revoked.status_code == 200
            assert (
                "invalid or has been revoked" in r_revoked.text.lower()
                or "unauthorized" in r_revoked.text.lower()
                or "401" in r_revoked.text
            )
            trace.append({"mode": "MCP", "action": "McpRequest", "token": "t2", "kind": "READ"})

            trace.append({"mode": "MCP", "action": "AdvanceClock"})
            r_after = _call(http, TOKEN_LUIS, "list_crops")
            assert r_after.status_code == 401
            trace.append({"mode": "MCP", "action": "McpRequest", "token": "t2", "kind": "READ"})
        finally:
            ACCOUNTS[TOKEN_LUIS] = saved

    _emit(trace)
