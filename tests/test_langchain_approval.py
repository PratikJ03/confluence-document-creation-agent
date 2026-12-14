import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from integrations.atlassian.langchain_atlassian import prepare_atlassian_write


class ToolCallingModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.parametrize("decision", ["approve", "reject", "unknown reference"])
@pytest.mark.parametrize("name", ["createJiraIssue", "createConfluenceContent"])
def test_agent_waits_for_approval(monkeypatch, decision, name):
    from langchain import mcp

    send = AsyncMock(return_value='{"key":"KAN-123"}')
    original = "# Example\n\n" + "Exact markdown [Source 1].\n" * 500
    run_id = UUID("a1b2c3d4-1234-5678-1234-567812345678")
    monkeypatch.setattr("integrations.atlassian.langchain_atlassian.uuid4", lambda: run_id)

    async def create_issue(summary: str) -> str:
        """Create a Jira issue."""
        return await send(summary)

    tool = StructuredTool.from_function(coroutine=create_issue, name=name)
    adapter = AsyncMock()
    adapter.__aenter__.return_value = adapter
    adapter.list_tools.return_value = [tool]
    monkeypatch.setattr(mcp, "MCPAdapter", Mock(return_value=adapter))
    monkeypatch.setattr("backend.config.ATLASSIAN_MCP_ENABLED", True)
    model = ToolCallingModel(responses=[AIMessage(
        content="",
        tool_calls=[{
            "name": tool.name,
            "args": {"reference": "wrong" if decision == "unknown reference" else run_id.hex[:12]},
            "id": "call-1",
        }],
    )])
    auth = Mock()
    auth.get_auth_header.return_value = {"Authorization": "Bearer test-token"}
    arguments = {"summary": original}
    request = prepare_atlassian_write(model=model, auth=auth, tool_name=tool.name, arguments=arguments)
    if decision == "unknown reference":
        with pytest.raises(RuntimeError, match="unknown action reference"):
            asyncio.run(request)
        send.assert_not_awaited()
        return
    pending = asyncio.run(request)
    assert pending.action == {"name": tool.name, "args": {"summary": original}}
    arguments["summary"] = "Changed after preparation"
    send.assert_not_awaited()

    result = asyncio.run(pending.decide(approved=decision == "approve"))
    if decision == "approve":
        send.assert_awaited_once_with(original)
        assert result["content"][0]["text"] == '{"key":"KAN-123"}'
    else:
        send.assert_not_awaited()
        assert result is None
    with pytest.raises(RuntimeError, match="already been reviewed"):
        asyncio.run(pending.decide(approved=True))
