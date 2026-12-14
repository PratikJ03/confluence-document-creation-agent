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

ATLASSIAN_MCP_ENABLED: bool = os.getenv("ATLASSIAN_MCP_ENABLED", "true").lower() in (
    "true",
    "1",
    "yes",
)
ATLASSIAN_MCP_URL: str = os.getenv(
    "ATLASSIAN_MCP_URL", "https://mcp.atlassian.com/v2/mcp"
)
ATLASSIAN_SITE_URL: str = os.getenv("ATLASSIAN_SITE_URL", "")
ATLASSIAN_DEFAULT_SPACE_ID: str = os.getenv("ATLASSIAN_DEFAULT_SPACE_ID", "")
ATLASSIAN_OAUTH_REDIRECT_URI: str = os.getenv(
    "ATLASSIAN_OAUTH_REDIRECT_URI", "http://localhost:8501"
)
ATLASSIAN_USER_EMAIL: Optional[str] = os.getenv("ATLASSIAN_USER_EMAIL", "")
ATLASSIAN_CLOUD_ID: Optional[str] = os.getenv("ATLASSIAN_CLOUD_ID")
CONFLUENCE_DEFAULT_SPACE: str = os.getenv("CONFLUENCE_DEFAULT_SPACE", "")
CONFLUENCE_PARENT_PAGE_ID: Optional[str] = os.getenv("CONFLUENCE_PARENT_PAGE_ID")

# Document execution location; local remains the default until development validation passes.
DOCUMENT_EXECUTION: str = os.getenv("DOCUMENT_EXECUTION", "local").lower()
AGENTCORE_RUNTIME_ARN: str = os.getenv("AGENTCORE_RUNTIME_ARN", "")
AGENTCORE_QUALIFIER: str = os.getenv("AGENTCORE_QUALIFIER", "DEFAULT")

# Durable backend state and optional remote approved writes.
APP_STATE_DIRECTORY: str = os.getenv("APP_STATE_DIRECTORY", "state")
WRITE_EXECUTION: str = os.getenv("WRITE_EXECUTION", "local").lower()
APPROVAL_TTL_SECONDS: int = int(os.getenv("APPROVAL_TTL_SECONDS", "1800"))
AGENTCORE_APPROVAL_TABLE: str = os.getenv("AGENTCORE_APPROVAL_TABLE", "")
ATLASSIAN_SECRET_PREFIX: str = os.getenv(
    "ATLASSIAN_SECRET_PREFIX", "document-agent/dev/atlassian"
)

# Operational controls. Production backend refuses to start without a service key.
APP_ENV: str = os.getenv("APP_ENV", "development")
BACKEND_API_KEY: str = os.getenv("BACKEND_API_KEY", "")
MAX_REQUEST_BYTES: int = int(os.getenv("MAX_REQUEST_BYTES", "1048576"))
MAX_CONCURRENT_OPERATIONS: int = int(os.getenv("MAX_CONCURRENT_OPERATIONS", "4"))
