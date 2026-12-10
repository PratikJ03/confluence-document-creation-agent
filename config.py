"""
config.py — Central configuration and environment variable loading
for the Confluence Document Creation Agent.
"""

from __future__ import annotations

import os
from typing import Optional
from dotenv import load_dotenv

# Load .env if present
load_dotenv()


# ── LLM Provider ──────────────────────────────────────────────────────────────

# AWS Bedrock
AWS_ACCESS_KEY_ID: Optional[str] = os.getenv("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY: Optional[str] = os.getenv("AWS_SECRET_ACCESS_KEY")
AWS_SESSION_TOKEN: Optional[str] = os.getenv("AWS_SESSION_TOKEN")
AWS_REGION: str = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "eu-west-1"))
BEDROCK_MODEL_ID: str = os.getenv("BEDROCK_MODEL_ID", "eu.anthropic.claude-opus-4-7")
BEDROCK_MAX_TOKENS: int = int(os.getenv("BEDROCK_MAX_TOKENS", "4096"))

# ── Atlassian MCP Client Configuration ────────────────────────────────────────

ATLASSIAN_MCP_ENABLED: bool = os.getenv("ATLASSIAN_MCP_ENABLED", "true").lower() in ("true", "1", "yes")
ATLASSIAN_MCP_URL: str = os.getenv("ATLASSIAN_MCP_URL", "https://mcp.atlassian.com/v2/mcp")
ATLASSIAN_SITE_URL: str = os.getenv("ATLASSIAN_SITE_URL", "https://lay-shah.atlassian.net")
ATLASSIAN_DEFAULT_SPACE_ID: str = os.getenv("ATLASSIAN_DEFAULT_SPACE_ID", "65679")
ATLASSIAN_DEFAULT_JIRA_PROJECT: str = os.getenv("ATLASSIAN_DEFAULT_JIRA_PROJECT", "KAN")
ATLASSIAN_OAUTH_REDIRECT_URI: str = os.getenv("ATLASSIAN_OAUTH_REDIRECT_URI", "http://localhost:8501")
ATLASSIAN_MCP_TIMEOUT_SECONDS: float = float(os.getenv("ATLASSIAN_MCP_TIMEOUT_SECONDS", "30"))
ATLASSIAN_AUTH_TYPE: str = os.getenv("ATLASSIAN_AUTH_TYPE", "oauth").lower()
ATLASSIAN_USER_EMAIL: Optional[str] = os.getenv("ATLASSIAN_USER_EMAIL", "")
ATLASSIAN_CLOUD_ID: Optional[str] = os.getenv("ATLASSIAN_CLOUD_ID", "94a84124-201f-4391-8b99-969090375bf9")
CONFLUENCE_DEFAULT_SPACE: Optional[str] = os.getenv("CONFLUENCE_DEFAULT_SPACE", "Dev")
CONFLUENCE_PARENT_PAGE_ID: Optional[str] = os.getenv("CONFLUENCE_PARENT_PAGE_ID")
