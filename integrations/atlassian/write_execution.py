"""Execute an atomically claimed action once; uncertain outcomes are never retried."""

from integrations.atlassian.langchain_atlassian import prepare_atlassian_write
from integrations.atlassian.atlassian_payloads import AtlassianPayloads
from integrations.atlassian.credentials import auth_fingerprint
from integrations.llm.langchain_llm import get_chat_model
from backend.operations import emit_metric


async def send_action(record, auth):
    pending = await prepare_atlassian_write(
        model=get_chat_model(),
        auth=auth,
        tool_name=record["name"],
        arguments=record["args"],
    )
    result = await pending.decide(approved=True)
    args = record["args"]
    if record["name"] == "createConfluenceContent":
        return AtlassianPayloads.page_result(
            result, args["title"], record["space"], args["cloudId"]
        )
    parsed = AtlassianPayloads.jira_result(result, args)
    if parsed["key"] == "created":
        raise RuntimeError("Jira did not confirm an issue key.")
    return parsed


async def execute_action(store, identifier, owner, auth_factory):
    record = store.transition(identifier, owner, "approved", "executing")
    if record is None:
        current = store.get(identifier, owner)
        if current and current["status"] == "succeeded":
            return current["result"]
        raise RuntimeError(
            "Action expired, already executing, or not approved. Check its status."
        )
    try:
        auth = auth_factory(record)
        if auth_fingerprint(auth) != record["auth_fingerprint"]:
            raise RuntimeError("Atlassian authentication changed.")
        result = await send_action(record, auth)
        if not store.transition(
            identifier,
            owner,
            "executing",
            "succeeded",
            changes={"result": result},
            live=False,
        ):
            raise RuntimeError("Could not record the confirmed result.")
        emit_metric("writer", "write_confirmed", ConfirmedWriteCount=1)
        return result
    except BaseException:
        # A timeout/crash may follow an external success. Never reset to approved.
        store.transition(identifier, owner, "executing", "unknown", live=False)
        emit_metric("writer", "write_unconfirmed", UnconfirmedWriteCount=1)
        raise
