from unittest.mock import MagicMock

from backend import config
from integrations.llm import langchain_llm
from integrations.llm import llm_service


def test_bedrock_model_uses_configured_credentials_and_model(monkeypatch):
    model = MagicMock()
    monkeypatch.setattr("langchain_aws.ChatBedrockConverse", model)
    monkeypatch.setattr(config, "BEDROCK_MODEL_ID", "model-id")
    monkeypatch.setattr(config, "AWS_REGION", "eu-west-1")
    monkeypatch.setattr(config, "AWS_ACCESS_KEY_ID", "test-key")
    monkeypatch.setattr(config, "AWS_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setattr(config, "AWS_SESSION_TOKEN", "test-session")
    langchain_llm.get_chat_model()
    model.assert_called_once_with(
        model="model-id", region_name="eu-west-1", max_tokens=config.BEDROCK_MAX_TOKENS,
        aws_access_key_id="test-key", aws_secret_access_key="test-secret", aws_session_token="test-session",
    )


def test_document_generation_uses_langchain_and_preserves_revision(monkeypatch):
    generate = MagicMock(return_value="Updated document [Source 1].")
    monkeypatch.setattr(langchain_llm, "generate_with_langchain", generate)
    passages = [{"id": 1, "content": "Source notes"}]
    result = llm_service.generate_confluence_document(
        topic="Example", passages=passages, size="short", space_key="DEV",
        previous_draft="Previous", revision_feedback="Clarify",
    )
    assert result["content_markdown"] == "Updated document [Source 1]."
    assert result["provider"] == "bedrock"
    assert result["model"] == config.BEDROCK_MODEL_ID
    assert generate.call_args.kwargs["passages"] == passages
    assert generate.call_args.kwargs["previous_draft"] == "Previous"
    assert generate.call_args.kwargs["revision_feedback"] == "Clarify"
