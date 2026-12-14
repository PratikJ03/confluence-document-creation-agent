import io
import json
import time
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from botocore.exceptions import ClientError
from backend import api, config, writes
from backend.sessions import session_for, save_auth, state_store
from integrations.agentcore import runtime
from integrations.atlassian.approval_store import (
    SQLiteApprovalStore,
    DynamoApprovalStore,
)
from integrations.atlassian.credentials import CredentialVault


class FakeSecrets:
    def __init__(self):
        self.values = {}

    def get_secret_value(self, SecretId, VersionStage):
        if SecretId not in self.values:
            raise ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}}, "GetSecretValue"
            )
        return dict(self.values[SecretId])

    def create_secret(self, Name, SecretString):
        return self.put_secret_value(SecretId=Name, SecretString=SecretString)

    def put_secret_value(self, SecretId, SecretString):
        result = {
            "ARN": SecretId,
            "VersionId": str(uuid4()),
            "SecretString": SecretString,
        }
        self.values[SecretId] = result
        return dict(result)


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setattr(config, "WRITE_EXECUTION", "agentcore")
    monkeypatch.setattr(config, "AGENTCORE_RUNTIME_ARN", "runtime-arn")
    store = SQLiteApprovalStore(state_store())
    secrets = FakeSecrets()
    vault = CredentialVault(secrets, "document-agent/atlassian")
    monkeypatch.setattr(writes, "remote_store", lambda: store)
    monkeypatch.setattr(writes, "credential_vault", lambda: vault)
    monkeypatch.setattr(runtime, "write_store", lambda: store)
    monkeypatch.setattr(runtime, "aws_client", lambda service: secrets)
    sdk = Mock()
    requests = []
    hosted = TestClient(runtime.app)

    def invoke(**kwargs):
        payload = json.loads(kwargs["payload"])
        requests.append(payload)
        response = hosted.post("/invocations", json=payload)
        return {
            "statusCode": response.status_code,
            "contentType": "application/json",
            "response": io.BytesIO(response.content),
        }

    sdk.invoke_agent_runtime.side_effect = invoke
    monkeypatch.setattr(
        "integrations.agentcore.client.aws_client", lambda *a, **kw: sdk
    )
    send = AsyncMock(return_value={"key": "DEV-123"})
    monkeypatch.setattr("integrations.atlassian.write_execution.send_action", send)
    client = TestClient(api.app)
    token = client.post("/sessions").json()["session"]
    session = session_for(token)
    session.auth._set_loaded_session("secret-user-token", None, 0, None)
    save_auth(session, session.auth)
    return client, hosted, token, session_for(token), store, vault, send, requests


@pytest.mark.parametrize("tool", ["createJiraIssue", "createConfluenceContent"])
def test_remote_write_requires_approval_and_sends_only_reference(remote, tool):
    client, hosted, token, session, store, vault, send, requests = remote
    action = writes.prepare(session, tool, {"body": "exact content"})
    body = {
        "operation": "execute_write",
        "identifier": action["id"],
        "owner": session.owner,
    }
    assert hosted.post("/invocations", json=body).status_code == 409
    assert (
        hosted.post("/invocations", json={**body, "owner": "a" * 64}).status_code == 409
    )
    assert (
        hosted.post(
            "/invocations", json={**body, "access_token": "injected"}
        ).status_code
        == 422
    )
    send.assert_not_awaited()
    response = client.post(
        f"/writes/{action['id']}/decision",
        headers={"X-Session": token},
        json={"approved": True},
    )
    assert response.json() == {"result": {"key": "DEV-123"}}
    assert requests == [body]
    assert "secret-user-token" not in json.dumps(requests)
    record, auth = send.await_args.args
    assert record["args"] == {"body": "exact content"}
    assert auth.get_auth_header() == {"Authorization": "Bearer secret-user-token"}
    assert hosted.post("/invocations", json=body).status_code == 200
    send.assert_awaited_once()


def test_remote_logout_invalidates_already_approved_action(remote):
    client, hosted, token, session, store, vault, send, requests = remote
    action = writes.prepare(session, "createJiraIssue", {})
    store.transition(action["id"], session.owner, "prepared", "approved")
    client.post("/auth/logout", headers={"X-Session": token})
    response = hosted.post(
        "/invocations",
        json={
            "operation": "execute_write",
            "identifier": action["id"],
            "owner": session.owner,
        },
    )
    assert response.status_code == 409
    assert store.get(action["id"], session.owner)["status"] == "unknown"
    send.assert_not_awaited()


def test_new_credentials_invalidate_old_secret_version(remote):
    client, hosted, token, session, store, vault, send, requests = remote
    action = writes.prepare(session, "createJiraIssue", {})
    store.transition(action["id"], session.owner, "prepared", "approved")
    session.auth._set_loaded_session("new-user-token", None, 0, None)
    vault.publish(session.owner, session.auth)
    assert (
        hosted.post(
            "/invocations",
            json={
                "operation": "execute_write",
                "identifier": action["id"],
                "owner": session.owner,
            },
        ).status_code
        == 409
    )
    send.assert_not_awaited()


def test_dynamodb_claim_is_conditional_and_reads_consistently():
    record = {
        "id": "action",
        "owner": "user",
        "status": "approved",
        "expires_at": int(time.time()) + 60,
    }
    table = Mock()
    table.get_item.return_value = {
        "Item": {"owner": "user", "payload": json.dumps(record)}
    }
    table.put_item.side_effect = ClientError(
        {"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem"
    )
    store = DynamoApprovalStore(table)
    assert store.transition("action", "user", "approved", "executing") is None
    table.get_item.assert_called_once_with(Key={"id": "action"}, ConsistentRead=True)
    call = table.put_item.call_args.kwargs
    assert call["ExpressionAttributeValues"][":expected"] == "approved"
    assert call["ExpressionAttributeValues"][":owner"] == "user"
    assert "expires_at > :now" in call["ConditionExpression"]


def test_credential_publication_reuses_current_version(remote):
    client, hosted, token, session, store, vault, send, requests = remote
    assert vault.publish(session.owner, session.auth) == vault.publish(
        session.owner, session.auth
    )
