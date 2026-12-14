"""HTTP interface for document generation, OAuth and approval-gated writes."""
from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from backend import config
from integrations.atlassian.atlassian_payloads import AtlassianPayloads
from integrations.atlassian.auth_atlassian import AtlassianAuthManager
from backend.document_service import create_document_service
from backend.document_requests import PreviewRequest, ReviseRequest
from integrations.atlassian.langchain_atlassian import prepare_atlassian_write
from integrations.llm.langchain_llm import get_chat_model
from backend.validators import validate_jira_input

app = FastAPI(title="Document creation API")
logger = logging.getLogger(__name__)


@dataclass
class Session:
    # Do not automatically load the machine's token into every user session.
    auth: AtlassianAuthManager = field(default_factory=lambda: AtlassianAuthManager(auto_load_saved=False))
    orchestrator: Any = field(default_factory=create_document_service)
    pending: dict[str, Any] = field(default_factory=dict)
    touched: float = field(default_factory=time.monotonic)


sessions: dict[str, Session] = {}
oauth_transactions: dict[str, tuple[str, dict, float]] = {}
SESSION_TTL = 8 * 60 * 60
OAUTH_TTL = 10 * 60


def session_for(token: str | None) -> Session:
    session = sessions.get(token or "")
    if not session or time.monotonic() - session.touched > SESSION_TTL:
        if token:
            sessions.pop(token, None)
        raise HTTPException(401, "Session expired. Refresh the application.")
    session.touched = time.monotonic()
    return session


class CallbackRequest(BaseModel):
    code: str
    state: str


class PageRequest(BaseModel):
    preview: dict


class JiraRequest(BaseModel):
    project_key: str
    summary: str
    description: str = ""
    issue_type: str = "Task"
    priority: str = "Medium"
    labels: list[str] = Field(default_factory=list)


class DecisionRequest(BaseModel):
    approved: bool


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/sessions")
def create_session():
    now = time.monotonic()
    for key, value in list(sessions.items()):
        if now - value.touched > SESSION_TTL:
            sessions.pop(key, None)
    token = secrets.token_urlsafe(32)
    sessions[token] = Session()
    return {"session": token}


@app.get("/settings")
def settings():
    return {"space": config.CONFLUENCE_DEFAULT_SPACE, "model": config.BEDROCK_MODEL_ID}


@app.get("/auth/status")
def auth_status(x_session: str | None = Header(default=None)):
    return session_for(x_session).auth.get_public_status()


@app.post("/auth/start")
async def auth_start(x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    transaction = await session.auth.generate_browser_oauth_url()
    now = time.monotonic()
    for key, (_, _, created) in list(oauth_transactions.items()):
        if now - created > OAUTH_TTL:
            oauth_transactions.pop(key, None)
    oauth_transactions[transaction["state"]] = (x_session, transaction, now)
    return {"auth_url": transaction["auth_url"]}


@app.post("/auth/callback")
async def auth_callback(body: CallbackRequest):
    record = oauth_transactions.pop(body.state, None)
    if not record or time.monotonic() - record[2] > OAUTH_TTL:
        raise HTTPException(400, "OAuth transaction expired or invalid.")
    token, transaction, _ = record
    session = session_for(token)
    await session.auth.complete_browser_oauth_exchange(body.code, transaction)
    return {"session": token}


@app.post("/auth/logout")
def logout(x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    session.pending.clear()
    session.auth.logout()
    return {"ok": True}


def document_result(operation):
    try:
        return operation()
    except Exception:
        logger.exception("Document operation failed")
        raise HTTPException(502, "Document generation failed. Check backend or runtime logs.") from None


@app.post("/documents/preview")
def preview(body: PreviewRequest, x_session: str | None = Header(default=None)):
    service = session_for(x_session).orchestrator
    return document_result(lambda: service.prepare_document_preview(
        body.topic, body.source_content, body.size,
        config.CONFLUENCE_DEFAULT_SPACE, config.CONFLUENCE_PARENT_PAGE_ID,
    ))


@app.post("/documents/revise")
def revise(body: ReviseRequest, x_session: str | None = Header(default=None)):
    service = session_for(x_session).orchestrator
    return document_result(lambda: service.regenerate_document_preview(body.preview, body.feedback))


async def prepare(session: Session, name: str, arguments: dict):
    pending = await prepare_atlassian_write(model=get_chat_model(), auth=session.auth,
                                            tool_name=name, arguments=arguments)
    identifier = secrets.token_urlsafe(24)
    session.pending[identifier] = pending
    return {"id": identifier, "action": pending.action}


@app.post("/writes/page")
async def prepare_page(body: PageRequest, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    preview = body.preview
    args = AtlassianPayloads.page_arguments(preview["topic"], preview["document_markdown"], config.CONFLUENCE_PARENT_PAGE_ID)
    return await prepare(session, "createConfluenceContent", args)


@app.post("/writes/jira")
async def prepare_jira(body: JiraRequest, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    errors = validate_jira_input(body.project_key, body.summary, body.issue_type, body.description)
    if errors:
        raise HTTPException(422, "; ".join(errors))
    args = AtlassianPayloads.jira_arguments(body.project_key, body.summary, body.description, body.issue_type, body.priority, body.labels)
    return await prepare(session, "createJiraIssue", args)


@app.post("/writes/{identifier}/decision")
async def decide(identifier: str, body: DecisionRequest, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    pending = session.pending.pop(identifier, None)
    if pending is None:
        raise HTTPException(404, "Pending action not found or already reviewed.")
    action = pending.action
    result = await pending.decide(approved=body.approved)
    if result is None:
        return {"result": None}
    args = action["args"]
    if action["name"] == "createConfluenceContent":
        parsed = AtlassianPayloads.page_result(result, args["title"], config.CONFLUENCE_DEFAULT_SPACE, args["cloudId"])
    else:
        parsed = AtlassianPayloads.jira_result(result, args)
        if parsed["key"] == "created":
            raise HTTPException(502, "Jira did not return a confirmed issue key; check Jira before retrying.")
    return {"result": parsed}
