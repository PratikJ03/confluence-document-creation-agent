from unittest.mock import Mock

from mcp_confluence import ConfluenceMCPClient, _convert_mermaid_blocks_for_confluence


def test_publish_converts_sequence_and_branched_flowchart(monkeypatch):
    source = """Before

```mermaid
sequenceDiagram
    participant DC as Document Creator
    participant API as Confluence API
    DC->>API: Create page request
    API-->>DC: Page created (URL, status)
    Note over DC,API: The page is available after creation
```

```mermaid
flowchart LR
    A[Client] --> B{Valid request?}
    B -->|Yes| C[Create page] --> D[Return URL]
    B -- No --> E[Show error]
    E --> A
```

After"""
    client = ConfluenceMCPClient(auth_manager=Mock(is_authenticated=True))
    monkeypatch.setattr("config.ATLASSIAN_DEFAULT_SPACE_ID", "123")
    call_tool = Mock(return_value={
        "content": [{"type": "text", "text": '{"data":{"content":{"id":"456"}}}'}],
    })
    monkeypatch.setattr(client, "call_tool", call_tool)
    result = client.create_page("Example", source, "DEV")

    assert result["id"] == "456"
    tool_name, arguments = call_tool.call_args.args
    assert tool_name == "createConfluenceContent"
    assert arguments["body"]["format"] == "markdown"
    published = arguments["body"]["value"]
    assert "| 1 | Document Creator | → | Confluence API | Create page request |" in published
    assert "| 2 | Confluence API | ⇢ | Document Creator | Page created (URL, status) |" in published
    assert "| 3 | Document Creator, Confluence API | Note |  | The page is available after creation |" in published
    assert "| Valid request? | → | Create page | Yes |" in published
    assert "| Create page | → | Return URL |  |" in published
    assert "| Valid request? | → | Show error | No |" in published
    assert "| Show error | → | Client |  |" in published
    assert "```mermaid" not in published
    assert published.startswith("Before") and published.endswith("After")


def test_unsupported_diagram_preserves_source_and_ordinary_code():
    diagram = "```mermaid\nsequenceDiagram\n    A->>B: First\n    loop Until ready\n    end\n```"
    code = "````text\n```mermaid\nflowchart LR\nA --> B\n```\n````"
    published = _convert_mermaid_blocks_for_confluence(f"{diagram}\n\n{code}")
    assert "cannot convert" in published
    assert diagram in published
    assert code in published
