"""Tests use a throwaway database, never your real twiggy.db, and no real model API."""
import json
import os
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(Path(tempfile.mkdtemp()) / 'test.db').as_posix()}"
os.environ["LLM_API_KEY"] = ""
os.environ["SIM_STAGE_SECONDS"] = "3600"  # orders stay put unless a test moves them

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_user(client):
    def make(**profile):
        profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        response = client.post("/api/eval/token", json=profile)
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}
    return make


@pytest.fixture
def mcp_call(client):
    """Call an MCP tool over HTTP exactly as an external client would."""
    def call(headers, name, arguments=None):
        response = client.post("/mcp", headers={**headers, "Accept": "application/json, text/event-stream"},
                               json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": name, "arguments": arguments or {}}})
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        if result.get("isError"):
            return False, result["content"][0]["text"]
        return True, result["structuredContent"]
    return call


@pytest.fixture
def say(client):
    def send(headers, message):
        response = client.post("/api/chat", json={"message": message}, headers=headers)
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        text = "".join(e["text"] for e in events if e["type"] in ("token", "error"))
        return text, events
    return send
