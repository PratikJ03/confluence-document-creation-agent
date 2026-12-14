"""Review exact saved arguments, then authorize a single local or remote execution."""

import secrets
import time
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from backend import config
from backend.sessions import state_store, SessionAuth
from integrations.atlassian.approval_store import (
    SQLiteApprovalStore,
    DynamoApprovalStore,
)
from integrations.atlassian.credentials import CredentialVault, auth_fingerprint
from integrations.atlassian.write_execution import execute_action
from integrations.agentcore.client import AgentCoreWriteClient
from integrations.aws import aws_client, aws_session


def remote_store():
    if not config.AGENTCORE_APPROVAL_TABLE:
        raise RuntimeError(
            "AGENTCORE_APPROVAL_TABLE must be configured for remote writes."
        )
    return DynamoApprovalStore(
        aws_session().resource("dynamodb").Table(config.AGENTCORE_APPROVAL_TABLE)
    )


def approval_store():
    if config.WRITE_EXECUTION == "local":
        return SQLiteApprovalStore(state_store())
    if config.WRITE_EXECUTION == "agentcore":
        return remote_store()
    raise RuntimeError("WRITE_EXECUTION must be local or agentcore.")


def credential_vault():
    return CredentialVault(aws_client("secretsmanager"), config.ATLASSIAN_SECRET_PREFIX)


def prepare(session, name, arguments):
    if not config.ATLASSIAN_MCP_ENABLED:
        raise HTTPException(409, "Atlassian writes are disabled.")
    if name not in {"createConfluenceContent", "createJiraIssue"}:
        raise HTTPException(422, "Unsupported Atlassian action.")
    try:
        fingerprint = auth_fingerprint(session.auth)
    except RuntimeError:
        raise HTTPException(
            401, "Connect your Atlassian account before preparing a write."
        ) from None
    identifier = secrets.token_urlsafe(24)
    record = {
        "id": identifier,
        "owner": session.owner,
        "name": name,
        "args": arguments,
        "space": config.CONFLUENCE_DEFAULT_SPACE,
        "auth_fingerprint": fingerprint,
        "auth_epoch": session.epoch,
        "status": "prepared",
        "result": None,
        "expires_at": int(time.time()) + config.APPROVAL_TTL_SECONDS,
    }
    if config.WRITE_EXECUTION == "agentcore":
        record.update(credential_vault().publish(session.owner, session.auth))
    approval_store().create(record)
    return public_record(record)


def public_record(record):
    status = record["status"]
    if status in {"prepared", "approved"} and record["expires_at"] <= int(time.time()):
        status = "expired"
    return {
        "id": record["id"],
        "action": {"name": record["name"], "args": record["args"]},
        "status": status,
        "expires_at": record["expires_at"],
        "result": record.get("result"),
    }


def get_record(identifier, owner):
    record = approval_store().get(identifier, owner)
    if record is None:
        raise HTTPException(404, "Pending action not found.")
    return record


async def decide(identifier, session, approved):
    store = approval_store()
    record = get_record(identifier, session.owner)
    if record["status"] == "succeeded":
        return {"result": record["result"]}
    if record["status"] == "rejected" and not approved:
        return {"result": None}
    if record["status"] != "prepared":
        raise HTTPException(
            409,
            "Action already reviewed or executing. Check its status before retrying.",
        )
    if record["expires_at"] <= int(time.time()):
        raise HTTPException(410, "Approval expired. Prepare a new action.")
    if approved:
        try:
            fingerprint = auth_fingerprint(session.auth)
        except RuntimeError:
            raise HTTPException(
                401, "Reconnect Atlassian and prepare a new action."
            ) from None
        if (
            session.epoch != record["auth_epoch"]
            or fingerprint != record["auth_fingerprint"]
        ):
            raise HTTPException(
                409, "Atlassian connection changed. Prepare a new action."
            )
    target = "approved" if approved else "rejected"
    if not store.transition(identifier, session.owner, "prepared", target):
        raise HTTPException(
            409,
            "Action already reviewed or executing. Check its status before retrying.",
        )
    if not approved:
        return {"result": None}
    try:
        if config.WRITE_EXECUTION == "agentcore":
            client = AgentCoreWriteClient(
                runtime_arn=config.AGENTCORE_RUNTIME_ARN,
                qualifier=config.AGENTCORE_QUALIFIER,
                session_id=session.runtime_session_id,
            )
            result = await run_in_threadpool(
                client.execute_write, identifier, session.owner
            )
        else:
            result = await execute_action(
                store,
                identifier,
                session.owner,
                lambda action: SessionAuth(
                    session.owner, action["auth_epoch"], action["expires_at"]
                ),
            )
        return {"result": result}
    except Exception:
        # If dispatch failed before claim, stop delayed requests too. An executing
        # action remains non-retryable until its outcome is confirmed externally.
        store.transition(identifier, session.owner, "approved", "unknown", live=False)
        raise HTTPException(
            502,
            "Could not confirm the action. Check its status and Atlassian before creating another.",
        ) from None
