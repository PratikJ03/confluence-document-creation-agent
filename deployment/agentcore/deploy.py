"""Deploy an immutable image to a development runtime using the AWS credential chain."""

import argparse
import json
import time
import re
import boto3


def deploy(
    client, *, name, image, role, model, max_tokens, approval_table="", production=False
):
    if production and not re.fullmatch(
        r"[a-z0-9.-]+/[a-z0-9/_-]+@sha256:[a-f0-9]{64}", image
    ):
        raise ValueError("Production requires an immutable ECR image digest.")
    if not 1 <= max_tokens <= 8192:
        raise ValueError("max_tokens must be between 1 and 8192.")
    runtimes = [
        r
        for page in client.get_paginator("list_agent_runtimes").paginate()
        for r in page["agentRuntimes"]
        if r["agentRuntimeName"] == name
    ]
    spec = dict(
        agentRuntimeArtifact={"containerConfiguration": {"containerUri": image}},
        roleArn=role,
        networkConfiguration={"networkMode": "PUBLIC"},
        protocolConfiguration={"serverProtocol": "HTTP"},
        environmentVariables={
            "BEDROCK_MODEL_ID": model,
            "BEDROCK_MAX_TOKENS": str(max_tokens),
        },
    )
    if production:
        spec["environmentVariables"]["APP_ENV"] = "production"
    if approval_table:
        spec["environmentVariables"]["AGENTCORE_APPROVAL_TABLE"] = approval_table
    if runtimes:
        runtime_id = runtimes[0]["agentRuntimeId"]
        deployed = client.update_agent_runtime(agentRuntimeId=runtime_id, **spec)
    else:
        deployed = client.create_agent_runtime(agentRuntimeName=name, **spec)
        runtime_id = deployed["agentRuntimeId"]
    version = deployed["agentRuntimeVersion"]
    for _ in range(90):
        result = client.get_agent_runtime(
            agentRuntimeId=runtime_id, agentRuntimeVersion=version
        )
        if result["status"] == "READY" and result["agentRuntimeVersion"] == version:
            return {
                k: result[k]
                for k in ("agentRuntimeArn", "agentRuntimeId", "agentRuntimeVersion")
            }
        if result["status"] in {"CREATE_FAILED", "UPDATE_FAILED"}:
            raise RuntimeError("Runtime deployment failed; inspect AWS runtime status.")
        time.sleep(10)
    raise TimeoutError("Runtime did not become ready within 15 minutes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ("region", "name", "image", "role", "model"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--approval-table", default="")
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            deploy(
                boto3.client("bedrock-agentcore-control", region_name=args.region),
                name=args.name,
                image=args.image,
                role=args.role,
                model=args.model,
                max_tokens=args.max_tokens,
                approval_table=args.approval_table,
                production=args.production,
            )
        )
    )
