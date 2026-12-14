"""AgentCore generation and execution of durable, explicitly approved Atlassian actions."""

import logging
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Annotated, Literal
from backend import config
from backend.operations import OperationsMiddleware
from backend.document_requests import ReviseInvocation
from integrations.atlassian.approval_store import DynamoApprovalStore
from integrations.atlassian.credentials import VersionedSecretAuth
from integrations.atlassian.write_execution import execute_action
from integrations.aws import aws_client, aws_session
from backend.document_generator import ConfluenceDocumentOrchestrator
from backend.document_requests import GenerateInvocation

app = FastAPI(title="Document generation runtime")
app.add_middleware(OperationsMiddleware, service="runtime")
logger = logging.getLogger(__name__)


@app.get("/ping")
def ping():
    return {"status": "Healthy"}


class WriteInvocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["execute_write"]
    identifier: str = Field(min_length=20, max_length=100)
    owner: str = Field(pattern="^[a-f0-9]{64}$")


RuntimeInvocation = Annotated[
    GenerateInvocation | ReviseInvocation | WriteInvocation,
    Field(discriminator="operation"),
]


def write_store():
    if not config.AGENTCORE_APPROVAL_TABLE:
        raise HTTPException(409, "Remote writes are not configured.")
    return DynamoApprovalStore(
        aws_session().resource("dynamodb").Table(config.AGENTCORE_APPROVAL_TABLE)
    )


async def run_write(body):
    try:
        result = await execute_action(
            write_store(),
            body.identifier,
            body.owner,
            lambda record: VersionedSecretAuth(aws_client("secretsmanager"), record),
        )
        return {"success": True, "result": result}
    except HTTPException:
        raise
    except Exception:
        logger.warning(
            "Approved write could not be confirmed; inspect its saved status."
        )
        raise HTTPException(
            409,
            "Action not approved, expired, or outcome unconfirmed. Check saved status.",
        ) from None


@app.post("/invocations")
def invoke(body: RuntimeInvocation):
    if isinstance(body, WriteInvocation):
        # The synchronous endpoint runs in a worker thread; execute the async MCP call there.
        import asyncio

        return asyncio.run(run_write(body))
    service = ConfluenceDocumentOrchestrator()
    try:
        if isinstance(body, GenerateInvocation):
            return service.prepare_document_preview(
                body.topic,
                body.source_content,
                body.size,
                body.space,
                body.parent_page_id,
            )
        required = {"topic", "size", "space", "retrieved_passages"}
        if not required.issubset(body.preview) or (
            body.feedback.strip() and "document_markdown" not in body.preview
        ):
            raise HTTPException(
                422, "Revision requires the original preview and source passages."
            )
        return service.regenerate_document_preview(body.preview, body.feedback)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Document operation failed: %s", type(exc).__name__)
        raise HTTPException(
            502, "Document generation failed. Check runtime logs."
        ) from None
