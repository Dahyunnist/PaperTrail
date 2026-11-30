from pathlib import Path

from papertrail.access import Principal
from papertrail.mcp_server import handle


def test_mcp_rejects_non_object_params_without_crashing():
    response = handle(Path("unused-synthetic-db"), {
        "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": []},
        Principal("synthetic-user"))

    assert response == {
        "jsonrpc": "2.0", "id": 1,
        "error": {"code": -32602, "message": "params must be an object"}}


def test_mcp_rejects_non_object_request_envelope():
    assert handle(Path("unused-synthetic-db"), None) == {
        "jsonrpc": "2.0", "id": None,
        "error": {"code": -32600, "message": "invalid request"}}
