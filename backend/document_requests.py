"""Shared request contract for local HTTP and AgentCore document operations."""
from typing import Annotated, Literal
from pydantic import BaseModel, Field

class PreviewRequest(BaseModel):
    topic: str
    source_content: str
    size: str

class ReviseRequest(BaseModel):
    preview: dict
    feedback: str = ""

class GenerateInvocation(PreviewRequest):
    operation: Literal["generate"]
    space: str
    parent_page_id: str | None = None

class ReviseInvocation(ReviseRequest):
    operation: Literal["revise"]

DocumentInvocation = Annotated[GenerateInvocation | ReviseInvocation, Field(discriminator="operation")]
