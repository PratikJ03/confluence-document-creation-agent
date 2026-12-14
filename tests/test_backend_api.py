from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend import api as backend
from backend.document_generator import ConfluenceDocumentOrchestrator


def test_sessions_are_isolated_and_approval_is_single_use(monkeypatch):
    client = TestClient(backend.app)
    first = client.post("/sessions").json()["session"]
    second = client.post("/sessions").json()["session"]
    headers = {"X-Session": first}
    assert client.get("/auth/status", headers=headers).json()["is_authenticated"] is False
    assert client.get("/auth/status", headers={"X-Session": "invalid"}).status_code == 401

    class Pending:
        action = {"name": "createJiraIssue", "args": {}}
        decide = AsyncMock(return_value=None)

    pending = Pending()
    backend.sessions[first].pending["test"] = pending
    assert client.post("/writes/test/decision", headers={"X-Session": second}, json={"approved": True}).status_code == 404
    assert client.post("/writes/test/decision", headers=headers, json={"approved": False}).json() == {"result": None}
    pending.decide.assert_awaited_once_with(approved=False)
    assert client.post("/writes/test/decision", headers=headers, json={"approved": True}).status_code == 404


def test_oauth_state_is_one_time(monkeypatch):
    client = TestClient(backend.app)
    token = client.post("/sessions").json()["session"]
    session = backend.sessions[token]
    monkeypatch.setattr(session.auth, "generate_browser_oauth_url", AsyncMock(return_value={"state": "state-test", "auth_url": "https://example.com"}))
    monkeypatch.setattr(session.auth, "complete_browser_oauth_exchange", AsyncMock())
    assert client.post("/auth/start", headers={"X-Session": token}).json()["auth_url"] == "https://example.com"
    assert client.post("/auth/callback", json={"state": "state-test", "code": "code"}).json()["session"] == token
    assert client.post("/auth/callback", json={"state": "state-test", "code": "code"}).status_code == 400


def test_preview_uses_server_destination(monkeypatch):
    client = TestClient(backend.app)
    token = client.post("/sessions").json()["session"]
    captured = {}

    def generate(self, topic, source, size, space, parent):
        captured.update(topic=topic, source=source, size=size, space=space, parent=parent)
        return {"success": True}

    monkeypatch.setattr(ConfluenceDocumentOrchestrator, "prepare_document_preview", generate)
    response = client.post("/documents/preview", headers={"X-Session": token}, json={"topic": "Title", "source_content": "Notes", "size": "short"})
    assert response.json() == {"success": True}
    assert captured["space"] == backend.config.CONFLUENCE_DEFAULT_SPACE
    assert captured["parent"] == backend.config.CONFLUENCE_PARENT_PAGE_ID
