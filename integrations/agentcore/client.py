"""IAM-authenticated AgentCore adapter preserving the document service interface."""
import json
from uuid import uuid4
import boto3
from botocore.config import Config
from backend import config

class AgentCoreDocumentService:
    def __init__(self, *, runtime_arn: str, qualifier: str = "DEFAULT", client=None):
        if not runtime_arn:
            raise ValueError("AGENTCORE_RUNTIME_ARN is required for remote execution.")
        self.runtime_arn = runtime_arn
        self.qualifier = qualifier
        self.session_id = str(uuid4())
        kwargs = {"region_name": config.AWS_REGION, "config": Config(
            connect_timeout=10, read_timeout=170, retries={"total_max_attempts": 1})}
        if config.AWS_ACCESS_KEY_ID and config.AWS_SECRET_ACCESS_KEY:
            kwargs.update(aws_access_key_id=config.AWS_ACCESS_KEY_ID,
                          aws_secret_access_key=config.AWS_SECRET_ACCESS_KEY)
            if config.AWS_SESSION_TOKEN:
                kwargs["aws_session_token"] = config.AWS_SESSION_TOKEN
        self.client = client if client is not None else boto3.client("bedrock-agentcore", **kwargs)

    def _invoke(self, payload):
        response = self.client.invoke_agent_runtime(
            agentRuntimeArn=self.runtime_arn, qualifier=self.qualifier,
            runtimeSessionId=self.session_id, contentType="application/json", accept="application/json",
            payload=json.dumps(payload).encode("utf-8"))
        stream = response["response"]
        try:
            if response.get("statusCode", 200) != 200:
                raise RuntimeError("AgentCore document operation failed.")
            if response.get("contentType", "").split(";")[0] != "application/json":
                raise RuntimeError("AgentCore returned an unexpected response format.")
            result = json.loads(stream.read())
            if not isinstance(result, dict) or type(result.get("success")) is not bool:
                raise RuntimeError("AgentCore returned an invalid document response.")
            if result["success"] and not isinstance(result.get("document_markdown"), str):
                raise RuntimeError("AgentCore returned an incomplete document response.")
            return result
        finally:
            stream.close()

    def prepare_document_preview(self, topic, source_content, size, space, parent_page_id=None):
        return self._invoke(dict(operation="generate", topic=topic, source_content=source_content,
                                 size=size, space=space, parent_page_id=parent_page_id))

    def regenerate_document_preview(self, preview, feedback=""):
        return self._invoke(dict(operation="revise", preview=preview, feedback=feedback))
