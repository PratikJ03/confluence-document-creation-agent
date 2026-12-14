from unittest.mock import Mock
import pytest
from botocore.exceptions import ClientError
from deployment.agentcore.release import release
from deployment.agentcore.deploy import deploy
from deployment.agentcore.smoke import smoke
from deployment.agentcore.log_retention import configure


def control():
    client = Mock()
    client.get_agent_runtime.return_value = {
        "status": "READY",
        "agentRuntimeVersion": "3",
    }
    return client


def test_promotion_records_previous_version_and_checks_exact_candidate():
    client = control()
    client.get_agent_runtime_endpoint.side_effect = [
        {"status": "READY", "targetVersion": "2"},
        {"status": "READY", "targetVersion": "3"},
    ]
    result = release(client, "runtime-id", "3", "2")
    assert result["previousVersion"] == "2" and result["targetVersion"] == "3"
    client.get_agent_runtime.assert_called_once_with(
        agentRuntimeId="runtime-id", agentRuntimeVersion="3"
    )
    client.update_agent_runtime_endpoint.assert_called_once_with(
        agentRuntimeId="runtime-id", endpointName="production", agentRuntimeVersion="3"
    )


def test_first_promotion_requires_explicit_none():
    client = control()
    client.get_agent_runtime_endpoint.side_effect = [
        ClientError(
            {"Error": {"Code": "ResourceNotFoundException"}}, "GetAgentRuntimeEndpoint"
        ),
        {"status": "READY", "targetVersion": "3"},
    ]
    assert release(client, "id", "3", "none")["previousVersion"] == "none"
    client.create_agent_runtime_endpoint.assert_called_once()


def test_rollback_refuses_changed_release():
    client = control()
    client.get_agent_runtime_endpoint.return_value = {
        "status": "READY",
        "targetVersion": "4",
    }
    with pytest.raises(RuntimeError, match="version changed"):
        release(client, "id", "3", "2")
    client.update_agent_runtime_endpoint.assert_not_called()


def test_unready_candidate_is_not_promoted():
    client = control()
    client.get_agent_runtime.return_value = {
        "status": "UPDATING",
        "agentRuntimeVersion": "3",
    }
    with pytest.raises(RuntimeError, match="not ready"):
        release(client, "id", "3", "2")
    client.update_agent_runtime_endpoint.assert_not_called()


def test_production_rejects_mutable_image_tag():
    client = control()
    with pytest.raises(ValueError, match="immutable"):
        deploy(
            client,
            name="agent",
            image="registry/repo:latest",
            role="role",
            model="model",
            max_tokens=4096,
            production=True,
        )
    client.create_agent_runtime.assert_not_called()


def test_smoke_quality_failure_blocks_promotion_without_writes():
    client = Mock()
    client.prepare_document_preview.return_value = {
        "success": True,
        "document_markdown": "Draft",
        "quality_report": {"is_valid": False},
    }
    with pytest.raises(RuntimeError, match="quality"):
        smoke(client)
    client.regenerate_document_preview.assert_not_called()
    client.execute_write.assert_not_called()


def test_log_retention_only_touches_target_runtime():
    client = Mock()
    client.get_paginator.return_value.paginate.return_value = [
        {
            "logGroups": [
                {"logGroupName": "/aws/bedrock-agentcore/runtimes/agent-id-DEFAULT"},
                {"logGroupName": "/aws/bedrock-agentcore/runtimes/other-id-DEFAULT"},
            ]
        }
    ]
    assert configure(client, "agent-id") == 1
    client.put_retention_policy.assert_called_once_with(
        logGroupName="/aws/bedrock-agentcore/runtimes/agent-id-DEFAULT",
        retentionInDays=30,
    )


def test_failed_endpoint_change_preserves_rollback_plan(tmp_path):
    import json

    client = control()
    client.get_agent_runtime_endpoint.return_value = {
        "status": "READY",
        "targetVersion": "2",
    }
    client.update_agent_runtime_endpoint.side_effect = RuntimeError(
        "control-plane failure"
    )
    manifest = tmp_path / "release-plan.json"
    with pytest.raises(RuntimeError, match="control-plane failure"):
        release(client, "runtime-id", "3", "2", manifest_path=manifest)
    plan = json.loads(manifest.read_text())
    assert plan["previousVersion"] == "2" and plan["targetVersion"] == "3"
