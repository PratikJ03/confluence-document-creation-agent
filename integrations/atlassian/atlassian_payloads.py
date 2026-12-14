"""Prepare Atlassian tool arguments and interpret confirmed results."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional

from backend import config

logger = logging.getLogger(__name__)


def _diagram_table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    def escape_cell(value: str) -> str:
        return re.sub(r"([\\|`*_\[\]<>~])", r"\\\1", value)

    lines = [headers, ("---",) * len(headers), *rows]
    return "\n\n" + "\n".join(
        "| " + " | ".join(map(escape_cell, line)) + " |" for line in lines
    ) + "\n\n"


def _sequence_table(lines: list[str]) -> str | None:
    participants = {}
    messages = []
    for line in lines:
        declaration = re.fullmatch(r"(?:participant|actor)\s+(\w+)(?:\s+as\s+(.+))?", line)
        if declaration:
            key, label = declaration.groups()
            participants[key] = label or key
            continue
        note = re.fullmatch(
            r"Note\s+(?:over|left of|right of)\s+(\w+(?:\s*,\s*\w+)*)\s*:\s*(.+)",
            line, re.IGNORECASE,
        )
        if note:
            actors, description = note.groups()
            messages.append((actors, "", "", description))
            continue
        message = re.fullmatch(r"(\w+)\s*(--?>>?)\s*[+-]?(\w+)\s*:\s*(.+)", line)
        if not message:
            return None
        messages.append(message.groups())

    rows = [
        (str(step), ", ".join(participants.get(actor.strip(), actor.strip()) for actor in sender.split(",")),
         ("⇢" if arrow.startswith("--") else "→") if arrow else "Note",
         participants.get(recipient, recipient), message)
        for step, (sender, arrow, recipient, message) in enumerate(messages, 1)
    ]
    return _diagram_table(("Step", "From", "Arrow", "To", "Message"), rows) if rows else None


_FLOW_NODE = r'(\w+)(?:\s*(?:\[([^\]]+)\]|\(([^()]+)\)|\{([^{}]+)\}))?'
_FLOW_EDGE = re.compile(
    r'\s*(-->|-\.->|==>)\s*(?:\|([^|]+)\|\s*)?|\s*--\s+([^\[\]{}\r\n]+?)\s+-->\s*'
)


def _flowchart_table(lines: list[str]) -> str | None:
    labels = {}
    edges = []
    connected_nodes = set()
    for line in lines:
        parts = _FLOW_EDGE.split(line)
        nodes = []
        for part in parts[::4]:
            node = re.fullmatch(_FLOW_NODE, part.strip())
            if not node:
                return None
            key, *label_options = node.groups()
            label = next((label for label in label_options if label), None)
            if label:
                labels[key] = label.strip().strip('"')
            nodes.append(key)
        for source, target, arrow, pipe_label, inline_label in zip(
            nodes, nodes[1:], parts[1::4], parts[2::4], parts[3::4]
        ):
            connected_nodes.update((source, target))
            edges.append((source, target, arrow or "-->", (pipe_label or inline_label or "").strip().strip('"')))
        if len(nodes) == 1:
            labels.setdefault(nodes[0], nodes[0])

    if not edges or labels.keys() - connected_nodes:
        return None
    rows = [
        (labels.get(source, source), "⇢" if arrow == "-.->" else "→",
         labels.get(target, target), label)
        for source, target, arrow, label in edges
    ]
    return _diagram_table(("From", "Arrow", "To", "Condition"), rows)


def _convert_mermaid_blocks_for_confluence(markdown: str) -> str:
    """Publish supported Mermaid diagrams as tables within the MCP Markdown body."""
    fences = re.compile(
        r"^(?P<fence>`{3,}|~{3,})(?P<info>[^\r\n]*)\r?\n"
        r"(?P<body>.*?)^(?P=fence)[ \t]*(?=\r?$|\n)",
        re.MULTILINE | re.DOTALL,
    )

    def replace(match: re.Match[str]) -> str:
        if match["info"].strip().lower() != "mermaid":
            return match[0]
        lines = [
            line.strip() for line in match["body"].splitlines()
            if line.strip() and not line.lstrip().startswith("%%")
        ]
        if lines:
            header, *body = lines
            if header == "sequenceDiagram":
                table = _sequence_table(body)
                if table:
                    return table
            if re.fullmatch(r"(?:flowchart|graph)(?:\s+(?:TB|TD|BT|LR|RL))?", header):
                table = _flowchart_table(body)
                if table:
                    return table
        return "\n\n> This Mermaid diagram uses syntax that the publisher cannot convert. Source follows.\n\n" + match[0]

    return fences.sub(replace, markdown)


class AtlassianPayloads:
    """Build and parse the payloads used by approval-gated Atlassian tools."""

    @staticmethod
    def _extract_json_content(result: Dict[str, Any]) -> Dict[str, Any]:
        """Extract the first JSON object returned in an MCP text content block."""
        content_list = result.get("content", [])
        if not isinstance(content_list, list):
            return {}
        for block in content_list:
            if not isinstance(block, dict):
                continue
            text = block.get("text", "")
            if not text:
                continue
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except (TypeError, json.JSONDecodeError):
                continue
        return {}

    @staticmethod
    def page_arguments(title: str, content_markdown: str, parent_page_id: Optional[str] = None) -> dict:
        # cloudId = the Atlassian site URL (proven working pattern)
        cloud_id = config.ATLASSIAN_SITE_URL
        if not cloud_id:
            raise RuntimeError("ATLASSIAN_SITE_URL is not configured.")

        # Build parent destination
        # Uses numeric spaceId (e.g. "65679"), NOT space key
        if parent_page_id:
            parent_dest: Dict[str, Any] = {"parentContentId": str(parent_page_id)}
        else:
            # Use the configured numeric space ID
            space_id = config.ATLASSIAN_DEFAULT_SPACE_ID
            if not space_id:
                raise RuntimeError(
                    "ATLASSIAN_DEFAULT_SPACE_ID is not configured. "
                    "Set the numeric Confluence space ID in .env."
                )
            parent_dest = {"spaceId": str(space_id)}

        # Build the createConfluenceContent arguments
        # Key: body format is "markdown" (NOT html storage format)
        confluence_markdown = _convert_mermaid_blocks_for_confluence(content_markdown)
        arguments: Dict[str, Any] = {
            "cloudId": cloud_id,
            "parent": parent_dest,
            "contentType": "page",
            "title": title.strip(),
            "body": {
                "format": "markdown",
                "value": confluence_markdown,
            },
        }
        return arguments

    @staticmethod
    def page_result(result: dict, title: str, space_key: str, cloud_id: str) -> dict:
        content_data = AtlassianPayloads._extract_json_content(result)

        data = content_data.get("data", {})
        page = data.get("content", {}) if isinstance(data, dict) else {}
        if not isinstance(page, dict):
            page = {}

        page_id = (
            page.get("id")
            or data.get("id")
            or content_data.get("id")
            or content_data.get("pageId")
        )
        page_url = (
            page.get("url")
            or page.get("webUrl")
            or data.get("url")
            or data.get("webUrl")
            or content_data.get("url")
            or content_data.get("webUrl")
        )

        # Atlassian may return a relative webUrl plus baseUrl.
        if page_url and page_url.startswith("/"):
            base_url = page.get("baseUrl") or data.get("baseUrl") or cloud_id
            page_url = f"{str(base_url).rstrip('/')}{page_url}"

        if not page_url and page_id:
            page_url = f"{cloud_id}/wiki/spaces/{space_key}/pages/{page_id}"

        if not page_id:
            logger.warning("MCP response did not contain page ID or URL: %s", result)
            raise RuntimeError(
                "Atlassian MCP returned success without a Confluence page ID. "
                "The page was not confirmed as created; check the MCP response and logs."
            )

        return {
            "id": page_id or "created",
            "title": title,
            "space_key": space_key,
            "url": page_url,
            "status": "published",
        }

    # ── Jira Issue Operations ──────────────────────────────────────────────────

    @staticmethod
    def jira_arguments(project_key, summary, description, issue_type, priority, labels) -> dict:
        cloud_id = config.ATLASSIAN_SITE_URL
        if not cloud_id:
            raise RuntimeError("ATLASSIAN_SITE_URL is not configured.")

        arguments: Dict[str, Any] = {
            "cloudId": cloud_id,
            "projectKey": project_key.strip().upper(),
            "summary": summary.strip(),
            "issueType": issue_type,
            "description": description or "",
            "contentFormat": "markdown",
            "priority": priority,
        }
        if labels:
            arguments["labels"] = [l.strip() for l in labels if l.strip()]
        return arguments

    @staticmethod
    def jira_result(result: dict, arguments: dict) -> dict:
        cloud_id = arguments["cloudId"]
        content_data = AtlassianPayloads._extract_json_content(result)

        issue_key = (
            content_data.get("data", {}).get("key")
            or content_data.get("key")
            or content_data.get("issueKey")
        )
        issue_url = (
            content_data.get("data", {}).get("url")
            or content_data.get("url")
            or content_data.get("self")
        )

        if not issue_url and issue_key:
            issue_url = f"{cloud_id}/browse/{issue_key}"

        if not issue_key and not issue_url:
            logger.warning("MCP response did not contain issue key or URL: %s", result)
            issue_url = f"{cloud_id}/jira/your-work"

        return {
            "key": issue_key or "created",
            "summary": arguments["summary"],
            "project_key": arguments["projectKey"],
            "issue_type": arguments["issueType"],
            "priority": arguments["priority"],
            "url": issue_url,
            "status": "created",
        }

