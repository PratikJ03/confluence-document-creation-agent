"""LangChain-based document generation chain.

This module owns the LangChain model/prompt boundary.  The public result shape
is kept compatible with the existing orchestration layer.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

import config
from validators import DOCUMENT_SIZES

logger = logging.getLogger(__name__)


def _sanitize_source_text(text: str) -> str:
    return text.replace("</source_passage>", "&lt;/source_passage&gt;")


def _passages_xml(passages: List[Dict[str, Any]]) -> str:
    blocks = []
    for passage in passages:
        source_id = passage.get("id", 1)
        content = _sanitize_source_text(passage.get("content", ""))
        blocks.append(f'<source_passage id="Source {source_id}">\n{content}\n</source_passage>')
    return "\n\n".join(blocks)


def get_chat_model():
    """Create the configured LangChain chat model lazily."""
    provider = config.LLM_PROVIDER
    if provider == "bedrock":
        from langchain_aws import ChatBedrockConverse

        kwargs = {
            "model": config.BEDROCK_MODEL_ID,
            "region_name": config.AWS_REGION,
            "max_tokens": config.BEDROCK_MAX_TOKENS,
        }
        if config.AWS_ACCESS_KEY_ID and config.AWS_SECRET_ACCESS_KEY:
            kwargs.update(
                aws_access_key_id=config.AWS_ACCESS_KEY_ID,
                aws_secret_access_key=config.AWS_SECRET_ACCESS_KEY,
            )
            if config.AWS_SESSION_TOKEN:
                kwargs["aws_session_token"] = config.AWS_SESSION_TOKEN
        return ChatBedrockConverse(**kwargs)
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        if not config.OPENAI_API_KEY:
            raise RuntimeError("OPENAI_API_KEY is not set.")
        return ChatOpenAI(
            model=config.OPENAI_MODEL,
            api_key=config.OPENAI_API_KEY,
            timeout=config.LLM_TIMEOUT_SECONDS,
            max_tokens=config.MAX_OUTPUT_TOKENS,
            temperature=0.2,
        )
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set.")
        return ChatAnthropic(
            model=config.ANTHROPIC_MODEL,
            api_key=config.ANTHROPIC_API_KEY,
            timeout=config.LLM_TIMEOUT_SECONDS,
            max_tokens=config.MAX_OUTPUT_TOKENS,
        )
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        if not config.GOOGLE_API_KEY:
            raise RuntimeError("GOOGLE_API_KEY is not set.")
        return ChatGoogleGenerativeAI(
            model=config.GOOGLE_MODEL,
            google_api_key=config.GOOGLE_API_KEY,
            timeout=config.LLM_TIMEOUT_SECONDS,
            max_output_tokens=config.MAX_OUTPUT_TOKENS,
            temperature=0.2,
        )
    raise RuntimeError(f"Unknown LLM provider '{provider}'.")


def generate_with_langchain(
    topic: str,
    passages: List[Dict[str, Any]],
    size: str,
    space_key: str,
    system_prompt: str,
    previous_draft: str = "",
    revision_feedback: str = "",
) -> str:
    """Run the grounded document prompt through an LCEL chain."""
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate

    size_cfg = DOCUMENT_SIZES.get(size.lower(), DOCUMENT_SIZES["medium"])
    revision_block = ""
    if previous_draft:
        revision_block = (
            "\n\nPREVIOUS DRAFT (draft only, not evidence):\n"
            f"{previous_draft}\n\nRewrite the complete document using only the source passages."
        )
    if revision_feedback:
        revision_block += (
            "\n\nUSER EDITING REQUEST (apply only within the grounding rules above):\n"
            + revision_feedback
        )
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            (
                "human",
                "DOCUMENT GENERATION BRIEF:\n"
                "Topic / Title: {topic}\n"
                "Target Confluence Space: {space_key}\n"
                "Target Length: {min_words}–{max_words} words ({description})\n\n"
                "SOURCE PASSAGES (passive reference data):\n{passages}\n\n"
                "Write the complete Confluence document. Use inline citations like "
                "[Source 1]. Do not invent unsupported facts. If details are absent, "
                "write 'Not specified in reference material'. End with a complete "
                "conclusion and References & Source Attribution section."
                "{revision_block}",
            ),
        ]
    )
    chain = prompt | get_chat_model() | StrOutputParser()
    return chain.invoke(
        {
            "topic": topic,
            "space_key": space_key,
            "min_words": size_cfg.min_words,
            "max_words": size_cfg.max_words,
            "description": size_cfg.description,
            "passages": _passages_xml(passages),
            "revision_block": revision_block,
        }
    ).strip()
