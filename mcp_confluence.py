"""
mcp_confluence.py — Atlassian Model Context Protocol (MCP) Client for Confluence operations.

Handles:
- Connecting to official Atlassian Rovo MCP v2 endpoint (https://mcp.atlassian.com/v2/mcp).
- Creating Confluence pages via MCP JSON-RPC tool calls (`createConfluenceContent`).
- Session management with initialize → notifications/initialized → tool calls.
- Mock mode support for offline testing and dev runs.

Connection technique adapted from a proven working implementation against the same
Atlassian site (lay-shah.atlassian.net).
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import config
from auth_atlassian import AtlassianAuthManager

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


class ConfluenceMCPClient:
    """
    MCP Client specialized for Confluence document creation and publishing.

    Key implementation details (matching the proven working pattern):
    - cloudId = the Atlassian site URL (e.g. "https://lay-shah.atlassian.net"), NOT a UUID
    - parent = {"spaceId": "<numeric-space-id>"}, NOT a spaceKey string
    - body = {"format": "markdown", "value": content}, NOT HTML storage format
    - Session lifecycle: initialize → notifications/initialized → tools/call
    """

    def __init__(
        self,
        server_url: Optional[str] = None,
        auth_manager: Optional[AtlassianAuthManager] = None,
    ) -> None:
        self.server_url = server_url or config.ATLASSIAN_MCP_URL
        self.auth = auth_manager or AtlassianAuthManager()
        self.enabled = config.is_atlassian_mcp_enabled()
        self._session_id: Optional[str] = None
        self._request_counter: int = 0
        self._mock_pages: List[Dict[str, Any]] = []
        self._mock_mode = False

    def set_mock_pages(self, pages: List[Dict[str, Any]]) -> None:
        """Allow unit tests to mock page existence without network access."""
        self._mock_pages = pages
        self._mock_mode = True

    # ── Low-level MCP transport ───────────────────────────────────────────────

    def _get_headers(self) -> Dict[str, str]:
        """Build request headers including Bearer token and optional session ID."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **self.auth.get_auth_header(),
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _next_id(self) -> int:
        self._request_counter += 1
        return self._request_counter

    def _send_jsonrpc(
        self,
        method: str,
        params: Dict[str, Any],
        *,
        expect_response: bool = True,
    ) -> Dict[str, Any]:
        """
        Send a JSON-RPC 2.0 request to the Atlassian MCP v2 endpoint.
        Parses SSE `data:` lines from the response body.
        """
        if not self.auth.is_authenticated:
            raise RuntimeError("Atlassian authentication required. Please connect in sidebar.")

        payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        # Notifications (no "id") don't expect a response body
        if expect_response:
            payload["id"] = self._next_id()

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.server_url, data=data, headers=self._get_headers())

        try:
            with urllib.request.urlopen(req, timeout=config.ATLASSIAN_MCP_TIMEOUT_SECONDS) as resp:
                # Capture session ID from response header
                new_session_id = resp.headers.get("Mcp-Session-Id")
                if new_session_id:
                    self._session_id = new_session_id

                raw_body = resp.read().decode("utf-8", errors="ignore")

                if not expect_response:
                    return {}

                # Parse SSE format: look for "data:" lines containing JSON
                return self._parse_sse(raw_body)

        except urllib.error.HTTPError as exc:
            error_body = ""
            try:
                error_body = exc.read().decode("utf-8", errors="ignore")
            except Exception:
                pass

            # Parse MCP-level error from 403 body
            if error_body:
                try:
                    err_json = json.loads(error_body)
                    err_msg = err_json.get("error", {}).get("message", "")
                    if err_msg:
                        raise RuntimeError(
                            f"Atlassian MCP error ({exc.code}): {err_msg}"
                        ) from exc
                except (json.JSONDecodeError, AttributeError):
                    pass

            self.auth.handle_auth_error(exc.code, exc.reason)
            raise RuntimeError(
                f"Atlassian MCP HTTP {exc.code}: {error_body[:300] or exc.reason}"
            ) from exc

    @staticmethod
    def _parse_sse(resp_text: str) -> Dict[str, Any]:
        """Parse Server-Sent Events response from Atlassian MCP."""
        for line in resp_text.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw.startswith(("{", "[")):
                    return json.loads(raw)
        # Fallback: try parsing entire body as plain JSON
        try:
            return json.loads(resp_text)
        except (json.JSONDecodeError, TypeError):
            return {}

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

    # ── MCP Session Lifecycle ─────────────────────────────────────────────────

    def _initialize_session(self) -> None:
        """
        Perform the MCP session handshake:
        1. Send `initialize` request → capture Mcp-Session-Id from response header
        2. Send `notifications/initialized` notification
        """
        # Step 1: Initialize
        self._session_id = None  # Force fresh session
        self._send_jsonrpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {
                    "name": "Confluence-Document-Creation-Agent",
                    "version": "1.0.0",
                },
            },
        )
        logger.info("MCP session initialized (session_id=%s)", self._session_id)

        # Step 2: Send initialized notification (no response expected)
        self._send_jsonrpc(
            "notifications/initialized",
            {},
            expect_response=False,
        )

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Call an MCP tool by name with given arguments.
        Handles session initialization automatically.
        """
        # Ensure session is active
        if not self._session_id:
            self._initialize_session()

        resp = self._send_jsonrpc("tools/call", {"name": name, "arguments": arguments})
        result = resp.get("result", {})

        # Check for MCP-level errors in the tool result
        if result.get("isError"):
            content_list = result.get("content", [])
            err_text = ""
            for block in content_list:
                if isinstance(block, dict) and block.get("type") == "text":
                    err_text = block.get("text", "")
                    break
            raise RuntimeError(f"MCP tool '{name}' returned error: {err_text}")

        return result

    # ── Confluence Page Creation ──────────────────────────────────────────────

    @staticmethod
    def page_arguments(title: str, content_markdown: str, parent_page_id: Optional[str] = None) -> dict:
        # cloudId = the Atlassian site URL (proven working pattern)
        cloud_id = config.ATLASSIAN_SITE_URL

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

    def create_page(
        self,
        title: str,
        content_markdown: str,
        space_key: str,
        parent_page_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Publish a new Confluence page via Atlassian MCP.

        Uses the proven working pattern:
        - cloudId = site URL (e.g. "https://lay-shah.atlassian.net")
        - parent = {"spaceId": "<numeric>"} or {"parentContentId": "<id>"}
        - body = {"format": "markdown", "value": <content>}
        - contentType = "page"
        """
        if not self.enabled:
            raise RuntimeError("Atlassian MCP is disabled in configuration.")

        # Mock mode for testing
        if self._mock_mode:
            mock_id = f"mock-page-{len(self._mock_pages) + 101}"
            mock_url = f"https://atlassian.net/wiki/spaces/{space_key}/pages/{mock_id}/{title.replace(' ', '+')}"
            res = {
                "id": mock_id,
                "title": title,
                "space_key": space_key,
                "url": mock_url,
                "status": "created (mock)",
            }
            self._mock_pages.append(res)
            return res

        if not self.auth.is_authenticated:
            raise RuntimeError(
                "Atlassian is not authenticated. Connect a valid OAuth session before publishing."
            )

        arguments = self.page_arguments(title, content_markdown, parent_page_id)
        cloud_id = arguments["cloudId"]
        parent_dest = arguments["parent"]

        logger.info(
            "Creating Confluence page '%s' in space ID %s via MCP (cloudId=%s)",
            title,
            parent_dest.get("spaceId", parent_dest.get("parentContentId")),
            cloud_id,
        )

        try:
            result = self.call_tool("createConfluenceContent", arguments)
        except RuntimeError as exc:
            msg = str(exc)
            if "scope" in msg.lower() or "re-authorize" in msg.lower():
                raise RuntimeError(
                    "Atlassian MCP requires additional OAuth scopes. "
                    "Run `atlassian-mcp-auth clear` then `atlassian-mcp-auth login` "
                    "to re-authorize with full write scopes."
                ) from exc
            raise RuntimeError(f"Confluence page creation failed: {exc}") from exc

        return self.page_result(result, title, space_key, cloud_id)

    @staticmethod
    def page_result(result: dict, title: str, space_key: str, cloud_id: str) -> dict:
        content_data = ConfluenceMCPClient._extract_json_content(result)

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

    def create_jira_issue(
        self,
        project_key: str,
        summary: str,
        description: str,
        issue_type: str = "Task",
        priority: str = "Medium",
        labels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Create a new issue on the specified Jira project via Atlassian MCP.
        Uses the official 'createJiraIssue' tool.
        """
        if not self.enabled:
            raise RuntimeError("Atlassian MCP is disabled in configuration.")

        # Mock mode for testing
        if self._mock_mode:
            mock_key = f"{project_key}-10{len(self._mock_pages) + 1}"
            mock_url = f"{config.ATLASSIAN_SITE_URL}/browse/{mock_key}"
            return {
                "key": mock_key,
                "summary": summary,
                "project_key": project_key,
                "issue_type": issue_type,
                "priority": priority,
                "url": mock_url,
                "status": "created (mock)",
            }

        if not self.auth.is_authenticated:
            raise RuntimeError(
                "Atlassian is not authenticated. Connect a valid OAuth session before creating Jira issues."
            )

        arguments = self.jira_arguments(project_key, summary, description, issue_type, priority, labels)

        logger.info(
            "Creating Jira issue in project '%s' (%s: '%s') via MCP",
            project_key,
            issue_type,
            summary,
        )

        try:
            result = self.call_tool("createJiraIssue", arguments)
        except RuntimeError as exc:
            msg = str(exc)
            if "scope" in msg.lower() or "re-authorize" in msg.lower():
                raise RuntimeError(
                    "Atlassian MCP requires write scopes for Jira. "
                    "Please re-authenticate via the sidebar with full write scopes."
                ) from exc
            raise RuntimeError(f"Jira issue creation failed: {exc}") from exc

        return self.jira_result(result, arguments)

    @staticmethod
    def jira_result(result: dict, arguments: dict) -> dict:
        cloud_id = arguments["cloudId"]
        content_data = ConfluenceMCPClient._extract_json_content(result)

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

