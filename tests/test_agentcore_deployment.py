from unittest.mock import Mock
import pytest
from deployment.agentcore.deploy import deploy


@pytest.mark.parametrize("existing", [False, True])
def test_deployment_creates_or_updates_and_waits_for_ready(monkeypatch, existing):
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [
        {
            "agentRuntimes": (
                [
                    {
                        "agentRuntimeName": "document_agent_dev",
                        "agentRuntimeId": "runtime-id",
                    }
                ]
                if existing
                else []
            )
        }
    ]
    client.create_agent_runtime.return_value = {
        "agentRuntimeId": "runtime-id",
        "agentRuntimeVersion": "2",
    }
    client.update_agent_runtime.return_value = {
        "agentRuntimeId": "runtime-id",
        "agentRuntimeVersion": "2",
    }
    client.get_agent_runtime.side_effect = [
        {"status": "UPDATING"},
        {
            "status": "READY",
            "agentRuntimeArn": "arn:test",
            "agentRuntimeId": "runtime-id",
            "agentRuntimeVersion": "2",
        },
    ]
    sleep = Mock()
    monkeypatch.setattr("deployment.agentcore.deploy.time.sleep", sleep)
    result = deploy(
        client,
        name="document_agent_dev",
        image="registry/repo:sha",
        role="arn:role",
        model="model",
        max_tokens=4096,
    )
    call = client.update_agent_runtime if existing else client.create_agent_runtime
    call.assert_called_once()
    assert call.call_args.kwargs["environmentVariables"] == {
        "BEDROCK_MODEL_ID": "model",
        "BEDROCK_MAX_TOKENS": "4096",
    }
    assert result["agentRuntimeArn"] == "arn:test"
    sleep.assert_called_once()


def test_failed_deployment_does_not_report_ready():
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [{"agentRuntimes": []}]
    client.create_agent_runtime.return_value = {
        "agentRuntimeId": "runtime-id",
        "agentRuntimeVersion": "1",
    }
    client.get_agent_runtime.return_value = {"status": "CREATE_FAILED"}
    with pytest.raises(RuntimeError, match="deployment failed"):
        deploy(
            client,
            name="document_agent_dev",
            image="image",
            role="role",
            model="model",
            max_tokens=4096,
        )


def test_deployment_passes_shared_approval_table():
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [{"agentRuntimes": []}]
    client.create_agent_runtime.return_value = {
        "agentRuntimeId": "runtime-id",
        "agentRuntimeVersion": "1",
    }
    client.get_agent_runtime.return_value = {
        "status": "READY",
        "agentRuntimeArn": "arn:test",
        "agentRuntimeId": "runtime-id",
        "agentRuntimeVersion": "1",
    }
    deploy(
        client,
        name="document_agent_dev",
        image="image",
        role="role",
        model="model",
        max_tokens=4096,
        approval_table="approval-table",
    )
    assert (
        client.create_agent_runtime.call_args.kwargs["environmentVariables"][
            "AGENTCORE_APPROVAL_TABLE"
        ]
        == "approval-table"
    )
