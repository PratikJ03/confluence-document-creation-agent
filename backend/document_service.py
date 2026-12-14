"""Choose the document execution location once when a user session is created."""

from backend import config
from backend.document_generator import ConfluenceDocumentOrchestrator


def create_document_service(*, session_id=None):
    if config.DOCUMENT_EXECUTION == "local":
        return ConfluenceDocumentOrchestrator()
    if config.DOCUMENT_EXECUTION == "agentcore":
        from integrations.agentcore.client import AgentCoreDocumentService

        return AgentCoreDocumentService(
            runtime_arn=config.AGENTCORE_RUNTIME_ARN,
            qualifier=config.AGENTCORE_QUALIFIER,
            session_id=session_id,
        )
    raise ValueError("DOCUMENT_EXECUTION must be local or agentcore.")
