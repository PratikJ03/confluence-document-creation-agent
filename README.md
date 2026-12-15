# Confluence Document Creation Agent

The Streamlit frontend generates and reviews documents, then requests approval before creating Confluence pages or Jira issues. It communicates over HTTP with a separate backend. OAuth tokens stay in encrypted backend storage; approval records remain on the server.

## Project layout

```text
backend/
    api.py                  # HTTP endpoints, sessions, OAuth callback handling
    config.py               # Environment configuration
    document_generator.py   # Document generation workflow
    validators.py           # Input and document validation
integrations/
    llm/
        langchain_llm.py     # Bedrock chat model and generation prompts
        llm_service.py       # Document generation interface
    atlassian/
        auth_atlassian.py    # OAuth manager and authentication settings
        langchain_atlassian.py  # Approval-gated MCP writes
        atlassian_payloads.py  # Confluence and Jira payload conversion
frontend.py                 # Independent Streamlit HTTP client
tests/                     # API, integration, validation, and UI tests
```

Run commands from the repository root. In this project, import integrations through
`integrations.llm` or `integrations.atlassian`. The standalone examples below assume
the specified file has been copied into your own application; pass explicit settings
to avoid loading this project's backend configuration.

## Run with Docker

Copy `.env.example` to `.env`. Configure your AWS region, Bedrock model and credentials or IAM role. Set `ATLASSIAN_SITE_URL`, the numeric `ATLASSIAN_DEFAULT_SPACE_ID`, and `CONFLUENCE_DEFAULT_SPACE`. Configure the OAuth redirect URI as `http://localhost:8501` and register the same URI with Atlassian. Then run:

```powershell
docker compose up --build
```

Open http://localhost:8501. The API listens at http://localhost:8080 and its health endpoint is `/health`. Both ports are bound to localhost by Compose. To stop the services, run `docker compose down`.

## Run locally

Install `requirements.txt`, `requirements-api.txt`, and `requirements-frontend.txt` in a Python environment and configure `.env`. Start these commands in separate terminals:

```powershell
python -m uvicorn backend.api:app --host 127.0.0.1 --port 8080
```

```powershell
streamlit run frontend.py --server.port 8501
```

The frontend reads `BACKEND_URL`, defaulting to `http://localhost:8080`. It does not need the backend's credentials or Python modules. Backend sessions, OAuth transactions, and local approvals are encrypted in SQLite under `APP_STATE_DIRECTORY` (default `state/`). Docker uses the `backend-state` volume. Keep both the database and its `state.key` on protected persistent storage. A backend restart preserves sessions and reviewed actions. Sessions expire after eight hours of inactivity, OAuth transactions after ten minutes, and approvals after thirty minutes by default. The API is intended for a trusted local deployment; add authentication and network controls before exposing it remotely.

## Reusing Atlassian authentication and writes

Copy `integrations/atlassian/auth_atlassian.py` and install `atlassian-mcp-auth` to use the OAuth manager in another application:

```python
from auth_atlassian import AtlassianAuthManager, AtlassianAuthSettings

settings = AtlassianAuthSettings(
    mcp_url="https://mcp.atlassian.com/v2/mcp",
    redirect_uri="http://localhost:8501",
    site_url="https://your-site.atlassian.net",
)
auth = AtlassianAuthManager(auto_load_saved=False, settings=settings)
transaction = await auth.generate_browser_oauth_url()
# Store transaction securely on the server and send transaction["auth_url"] to the browser.
# In your callback, verify and consume the matching transaction by state exactly once:
await auth.complete_browser_oauth_exchange(code, transaction)
```

The application must implement the callback, verify the state, protect the server-side PKCE data, and enforce an expiry. The example's `code` and `transaction` are values provided by that callback. This application implements those responsibilities in `backend/api.py`.

Copy `integrations/atlassian/langchain_atlassian.py` and install the LangChain, LangGraph, and MCP dependencies from `requirements.txt`. Supply your own chat model and authenticated manager:

```python
from langchain_atlassian import prepare_atlassian_write

pending = await prepare_atlassian_write(
    model=model, auth=auth, tool_name="createJiraIssue", arguments=arguments,
    mcp_url=settings.mcp_url, enabled=True,
)
action_for_review = pending.action
# After the user has reviewed action_for_review, resume exactly once:
result = await pending.decide(approved=user_approved)
```

The `model`, `auth`, `settings`, `arguments`, and `user_approved` values come from your application. Supply the required arguments for the Atlassian tool and display the exact pending action before recording the user's decision. Rejection does not send the write.

Document generation and approval-gated writes use LangChain with Amazon Bedrock. The frontend has its own dependencies in `requirements-frontend.txt`; the backend uses `requirements.txt` and `requirements-api.txt`.

## Tests

Install the application and test dependencies into a test environment, then run:

```powershell
python -m pip install -r requirements.txt -r requirements-api.txt -r requirements-frontend.txt -r requirements-test.txt
python -m pytest -q -p no:cacheprovider
```

The runtime backend image does not include the frontend or test dependencies.

Automated tests mock external systems; real Bedrock generation and Atlassian OAuth/publishing require configured credentials and a live account.

## AgentCore development integration

Phase 1 adds remote document generation and rewriting. Phase 2 adds durable approval records and optional approved Atlassian writes through AgentCore.
Local execution is the default. See [deployment instructions](deployment/agentcore/README.md)
for direct AWS deployment, required permissions, validation, and rollback.

For write persistence, credential references, and status recovery, see
[Phase 2 implementation notes](deployment/agentcore/PHASE2.md).

Phase 3 adds operational limits, content-free request metrics, protected production
release configuration, and guarded rollback. See the [production runbook](deployment/agentcore/PRODUCTION.md).
Live deployment and Atlassian end-to-end sign-off remain pending.

GitHub hosts the source and runs tests/container checks only. Deployment uses an
AWS operator identity directly; no GitHub-to-AWS connection is required.
