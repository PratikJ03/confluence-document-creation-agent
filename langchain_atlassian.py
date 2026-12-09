"""Approval-gated Atlassian writes using LangChain's MCP adapter."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

from typing import Protocol


class AtlassianAuth(Protocol):
    """Provide the current bearer authorization header for an Atlassian session."""

    def get_auth_header(self) -> dict[str, str]: ...


def _has_json_object(content: list) -> bool:
    """Check whether an MCP text block already contains structured output."""
    for block in content:
        if not isinstance(block, dict):
            continue
        try:
            if isinstance(json.loads(block.get("text", "")), dict):
                return True
        except (TypeError, json.JSONDecodeError):
            continue
    return False

_WRITE_TOOLS = {"createConfluenceContent", "createJiraIssue"}


class PendingAtlassianWrite:
    """Hold one interrupted agent run for review in the same app process."""

    def __init__(self, agent: Any, run_config: dict, tool_name: str, arguments: dict,
                 auth: AtlassianAuth, authorization: str):
        self._agent = agent
        self._run_config = run_config
        self._tool_name = tool_name
        self._arguments = deepcopy(arguments)
        self._auth = auth
        self._authorization = authorization
        self._consumed = False

    @property
    def action(self) -> dict:
        return {"name": self._tool_name, "args": deepcopy(self._arguments)}

    async def decide(self, *, approved: bool) -> dict | None:
        """Resume the exact run once and return its MCP result."""
        from langgraph.types import Command
        from langchain_core.messages import ToolMessage

        if type(approved) is not bool:
            raise TypeError("The review decision must be a boolean.")
        if self._consumed:
            raise RuntimeError("This write has already been reviewed.")
        self._consumed = True
        if not approved:
            # Discard the run. Rejection ends the operation rather than inviting
            # the model to propose another write in the same run.
            return None
        if self._auth.get_auth_header().get("Authorization") != self._authorization:
            raise RuntimeError("The Atlassian connection changed. Prepare the write again.")

        result = await self._agent.ainvoke(
            Command(resume={"decisions": [{"type": "approve"}]}),
            config=self._run_config,
            version="v2",
        )
        messages = [
            message for message in result.value.get("messages", [])
            if isinstance(message, ToolMessage) and message.name == self._tool_name
        ]
        if result.interrupts or len(messages) != 1 or messages[0].status != "success":
            raise RuntimeError("The Atlassian write did not return a confirmed tool result.")
        message = messages[0]
        if isinstance(message.content, str):
            content = [{"type": "text", "text": message.content}]
        else:
            content = message.content_blocks
        if isinstance(message.artifact, dict):
            structured = message.artifact.get("structured_content")
            if isinstance(structured, dict) and not _has_json_object(content):
                content = [{"type": "text", "text": json.dumps(structured)}]
        return {"content": content}


async def prepare_atlassian_write(
    *, model: Any, auth: AtlassianAuth, tool_name: str, arguments: dict,
    mcp_url: str | None = None, enabled: bool | None = None,
) -> PendingAtlassianWrite:
    """Discover one Atlassian tool and stop the agent at its approval interrupt."""
    if mcp_url is None or enabled is None:
        import config
        mcp_url = mcp_url if mcp_url is not None else config.ATLASSIAN_MCP_URL
        enabled = enabled if enabled is not None else config.ATLASSIAN_MCP_ENABLED
    from fastmcp import Client
    from langchain.agents import create_agent
    from langchain.agents.middleware import HumanInTheLoopMiddleware
    from langchain_core.messages import ToolMessage
    from langchain_core.tools import StructuredTool
    from langchain.mcp import MCPAdapter
    from langgraph.checkpoint.memory import InMemorySaver

    if tool_name not in _WRITE_TOOLS or not enabled:
        raise ValueError("This Atlassian write is unavailable.")

    authorization = auth.get_auth_header()["Authorization"]
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise RuntimeError("Connect your Atlassian account before preparing a write.")

    approved_arguments = deepcopy(arguments)
    action_ref = uuid4().hex[:12]
    async with MCPAdapter(Client(mcp_url, auth=token)) as adapter:
        tools = [tool for tool in await adapter.list_tools() if tool.name == tool_name]
        if len(tools) != 1:
            raise RuntimeError("The requested Atlassian tool could not be discovered.")
        remote_tool = tools[0]

    async def send_pending_action(reference: str) -> tuple[Any, Any]:
        """Send the saved Atlassian action identified by the review reference."""
        if reference != action_ref:
            raise RuntimeError("The agent selected an unknown action reference.")
        result = await remote_tool.ainvoke({
            "type": "tool_call",
            "name": tool_name,
            "id": uuid4().hex,
            "args": deepcopy(approved_arguments),
        })
        if not isinstance(result, ToolMessage) or result.status != "success":
            raise RuntimeError("Atlassian did not confirm the write.")
        return result.content, result.artifact

    review_tool = StructuredTool.from_function(
        coroutine=send_pending_action,
        name=tool_name,
        response_format="content_and_artifact",
        return_direct=True,
    )
    agent = create_agent(
        model=model,
        tools=[review_tool],
        system_prompt="Request the available Atlassian action exactly once using the supplied reference.",
        middleware=[HumanInTheLoopMiddleware(
            interrupt_on={tool_name: {"allowed_decisions": ["approve", "reject"]}}
        )],
        checkpointer=InMemorySaver(),
    )

    run_config = {"configurable": {"thread_id": uuid4().hex}}
    proposal = await agent.ainvoke(
        {"messages": [{"role": "user", "content": f"Review action reference {action_ref}."}]},
        config=run_config,
        version="v2",
    )
    interrupts = proposal.interrupts
    actions = interrupts[0].value.get("action_requests", []) if len(interrupts) == 1 else []
    if len(actions) != 1 or actions[0].get("name") != tool_name:
        raise RuntimeError("The agent did not pause for the expected Atlassian action.")
    if actions[0].get("args") != {"reference": action_ref}:
        raise RuntimeError("The agent selected an unknown action reference.")
    return PendingAtlassianWrite(agent, run_config, tool_name, approved_arguments, auth, authorization)
