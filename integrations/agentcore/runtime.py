"""Stateless generation-only AgentCore HTTP runtime; no Atlassian write endpoints."""
import logging
from fastapi import FastAPI, HTTPException
from backend.document_generator import ConfluenceDocumentOrchestrator
from backend.document_requests import DocumentInvocation, GenerateInvocation

app = FastAPI(title="Document generation runtime")
logger = logging.getLogger(__name__)

@app.get("/ping")
def ping():
    return {"status": "Healthy"}

@app.post("/invocations")
def invoke(body: DocumentInvocation):
    service = ConfluenceDocumentOrchestrator()
    try:
        if isinstance(body, GenerateInvocation):
            return service.prepare_document_preview(body.topic, body.source_content, body.size,
                                                    body.space, body.parent_page_id)
        required = {"topic", "size", "space", "retrieved_passages"}
        if not required.issubset(body.preview) or (body.feedback.strip() and "document_markdown" not in body.preview):
            raise HTTPException(422, "Revision requires the original preview and source passages.")
        return service.regenerate_document_preview(body.preview, body.feedback)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Document operation failed")
        raise HTTPException(502, "Document generation failed. Check runtime logs.") from None
