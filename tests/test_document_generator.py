"""
tests/test_document_generator.py — Tests for the Confluence Document Orchestrator.
"""

from unittest.mock import MagicMock
import pytest
from auth_atlassian import AtlassianAuthManager
from document_generator import ConfluenceDocumentOrchestrator
from llm_service import ContentSafetyError
from mcp_confluence import ConfluenceMCPClient
from opensearch_service import OpenSearchService


@pytest.fixture(autouse=True)
def mock_moderation(monkeypatch):
    moderation = MagicMock()
    monkeypatch.setattr("document_generator.check_document_safety", moderation)
    return moderation


def test_blocked_source_is_not_indexed_or_generated(monkeypatch, mock_moderation):
    orch = ConfluenceDocumentOrchestrator(opensearch_svc=MagicMock())
    generate = MagicMock()
    monkeypatch.setattr("document_generator.generate_confluence_document", generate)
    mock_moderation.side_effect = ContentSafetyError("Blocked")
    with pytest.raises(ContentSafetyError):
        orch.prepare_document_preview(
            "Test document", "Reference notes about the workflow. " * 8, "short", "DEV"
        )
    orch.opensearch.index_source_content.assert_not_called()
    generate.assert_not_called()


def test_blocked_revision_is_not_returned(monkeypatch, mock_moderation):
    orch = ConfluenceDocumentOrchestrator()
    monkeypatch.setattr(
        "document_generator.generate_confluence_document",
        lambda **_: {"content_markdown": "Draft marked unsafe by the classifier"},
    )
    mock_moderation.side_effect = [None, ContentSafetyError("Blocked")]
    preview = {
        "topic": "Workflow", "space": "DEV", "size": "short",
        "retrieved_passages": [{"id": 1, "content": "Reference text"}],
        "document_markdown": "Original draft",
    }
    with pytest.raises(ContentSafetyError):
        orch.regenerate_document_preview(preview, "Shorten the draft")
    assert preview["document_markdown"] == "Original draft"


def test_blocked_document_is_not_published(mock_moderation):
    mcp = MagicMock()
    orch = ConfluenceDocumentOrchestrator(mcp_client=mcp)
    mock_moderation.side_effect = ContentSafetyError("Blocked")
    with pytest.raises(ContentSafetyError):
        orch.publish_confirmed_document("Test document", "Screened text", "DEV")
    mcp.create_page.assert_not_called()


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
    assert len(preview["retrieved_passages"]) > 0


def test_regenerate_and_revise_use_original_sources(monkeypatch):
    opensearch = MagicMock()
    mcp = MagicMock()
    orch = ConfluenceDocumentOrchestrator(
        opensearch_svc=opensearch,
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
    assert not opensearch.method_calls
    assert not mcp.method_calls


def test_publish_confirmed_document(monkeypatch):
    orch = ConfluenceDocumentOrchestrator()
    # Enable mock pages in MCP client
    orch.mcp.set_mock_pages([])

    result = orch.publish_confirmed_document(
        topic="Disaster Recovery Strategy",
        document_markdown="# Document text",
        space="DEV",
    )

    assert result["success"] is True
    assert result["status"] == "published_and_indexed"
    assert "https://" in result["page_url"]
    assert result["opensearch_doc_id"] is not None
