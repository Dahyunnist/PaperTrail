from pathlib import Path

import pytest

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


@pytest.mark.parametrize("method,params", [
    ("tools/call", {"name": "search_papers", "arguments": {"query": "synthetic"}}),
    ("resources/read", {"uri": f"papertrail://evidence/{'a' * 64}/1"}),
])
def test_mcp_search_and_direct_resource_require_injected_principal(method, params):
    response = handle(Path("unused-synthetic-db"), {
        "jsonrpc": "2.0", "id": 9, "method": method, "params": params,
        "user_id": "forged-synthetic-owner", "principal": "forged-synthetic-owner"})

    assert response == {
        "jsonrpc": "2.0", "id": 9,
        "error": {"code": -32001, "message": "trusted principal required"}}
