"""HTTP interface for document generation, OAuth and approval-gated writes."""

from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, Header, HTTPException
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, StrictBool

from backend import config
from backend.operations import OperationsMiddleware
from integrations.atlassian.atlassian_payloads import AtlassianPayloads
from backend.sessions import (
    create_session as new_session,
    session_for,
    state_store,
    save_auth,
    OAUTH_TTL,
)
from backend import writes
from backend.document_requests import PreviewRequest, ReviseRequest
from backend.validators import validate_jira_input

app = FastAPI(title="Document creation API")
app.add_middleware(OperationsMiddleware, service="backend")
logger = logging.getLogger(__name__)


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
    approved: StrictBool


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/sessions")
def create_session():
    return {"session": new_session()}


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
    state_store().put(
        "oauth",
        transaction["state"],
        {"token": x_session, "epoch": session.epoch, "transaction": transaction},
        OAUTH_TTL,
    )
    return {"auth_url": transaction["auth_url"]}


@app.post("/auth/callback")
async def auth_callback(body: CallbackRequest):
    record = state_store().take("oauth", body.state)
    if not record:
        raise HTTPException(400, "OAuth transaction expired or invalid.")
    session = session_for(record["token"])
    if session.epoch != record["epoch"]:
        raise HTTPException(400, "OAuth transaction belongs to a previous connection.")
    await session.auth.complete_browser_oauth_exchange(body.code, record["transaction"])
    if config.WRITE_EXECUTION == "agentcore":
        await run_in_threadpool(
            writes.credential_vault().publish, session.owner, session.auth
        )
    save_auth(session, session.auth)
    return {"session": record["token"]}


@app.post("/auth/logout")
def logout(x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    if config.WRITE_EXECUTION == "agentcore":
        writes.credential_vault().invalidate(session.owner)
    session.auth.logout()
    save_auth(session, session.auth)
    return {"ok": True}


def document_result(operation):
    try:
        return operation()
    except Exception as exc:
        logger.error("Document operation failed: %s", type(exc).__name__)
        raise HTTPException(
            502, "Document generation failed. Check backend or runtime logs."
        ) from None


@app.post("/documents/preview")
def preview(body: PreviewRequest, x_session: str | None = Header(default=None)):
    service = session_for(x_session).orchestrator
    return document_result(
        lambda: service.prepare_document_preview(
            body.topic,
            body.source_content,
            body.size,
            config.CONFLUENCE_DEFAULT_SPACE,
            config.CONFLUENCE_PARENT_PAGE_ID,
        )
    )


@app.post("/documents/revise")
def revise(body: ReviseRequest, x_session: str | None = Header(default=None)):
    service = session_for(x_session).orchestrator
    return document_result(
        lambda: service.regenerate_document_preview(body.preview, body.feedback)
    )


@app.post("/writes/page")
def prepare_page(body: PageRequest, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    preview = body.preview
    args = AtlassianPayloads.page_arguments(
        preview["topic"], preview["document_markdown"], config.CONFLUENCE_PARENT_PAGE_ID
    )
    return writes.prepare(session, "createConfluenceContent", args)


@app.post("/writes/jira")
def prepare_jira(body: JiraRequest, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    errors = validate_jira_input(
        body.project_key, body.summary, body.issue_type, body.description
    )
    if errors:
        raise HTTPException(422, "; ".join(errors))
    args = AtlassianPayloads.jira_arguments(
        body.project_key,
        body.summary,
        body.description,
        body.issue_type,
        body.priority,
        body.labels,
    )
    return writes.prepare(session, "createJiraIssue", args)


@app.post("/writes/{identifier}/decision")
def decide(
    identifier: str, body: DecisionRequest, x_session: str | None = Header(default=None)
):
    session = session_for(x_session)
    return asyncio.run(writes.decide(identifier, session, body.approved))


@app.get("/writes/{identifier}")
def write_status(identifier: str, x_session: str | None = Header(default=None)):
    session = session_for(x_session)
    return writes.public_record(writes.get_record(identifier, session.owner))
