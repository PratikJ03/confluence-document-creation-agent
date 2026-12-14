from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend import api as backend
from backend.document_generator import ConfluenceDocumentOrchestrator


def test_sessions_are_isolated_and_approval_is_single_use(monkeypatch):
    client = TestClient(backend.app)
    first = client.post("/sessions").json()["session"]
    second = client.post("/sessions").json()["session"]
    headers = {"X-Session": first}
    assert (
        client.get("/auth/status", headers=headers).json()["is_authenticated"] is False
    )
    assert (
        client.get("/auth/status", headers={"X-Session": "invalid"}).status_code == 401
    )

    from backend import writes
    from backend.sessions import session_for, save_auth

    session = session_for(first)
    session.auth._set_loaded_session("test-token", None, 0, None)
    save_auth(session, session.auth)
    session = session_for(first)
    pending = writes.prepare(session, "createJiraIssue", {})
    identifier = pending["id"]
    assert (
        client.post(
            f"/writes/{identifier}/decision",
            headers={"X-Session": second},
            json={"approved": True},
        ).status_code
        == 404
    )
    assert client.post(
        f"/writes/{identifier}/decision", headers=headers, json={"approved": False}
    ).json() == {"result": None}
    assert (
        client.post(
            f"/writes/{identifier}/decision", headers=headers, json={"approved": True}
        ).status_code
        == 409
    )


def test_oauth_state_is_one_time(monkeypatch):
    client = TestClient(backend.app)
    token = client.post("/sessions").json()["session"]
    from integrations.atlassian.auth_atlassian import AtlassianAuthManager

    monkeypatch.setattr(
        AtlassianAuthManager,
        "generate_browser_oauth_url",
        AsyncMock(
            return_value={"state": "state-test", "auth_url": "https://example.com"}
        ),
    )
    monkeypatch.setattr(
        AtlassianAuthManager, "complete_browser_oauth_exchange", AsyncMock()
    )
    assert (
        client.post("/auth/start", headers={"X-Session": token}).json()["auth_url"]
        == "https://example.com"
    )
    assert (
        client.post(
            "/auth/callback", json={"state": "state-test", "code": "code"}
        ).json()["session"]
        == token
    )
    assert (
        client.post(
            "/auth/callback", json={"state": "state-test", "code": "code"}
        ).status_code
        == 400
    )


def test_preview_uses_server_destination(monkeypatch):
    client = TestClient(backend.app)
    token = client.post("/sessions").json()["session"]
    captured = {}

    def generate(self, topic, source, size, space, parent):
        captured.update(
            topic=topic, source=source, size=size, space=space, parent=parent
        )
        return {"success": True}

    monkeypatch.setattr(
        ConfluenceDocumentOrchestrator, "prepare_document_preview", generate
    )
    response = client.post(
        "/documents/preview",
        headers={"X-Session": token},
        json={"topic": "Title", "source_content": "Notes", "size": "short"},
    )
    assert response.json() == {"success": True}
    assert captured["space"] == backend.config.CONFLUENCE_DEFAULT_SPACE
    assert captured["parent"] == backend.config.CONFLUENCE_PARENT_PAGE_ID
