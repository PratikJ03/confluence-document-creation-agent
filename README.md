# Confluence Document Creation Agent

The Streamlit frontend generates and reviews documents, then requests approval before creating Confluence pages or Jira issues. It communicates over HTTP with a separate backend. OAuth tokens and pending approvals stay in the backend process.

## Run with Docker

Copy `.env.example` to `.env` and set your Bedrock and Atlassian configuration, including the OAuth redirect URI `http://localhost:8501`. Register that same redirect URI with Atlassian. Then run:

```powershell
docker compose up --build
```

Open http://localhost:8501. The API listens at http://localhost:8080 and its health endpoint is `/health`. Both ports are bound to localhost by Compose. To stop the services, run `docker compose down`.

## Run locally

Install `requirements.txt` and `requirements-api.txt` in a Python environment and configure `.env`. Start these commands in separate terminals:

```powershell
python -m uvicorn backend:app --host 127.0.0.1 --port 8080
```

```powershell
streamlit run frontend.py --server.port 8501
```

The frontend reads `BACKEND_URL`, defaulting to `http://localhost:8080`. It does not need the backend's credentials or Python modules. The backend uses in-memory sessions and pending approvals; restarting it signs users out and discards pending actions. Sessions expire after eight hours of inactivity and OAuth transactions after ten minutes. Run one backend worker; sessions are not shared between processes. The API is intended for a trusted local deployment; add an authentication and network security layer before exposing it remotely.

## Reusing Atlassian authentication and writes

`auth_atlassian.py` provides `AtlassianAuthSettings` and `AtlassianAuthManager`. Pass explicit MCP URL, redirect URI, site URL, email and cloud ID to the settings object and construct the manager with `settings=settings` and `auto_load_saved=False`. Call `generate_browser_oauth_url()` and, after verifying the returned state, `complete_browser_oauth_exchange(code, session_data)`. Keep the PKCE session data server-side and consume it only once. The module requires `atlassian-mcp-auth` for OAuth.

`langchain_atlassian.py` provides `prepare_atlassian_write`. Pass a LangChain chat model, an object implementing `get_auth_header()`, a supported tool name, its arguments, `mcp_url`, and `enabled=True`. It returns a pending action. Display `pending.action` for review, then call `await pending.decide(approved=True)` or `await pending.decide(approved=False)` exactly once. The file uses LangChain's MCP adapter and LangGraph; install the LangChain and MCP dependencies from `requirements.txt`.

Document generation and approval-gated writes use LangChain with Amazon Bedrock. The frontend has its own dependencies in `requirements-frontend.txt`; the backend uses `requirements.txt` and `requirements-api.txt`.

## Tests

```powershell
docker compose run --rm backend python -m pytest -q -p no:cacheprovider
```

Automated tests mock external systems; real Bedrock generation and Atlassian OAuth/publishing require configured credentials and a live account.
