"""IAM-authenticated AgentCore transport and document/write adapters."""

import json
from uuid import uuid4
from integrations.aws import aws_client


class AgentCoreClient:
    def __init__(
        self,
        *,
        runtime_arn: str,
        qualifier: str = "DEFAULT",
        client=None,
        session_id=None
    ):
        if not runtime_arn:
            raise ValueError("AGENTCORE_RUNTIME_ARN is required for remote execution.")
        self.runtime_arn = runtime_arn
        self.qualifier = qualifier
        self.session_id = session_id or str(uuid4())
        self.client = (
            client
            if client is not None
            else aws_client("bedrock-agentcore", read_timeout=170)
        )

    def _invoke(self, payload):
        response = self.client.invoke_agent_runtime(
            agentRuntimeArn=self.runtime_arn,
            qualifier=self.qualifier,
            runtimeSessionId=self.session_id,
            contentType="application/json",
            accept="application/json",
            payload=json.dumps(payload).encode("utf-8"),
        )
        stream = response["response"]
        try:
            if response.get("statusCode", 200) != 200:
                raise RuntimeError("AgentCore operation failed.")
            if response.get("contentType", "").split(";")[0] != "application/json":
                raise RuntimeError("AgentCore returned an unexpected response format.")
            result = json.loads(stream.read())
            if not isinstance(result, dict) or type(result.get("success")) is not bool:
                raise RuntimeError("AgentCore returned an invalid response.")
            return result
        finally:
            stream.close()


class AgentCoreDocumentService(AgentCoreClient):
    def _invoke(self, payload):
        result = super()._invoke(payload)
        if result["success"] and not isinstance(result.get("document_markdown"), str):
            raise RuntimeError("AgentCore returned an incomplete document response.")
        return result

    def prepare_document_preview(
        self, topic, source_content, size, space, parent_page_id=None
    ):
        return self._invoke(
            dict(
                operation="generate",
                topic=topic,
                source_content=source_content,
                size=size,
                space=space,
                parent_page_id=parent_page_id,
            )
        )

    def regenerate_document_preview(self, preview, feedback=""):
        return self._invoke(
            dict(operation="revise", preview=preview, feedback=feedback)
        )


class AgentCoreWriteClient(AgentCoreClient):
    def execute_write(self, identifier, owner):
        response = self._invoke(
            dict(operation="execute_write", identifier=identifier, owner=owner)
        )
        if not response["success"] or not isinstance(response.get("result"), dict):
            raise RuntimeError("AgentCore did not confirm the saved action result.")
        return response["result"]
