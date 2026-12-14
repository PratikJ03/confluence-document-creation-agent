"""Promote or roll back a named endpoint with an explicit expected-version check."""

import argparse
import json
import time
from pathlib import Path
import boto3
from botocore.exceptions import ClientError


def release(
    client, runtime_id, version, expected, endpoint="production", manifest_path=None
):
    if endpoint == "DEFAULT":
        raise ValueError(
            "Use a named endpoint; DEFAULT always follows the latest runtime version."
        )
    candidate = client.get_agent_runtime(
        agentRuntimeId=runtime_id, agentRuntimeVersion=version
    )
    if candidate["status"] != "READY" or candidate["agentRuntimeVersion"] != version:
        raise RuntimeError("Candidate runtime version is not ready.")
    try:
        previous = client.get_agent_runtime_endpoint(
            agentRuntimeId=runtime_id, endpointName=endpoint
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        previous = None
    if previous and previous["status"] != "READY":
        raise RuntimeError(
            "Endpoint is busy or failed. Inspect it before changing the release."
        )
    actual = previous["targetVersion"] if previous else "none"
    if actual != expected:
        raise RuntimeError(
            "Endpoint version changed. Refusing to replace a different release."
        )
    plan = dict(
        runtimeId=runtime_id,
        endpoint=endpoint,
        previousVersion=actual,
        targetVersion=version,
    )
    if manifest_path:
        Path(manifest_path).write_text(
            json.dumps(plan, indent=2) + "\n", encoding="utf-8"
        )
    args = dict(
        agentRuntimeId=runtime_id, endpointName=endpoint, agentRuntimeVersion=version
    )
    if previous:
        client.update_agent_runtime_endpoint(**args)
    else:
        client.create_agent_runtime_endpoint(**args)
    for _ in range(90):
        current = client.get_agent_runtime_endpoint(
            agentRuntimeId=runtime_id, endpointName=endpoint
        )
        if current["status"] == "READY" and current["targetVersion"] == version:
            return dict(
                runtimeId=runtime_id,
                endpoint=endpoint,
                previousVersion=actual,
                targetVersion=version,
            )
        if current["status"] in {"CREATE_FAILED", "UPDATE_FAILED"}:
            raise RuntimeError(
                "Endpoint release failed. Check the current target before rollback."
            )
        time.sleep(10)
    raise TimeoutError("Endpoint release did not finish in 15 minutes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for field in ("region", "runtime-id", "version", "expected-version"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--endpoint", default="production")
    parser.add_argument("--manifest", default="release-plan.json")
    args = parser.parse_args()
    print(
        json.dumps(
            release(
                boto3.client("bedrock-agentcore-control", region_name=args.region),
                args.runtime_id,
                args.version,
                args.expected_version,
                args.endpoint,
                args.manifest,
            )
        )
    )
