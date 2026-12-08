"""Generate grounded document previews and publish confirmed Atlassian writes."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import config
from auth_atlassian import AtlassianAuthManager
from llm_service import generate_confluence_document
from mcp_confluence import ConfluenceMCPClient
from validators import validate_document_output, validate_input

logger = logging.getLogger(__name__)


class ConfluenceDocumentOrchestrator:
    """
    Coordinates document generation and Atlassian MCP publishing.
    """

    def __init__(
        self,
        mcp_client: Optional[ConfluenceMCPClient] = None,
        auth_mgr: Optional[AtlassianAuthManager] = None,
    ) -> None:
        self.auth = auth_mgr or AtlassianAuthManager()
        self.mcp = mcp_client or ConfluenceMCPClient(auth_manager=self.auth)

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

    def publish_confirmed_document(
        self,
        topic: str,
        document_markdown: str,
        space: str,
        parent_page_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create the confirmed Confluence page and return its ID and URL."""
        if config.AGENT_ENGINE == "langchain":
            import json
            from langchain_llm import get_chat_model
            from mcp_tools import build_atlassian_tools, invoke_confirmed_tool_agent

            confluence_tool = build_atlassian_tools(self.mcp)[0]
            publish_res = invoke_confirmed_tool_agent(
                get_chat_model(),
                confluence_tool,
                json.dumps({
                    "title": topic,
                    "content_markdown": document_markdown,
                    "space_key": space,
                    "parent_page_id": parent_page_id or "",
                    "confirmed": True,
                }),
            )
        else:
            publish_res = self.mcp.create_page(
                title=topic,
                content_markdown=document_markdown,
                space_key=space,
                parent_page_id=parent_page_id,
            )

        page_url = publish_res.get("url")
        page_id = publish_res.get("id")

        return {
            "success": True,
            "page_id": page_id,
            "page_url": page_url,
            "space": space,
            "status": "published",
        }

    def create_jira_task(
        self,
        project_key: str,
        summary: str,
        description: str,
        issue_type: str = "Task",
        priority: str = "Medium",
        labels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Validate inputs and publish a new Jira issue via Atlassian MCP.
        """
        from validators import validate_jira_input

        errors = validate_jira_input(
            project_key=project_key,
            summary=summary,
            issue_type=issue_type,
            description=description,
        )
        if errors:
            return {
                "success": False,
                "errors": errors,
            }

        if config.AGENT_ENGINE == "langchain":
            import json
            from langchain_llm import get_chat_model
            from mcp_tools import build_atlassian_tools, invoke_confirmed_tool_agent

            jira_tool = build_atlassian_tools(self.mcp)[1]
            res = invoke_confirmed_tool_agent(
                get_chat_model(),
                jira_tool,
                json.dumps({
                    "project_key": project_key,
                    "summary": summary,
                    "description": description,
                    "issue_type": issue_type,
                    "priority": priority,
                    "labels": labels or [],
                    "confirmed": True,
                }),
            )
        else:
            res = self.mcp.create_jira_issue(
                project_key=project_key,
                summary=summary,
                description=description,
                issue_type=issue_type,
                priority=priority,
                labels=labels,
            )
        return {
            "success": True,
            "issue": res,
        }


