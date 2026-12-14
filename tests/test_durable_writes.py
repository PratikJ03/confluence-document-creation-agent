import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest
from backend import api, config, writes
from backend.sessions import session_for, save_auth, state_store
from backend.state import StateStore
from integrations.atlassian.approval_store import SQLiteApprovalStore
from integrations.atlassian.credentials import auth_fingerprint
from integrations.atlassian.write_execution import execute_action


def authenticated(client):
    token = client.post("/sessions").json()["session"]
    session = session_for(token)
    session.auth._set_loaded_session("private-atlassian-token", None, 0, None)
    save_auth(session, session.auth)
    return token, session_for(token)


def test_pending_action_survives_restart_and_executes_exact_saved_arguments(
    monkeypatch,
):
    client = TestClient(api.app)
    token, session = authenticated(client)
    arguments = {"summary": "Reviewed text"}
    action = writes.prepare(session, "createJiraIssue", arguments)
    arguments["summary"] = "Changed by caller"
    state_store.cache_clear()  # Reopen DB and reconstruct everything; no agent cache.
    seen = []

    async def send(record, auth):
        seen.append(record["args"])
        assert (
            auth.get_auth_header()["Authorization"] == "Bearer private-atlassian-token"
        )
        return {"key": "DEV-1"}

    monkeypatch.setattr("integrations.atlassian.write_execution.send_action", send)
    headers = {"X-Session": token}
    assert (
        client.get(f"/writes/{action['id']}", headers=headers).json()["status"]
        == "prepared"
    )
    for _ in range(2):
        r = client.post(
            f"/writes/{action['id']}/decision", headers=headers, json={"approved": True}
        )
        assert r.json() == {"result": {"key": "DEV-1"}}
    assert seen == [{"summary": "Reviewed text"}]
    raw = state_store().path.read_bytes()
    assert b"private-atlassian-token" not in raw and b"Reviewed text" not in raw


def test_concurrent_claim_has_one_winner():
    state = state_store()
    record = {
        "id": "action",
        "owner": "one",
        "status": "approved",
        "expires_at": int(time.time()) + 60,
    }
    SQLiteApprovalStore(state).create(record)

    def claim(_):
        store = SQLiteApprovalStore(StateStore(state.path.parent))
        return store.transition("action", "one", "approved", "executing")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(claim, range(8)))
    assert sum(value is not None for value in results) == 1


@pytest.mark.parametrize("change", ["logout", "reconnect", "expired"])
def test_stale_approvals_cannot_send(monkeypatch, change):
    client = TestClient(api.app)
    token, session = authenticated(client)
    action = writes.prepare(session, "createJiraIssue", {})
    send = AsyncMock()
    monkeypatch.setattr("integrations.atlassian.write_execution.send_action", send)
    if change == "logout":
        client.post("/auth/logout", headers={"X-Session": token})
    elif change == "reconnect":
        session.auth._set_loaded_session("different-token", None, 0, None)
        save_auth(session, session.auth)
    else:
        state_store().mutate(
            "approval",
            action["id"],
            lambda r: r.update(expires_at=int(time.time()) - 1) or True,
        )
    response = client.post(
        f"/writes/{action['id']}/decision",
        headers={"X-Session": token},
        json={"approved": True},
    )
    assert response.status_code in {401, 409, 410}
    send.assert_not_awaited()


def test_lost_confirmation_is_never_retried(monkeypatch):
    client = TestClient(api.app)
    token, session = authenticated(client)
    action = writes.prepare(session, "createJiraIssue", {})
    send = AsyncMock(side_effect=TimeoutError("private remote failure"))
    monkeypatch.setattr("integrations.atlassian.write_execution.send_action", send)
    headers = {"X-Session": token}
    response = client.post(
        f"/writes/{action['id']}/decision", headers=headers, json={"approved": True}
    )
    assert response.status_code == 502
    assert "private remote failure" not in response.text
    assert (
        client.get(f"/writes/{action['id']}", headers=headers).json()["status"]
        == "unknown"
    )
    assert (
        client.post(
            f"/writes/{action['id']}/decision", headers=headers, json={"approved": True}
        ).status_code
        == 409
    )
    send.assert_awaited_once()


