"""
tests/test_document_generator.py — Tests for the Confluence Document Orchestrator.
"""

from unittest.mock import MagicMock
from auth_atlassian import AtlassianAuthManager
from document_generator import ConfluenceDocumentOrchestrator


def test_prepare_document_preview_validation_failure():
    orch = ConfluenceDocumentOrchestrator()
    preview = orch.prepare_document_preview(
        topic="",
        source_content="Short",
        size="medium",
        space="",
    )
    assert preview["success"] is False
    assert preview["stage"] == "validation"
    assert len(preview["errors"]) >= 3


def test_prepare_document_preview_flow(monkeypatch):
    orch = ConfluenceDocumentOrchestrator()

    # Mock the LLM generation call to avoid network calls during unit test
    def mock_gen(*args, **kwargs):
        return {
            "title": kwargs.get("topic", "Test Doc"),
            "content_markdown": "# Test Doc\n\nExecutive summary based on reference [Source 1]. Implementation details [Source 2].",
            "provider": "bedrock",
            "model": "amazon.nova-micro-v1:0",
            "source_passages": kwargs.get("passages", []),
        }

    monkeypatch.setattr("document_generator.generate_confluence_document", mock_gen)

    preview = orch.prepare_document_preview(
        topic="Disaster Recovery Strategy",
        source_content="Passage one outlines RTO and RPO goals of under 1 hour for Tier 1 databases.\n\nPassage two describes warm standby replication to secondary AWS region.",
        size="short",
        space="DEV",
    )

    assert preview["success"] is True
    assert preview["stage"] == "preview"
    assert preview["quality_report"]["has_citations"] is True
    assert [p["id"] for p in preview["retrieved_passages"]] == [1, 2]
    assert preview["retrieved_passages"][1]["content"].startswith("Passage two")


def test_regenerate_and_revise_use_original_sources(monkeypatch):
    mcp = MagicMock()
    orch = ConfluenceDocumentOrchestrator(
        mcp_client=mcp,
        auth_mgr=AtlassianAuthManager(auto_load_saved=False),
    )
    passages = [{"id": 1, "content": "Reference text"}]
    preview = {
        "topic": "Test document",
        "size": "short",
        "space": "DEV",
        "document_markdown": "Original draft",
        "retrieved_passages": passages,
    }
    generate = MagicMock(return_value={
        "content_markdown": "Updated draft [Source 1].",
        "provider": "bedrock",
        "model": "test-model",
    })
    monkeypatch.setattr("document_generator.generate_confluence_document", generate)
    monkeypatch.setattr(
        "document_generator.validate_document_output",
        lambda *_: {"is_valid": True},
    )

    fresh = orch.regenerate_document_preview(preview)
    generate.assert_called_once_with(
        topic="Test document", size="short", space_key="DEV", passages=passages
    )
    generate.reset_mock()
    revised = orch.regenerate_document_preview(preview, "  Shorten the summary.  ")
    generate.assert_called_once_with(
        topic="Test document",
        size="short",
        space_key="DEV",
        passages=passages,
        previous_draft="Original draft",
        revision_feedback="Shorten the summary.",
    )
    assert fresh["document_markdown"] == revised["document_markdown"] == "Updated draft [Source 1]."
    assert preview["document_markdown"] == "Original draft"
    assert not mcp.method_calls


def test_publish_confirmed_document(monkeypatch):
    monkeypatch.setattr("config.AGENT_ENGINE", "legacy")
    orch = ConfluenceDocumentOrchestrator()
    # Enable mock pages in MCP client
    orch.mcp.set_mock_pages([])

    result = orch.publish_confirmed_document(
        topic="Disaster Recovery Strategy",
        document_markdown="# Document text",
        space="DEV",
    )

    assert result["success"] is True
    assert result["status"] == "published"
    assert "https://" in result["page_url"]
    assert result["page_id"]
