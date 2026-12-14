"""Explicit generation/rewrite smoke check; never creates Confluence or Jira items."""

import argparse
import json
import boto3
from integrations.agentcore.client import AgentCoreDocumentService


def smoke(client):
    source = (
        "Authors prepare documentation using supplied reference notes. Reviewers check the draft "
        "and request corrections. Authors revise based on feedback. Publishing requires explicit "
        "approval. Approved documents go to Confluence. Jira tracks follow-up tasks."
    )
    preview = client.prepare_document_preview(
        "Document approval process", source, "short", "Validation"
    )

    def validate(name, result):
        if not result.get("success") or not result.get("document_markdown", "").strip():
            raise RuntimeError(name + " did not return a usable document.")
        if result.get("quality_report", {}).get("is_valid") is not True:
            raise RuntimeError(name + " did not pass document quality checks.")

    validate("generation", preview)
    revision = client.regenerate_document_preview(
        preview, "Clarify the approval step using only the original source notes."
    )
    validate("rewrite", revision)
    return {"generation": "passed", "rewrite": "passed", "publishing": "not performed"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("region", "runtime-arn", "qualifier"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    from botocore.config import Config

    sdk = boto3.client(
        "bedrock-agentcore",
        region_name=args.region,
        config=Config(read_timeout=170, retries={"total_max_attempts": 1}),
    )
    print(
        json.dumps(
            smoke(
                AgentCoreDocumentService(
                    runtime_arn=args.runtime_arn, qualifier=args.qualifier, client=sdk
                )
            )
        )
    )
