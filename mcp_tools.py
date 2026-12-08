"""LangChain tool-calling bridge for confirmed Atlassian MCP writes."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from mcp_confluence import ConfluenceMCPClient


class ConfluenceWriteInput(BaseModel):
    title: str
    content_markdown: str
    space_key: str
    parent_page_id: str = ""
    confirmed: bool


class JiraWriteInput(BaseModel):
    project_key: str
    summary: str
    description: str = ""
    issue_type: str = "Task"
    priority: str = "Medium"
    labels: List[str] = Field(default_factory=list)
    confirmed: bool


def build_atlassian_tools(client: ConfluenceMCPClient) -> List[StructuredTool]:
    """Build write tools bound to the authenticated MCP client."""
    def create_confluence_page(**kwargs: Any) -> str:
        if kwargs.pop("confirmed", False) is not True:
            raise PermissionError("Confluence writes require explicit user confirmation.")
        return json.dumps(client.create_page(
            title=kwargs["title"],
            content_markdown=kwargs["content_markdown"],
            space_key=kwargs["space_key"],
            parent_page_id=kwargs.get("parent_page_id") or None,
        ))

    def create_jira_issue(**kwargs: Any) -> str:
        if kwargs.pop("confirmed", False) is not True:
            raise PermissionError("Jira writes require explicit user confirmation.")
        return json.dumps(client.create_jira_issue(
            project_key=kwargs["project_key"],
            summary=kwargs["summary"],
            description=kwargs.get("description", ""),
            issue_type=kwargs.get("issue_type", "Task"),
            priority=kwargs.get("priority", "Medium"),
            labels=kwargs.get("labels", []),
        ))

    return [
        StructuredTool.from_function(
            func=create_confluence_page,
            name="create_confluence_page",
            description="Create exactly one Confluence page after explicit user confirmation.",
            args_schema=ConfluenceWriteInput,
        ),
        StructuredTool.from_function(
            func=create_jira_issue,
            name="create_jira_issue",
            description="Create exactly one Jira issue after explicit user confirmation.",
            args_schema=JiraWriteInput,
        ),
    ]


def invoke_confirmed_tool_agent(model: Any, tool: StructuredTool, request: str) -> Dict[str, Any]:
    """Ask the model to call one specific confirmed write tool."""
    response = model.bind_tools([tool]).invoke([
        ("system", "Call the requested tool exactly once with the supplied values. Do not alter values. The user already confirmed this write."),
        ("human", request),
    ])
    tool_calls = getattr(response, "tool_calls", []) or []
    if len(tool_calls) != 1 or tool_calls[0].get("name") != tool.name:
        raise RuntimeError(f"LangChain did not invoke the required MCP tool '{tool.name}'.")
    approved_args = json.loads(request)
    proposed_args = tool_calls[0].get("args")
    if json.dumps(proposed_args, sort_keys=True) != json.dumps(approved_args, sort_keys=True):
        raise RuntimeError("The model changed the approved tool arguments. The write was blocked.")
    return json.loads(tool.invoke(approved_args))