def test_crash_during_execution_leaves_nonretryable_record(monkeypatch):
    client = TestClient(api.app)
    token, session = authenticated(client)
    action = writes.prepare(session, "createJiraIssue", {})
    store = writes.approval_store()
    store.transition(action["id"], session.owner, "prepared", "approved")
    store.transition(action["id"], session.owner, "approved", "executing")
    state_store.cache_clear()
    send = AsyncMock()
    monkeypatch.setattr("integrations.atlassian.write_execution.send_action", send)
    with pytest.raises(RuntimeError):
        asyncio.run(
            execute_action(
                writes.approval_store(),
                action["id"],
                session.owner,
                lambda r: session.auth,
            )
        )
    send.assert_not_awaited()


def test_oauth_state_is_encrypted_durable_and_invalidated_by_logout(monkeypatch):
    from integrations.atlassian.auth_atlassian import AtlassianAuthManager

    client = TestClient(api.app)
    token, session = authenticated(client)
    monkeypatch.setattr(
        AtlassianAuthManager,
        "generate_browser_oauth_url",
        AsyncMock(
            return_value={
                "state": "oauth-state",
                "auth_url": "https://example.com",
                "code_verifier": "private-verifier",
            }
        ),
    )
    exchange = AsyncMock()
    monkeypatch.setattr(
        AtlassianAuthManager, "complete_browser_oauth_exchange", exchange
    )
    client.post("/auth/start", headers={"X-Session": token})
    assert b"private-verifier" not in state_store().path.read_bytes()
    state_store.cache_clear()
    client.post("/auth/logout", headers={"X-Session": token})
    result = client.post(
        "/auth/callback", json={"state": "oauth-state", "code": "code"}
    )
    assert result.status_code == 400
    exchange.assert_not_awaited()


def test_decision_requires_a_real_boolean():
    client = TestClient(api.app)
    token, _ = authenticated(client)
    response = client.post(
        "/writes/anything/decision",
        headers={"X-Session": token},
        json={"approved": "false"},
    )
    assert response.status_code == 422


def test_backend_review_executes_through_real_langchain_approval_path(monkeypatch):
    from langchain import mcp
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.tools import StructuredTool
    from unittest.mock import Mock
    from uuid import UUID

    class Model(FakeMessagesListChatModel):
        def bind_tools(self,tools,**kwargs):
            return self

    run=UUID("a1b2c3d4-1234-5678-1234-567812345678")
    monkeypatch.setattr("integrations.atlassian.langchain_atlassian.uuid4",lambda:run)
    calls=[]
    async def create(summary:str):
        """Create a Jira issue."""
        calls.append(summary)
        return '{"key":"DEV-8"}'
    tool=StructuredTool.from_function(coroutine=create,name="createJiraIssue")
    adapter=AsyncMock()
    adapter.__aenter__.return_value=adapter
    adapter.list_tools.return_value=[tool]
    monkeypatch.setattr(mcp,"MCPAdapter",Mock(return_value=adapter))
    model=Model(responses=[AIMessage(content="",tool_calls=[{
        "name":"createJiraIssue","args":{"reference":run.hex[:12]},"id":"call-1"}])])
    monkeypatch.setattr("integrations.atlassian.write_execution.get_chat_model",lambda:model)
    client=TestClient(api.app)
    token,session=authenticated(client)
    action=writes.prepare(session,"createJiraIssue",{"summary":"Exact reviewed title"})
    assert calls==[]
    monkeypatch.setattr("integrations.atlassian.write_execution.AtlassianPayloads.jira_result",
                        lambda result,args:{"key":"DEV-8","summary":args["summary"]})
    response=client.post(f"/writes/{action['id']}/decision",headers={"X-Session":token},json={"approved":True})
    assert response.json()=={"result":{"key":"DEV-8","summary":"Exact reviewed title"}}
    assert calls==["Exact reviewed title"]
    assert client.get(f"/writes/{action['id']}",headers={"X-Session":token}).json()["status"]=="succeeded"
