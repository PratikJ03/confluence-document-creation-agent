"""Apply bounded retention to existing log groups belonging to one runtime."""

import argparse
import boto3


def configure(client, runtime_id, days=30):
    prefix = "/aws/bedrock-agentcore/runtimes/" + runtime_id + "-"
    groups = [
        group["logGroupName"]
        for page in client.get_paginator("describe_log_groups").paginate(
            logGroupNamePrefix=prefix
        )
        for group in page["logGroups"]
        if group["logGroupName"].startswith(prefix)
    ]
    for name in groups:
        client.put_retention_policy(logGroupName=name, retentionInDays=days)
    return len(groups)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", required=True)
    parser.add_argument("--runtime-id", required=True)
    args = parser.parse_args()
    print(
        "Updated log groups:",
        configure(boto3.client("logs", region_name=args.region), args.runtime_id),
    )
