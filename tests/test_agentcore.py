import io
import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from botocore.exceptions import ClientError

from backend import api, config
from backend.document_generator import ConfluenceDocumentOrchestrator
from integrations.agentcore.client import AgentCoreDocumentService
from integrations.agentcore.runtime import app


def test_remote_backend_roundtrip_preserves_contract_and_session_isolation(monkeypatch):
    runtime = TestClient(app)
    sdk = Mock()
    seen = []

    def invoke(**kwargs):
        seen.append(kwargs)
        response = runtime.post("/invocations", json=json.loads(kwargs["payload"]))
        assert response.status_code == 200
        return {
            "statusCode": 200,
            "contentType": "application/json",
            "response": io.BytesIO(response.content),
        }

    sdk.invoke_agent_runtime.side_effect = invoke
    monkeypatch.setattr(
        "integrations.agentcore.client.aws_client", lambda *a, **kw: sdk
    )
    monkeypatch.setattr(config, "DOCUMENT_EXECUTION", "agentcore")
    monkeypatch.setattr(
        config,
        "AGENTCORE_RUNTIME_ARN",
        "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/test-id",
    )

    def generate(self, topic, source, size, space, parent):
        return dict(
            success=True,
            topic=topic,
            size=size,
            space=space,
            parent_page_id=parent,
            retrieved_passages=[{"id": 1, "content": source}],
            document_markdown="Draft",
        )

    def revise(self, preview, feedback):
        return {**preview, "document_markdown": feedback}

    monkeypatch.setattr(
        ConfluenceDocumentOrchestrator, "prepare_document_preview", generate
    )
    monkeypatch.setattr(
        ConfluenceDocumentOrchestrator, "regenerate_document_preview", revise
    )
    client = TestClient(api.app)
    one = client.post("/sessions").json()["session"]
    two = client.post("/sessions").json()["session"]
    payload = {"topic": "Title", "source_content": "Source", "size": "short"}
    draft = client.post(
        "/documents/preview", headers={"X-Session": one}, json=payload
    ).json()
    assert draft["space"] == config.CONFLUENCE_DEFAULT_SPACE
    assert draft["parent_page_id"] == config.CONFLUENCE_PARENT_PAGE_ID
    rewritten = client.post(
        "/documents/revise",
        headers={"X-Session": one},
        json={"preview": draft, "feedback": "Rewritten"},
    ).json()
    assert rewritten["document_markdown"] == "Rewritten"
    assert rewritten["retrieved_passages"] == draft["retrieved_passages"]
    client.post("/documents/preview", headers={"X-Session": two}, json=payload)
    assert seen[0]["runtimeSessionId"] == seen[1]["runtimeSessionId"]
    assert seen[0]["runtimeSessionId"] != seen[2]["runtimeSessionId"]
    assert len(seen[0]["runtimeSessionId"]) == 36


def test_runtime_health_and_rejects_write_operations():
    client = TestClient(app)
    assert client.get("/ping").json() == {"status": "Healthy"}
    assert (
        client.post("/invocations", json={"operation": "createJiraIssue"}).status_code
        == 422
    )
    assert (
        client.post(
            "/invocations", json={"operation": "revise", "preview": {}}
        ).status_code
        == 422
    )
    assert client.post("/writes/jira", json={}).status_code == 404


@pytest.mark.parametrize(
    "body,content_type,status",
    [
        (b"not-json", "application/json", 200),
        (b"{}", "application/json", 200),
        (b"{}", "text/event-stream", 200),
        (b"{}", "application/json", 500),
    ],
)
def test_invalid_remote_response_closes_stream(body, content_type, status):
    sdk = Mock()
    stream = io.BytesIO(body)
    sdk.invoke_agent_runtime.return_value = {
        "response": stream,
        "contentType": content_type,
        "statusCode": status,
    }
    service = AgentCoreDocumentService(runtime_arn="test", client=sdk)
    with pytest.raises((RuntimeError, ValueError)):
        service.prepare_document_preview("Title", "Source", "short", "DEV")
    assert stream.closed
    sdk.invoke_agent_runtime.assert_called_once()


def test_remote_failure_is_sanitized_and_does_not_fall_back(monkeypatch):
    sdk = Mock()
    sdk.invoke_agent_runtime.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "private AWS detail"}},
        "InvokeAgentRuntime",
    )
    monkeypatch.setattr(config, "DOCUMENT_EXECUTION", "agentcore")
    monkeypatch.setattr(config, "AGENTCORE_RUNTIME_ARN", "test")
    monkeypatch.setattr(
        "integrations.agentcore.client.aws_client", lambda *a, **kw: sdk
    )
    local = Mock(side_effect=AssertionError("Unexpected local fallback"))
    monkeypatch.setattr(
        ConfluenceDocumentOrchestrator, "prepare_document_preview", local
    )
    client = TestClient(api.app)
    session = client.post("/sessions").json()["session"]
    result = client.post(
        "/documents/preview",
        headers={"X-Session": session},
        json={"topic": "Title", "source_content": "Source", "size": "short"},
    )
    assert result.status_code == 502
    assert "private AWS detail" not in result.text
    local.assert_not_called()
