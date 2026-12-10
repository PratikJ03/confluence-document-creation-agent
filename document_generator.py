"""Generate grounded document previews and publish confirmed Atlassian writes."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from auth_atlassian import AtlassianAuthManager
from llm_service import generate_confluence_document
from atlassian_payloads import AtlassianPayloads
from validators import validate_document_output, validate_input

logger = logging.getLogger(__name__)


class ConfluenceDocumentOrchestrator:
    """
    Coordinates document generation and Atlassian MCP publishing.
    """

    def __init__(
        self,
        mcp_client: Optional[AtlassianPayloads] = None,
        auth_mgr: Optional[AtlassianAuthManager] = None,
    ) -> None:
        self.auth = auth_mgr or AtlassianAuthManager()
        self.mcp = mcp_client or AtlassianPayloads()

    def prepare_document_preview(
        self,
        topic: str,
        source_content: str,
        size: str,
        space: str,
        parent_page_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Validate input, prepare source passages, and generate a reviewable draft.
        """
        # Step 1: Input Validation
        validation_errors = validate_input(topic, source_content, size, space)
        if validation_errors:
            return {
                "success": False,
                "stage": "validation",
                "errors": validation_errors,
            }

        notes = source_content.replace("\r\n", "\n").replace("\r", "\n")
        paragraphs = (part.strip() for part in notes.split("\n\n"))
        passages = [
            {"id": index, "content": paragraph}
            for index, paragraph in enumerate(filter(None, paragraphs), start=1)
        ]

        return self._generate_preview({
            "success": True,
            "stage": "preview",
            "topic": topic,
            "size": size,
            "space": space,
            "parent_page_id": parent_page_id,
            "retrieved_passages": passages,
        })

    def regenerate_document_preview(
        self, preview: Dict[str, Any], feedback: str = ""
    ) -> Dict[str, Any]:
        """Reuse the original source passages, optionally revising the current draft."""
        return self._generate_preview(preview, feedback.strip())

    def _generate_preview(
        self, preview: Dict[str, Any], feedback: str = ""
    ) -> Dict[str, Any]:
        topic = preview["topic"]
        size = preview["size"]
        space = preview["space"]
        retrieved_passages = preview["retrieved_passages"]
        revision = {}
        if feedback:
            revision = {
                "previous_draft": preview["document_markdown"],
                "revision_feedback": feedback,
            }

        llm_result = generate_confluence_document(
            topic=topic,
            passages=retrieved_passages,
            size=size,
            space_key=space,
            **revision,
        )

        doc_markdown = llm_result["content_markdown"]
        if not doc_markdown.strip():
            raise RuntimeError("The model returned an empty document.")

        # Step 6: Validate output length and source coverage. If the model
        # reaches its output limit or stops mid-section, make one grounded
        # revision request before showing the preview to the user.
        quality_report = validate_document_output(doc_markdown, size, retrieved_passages)
        if not feedback and not quality_report["is_valid"]:
            logger.warning(
                "Initial document failed quality checks; requesting one complete revision: %s",
                quality_report["warnings"],
            )
            revised_result = generate_confluence_document(
                topic=topic,
                passages=retrieved_passages,
                size=size,
                space_key=space,
                previous_draft=doc_markdown,
            )
            revised_markdown = revised_result["content_markdown"]
            revised_quality = validate_document_output(
                revised_markdown, size, retrieved_passages
            )
            # Keep the revision only when it improves the quality report.
            if revised_markdown.strip() and revised_quality["word_count"] >= quality_report["word_count"] and (
                revised_quality["is_valid"] or not quality_report["is_valid"]
            ):
                llm_result = revised_result
                doc_markdown = revised_markdown
                quality_report = revised_quality

        # Step 7: Return preview payload for user confirmation
        return {
            **preview,
            "document_markdown": doc_markdown,
            "quality_report": quality_report,
            "provider": llm_result.get("provider"),
            "model": llm_result.get("model"),
        }

