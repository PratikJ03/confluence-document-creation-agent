"""Deploy an immutable image to a development runtime using the AWS credential chain."""

import argparse
import json
import time
import boto3


def deploy(client, *, name, image, role, model, max_tokens, approval_table=""):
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
    if approval_table:
        spec["environmentVariables"]["AGENTCORE_APPROVAL_TABLE"] = approval_table
    if runtimes:
        runtime_id = runtimes[0]["agentRuntimeId"]
        client.update_agent_runtime(agentRuntimeId=runtime_id, **spec)
    else:
        result = client.create_agent_runtime(agentRuntimeName=name, **spec)
        runtime_id = result["agentRuntimeId"]
    for _ in range(90):
        result = client.get_agent_runtime(agentRuntimeId=runtime_id)
        if result["status"] == "READY":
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
            )
        )
    )
