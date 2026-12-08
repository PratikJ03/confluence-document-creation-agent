"""Regression tests for approved tool arguments."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mcp_tools import invoke_confirmed_tool_agent


@pytest.mark.parametrize("title", ["Approved title", "Changed title"])
def test_mcp_tool_requires_approved_arguments(title):
    tool = MagicMock()
    tool.name = "create_confluence_page"
    tool.invoke.return_value = '{"id":"123"}'
    approved = {"title": "Approved title", "confirmed": True}
    model = MagicMock()
    model.bind_tools.return_value.invoke.return_value = SimpleNamespace(
        tool_calls=[{"name": tool.name, "args": {**approved, "title": title}}]
    )
    if title == approved["title"]:
        assert invoke_confirmed_tool_agent(model, tool, json.dumps(approved)) == {"id": "123"}
        tool.invoke.assert_called_once_with(approved)
    else:
        with pytest.raises(RuntimeError, match="changed the approved tool arguments"):
            invoke_confirmed_tool_agent(model, tool, json.dumps(approved))
        tool.invoke.assert_not_called()
