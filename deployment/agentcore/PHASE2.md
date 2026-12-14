# Phase 2: durable approvals and AgentCore writes

This phase prepares code for GitHub review. No AWS resources are created and no live
Confluence pages or Jira issues are created during implementation.

## Review and execution

1. The backend validates the request and saves the exact action and arguments with
   its owner, current authentication epoch/fingerprint, expiry, and prepared status.
2. The UI reviews that saved action. The decision endpoint accepts a strict boolean;
   no replacement tool arguments are accepted on approval.
3. An atomic transition grants approval once. The executor separately claims approved
   to executing before it contacts Atlassian. Concurrent clicks cannot claim twice.
4. The agent is reconstructed inside that invocation from the saved arguments and
   current credentials. LangChain's approval middleware still gates the tool; it is
   resumed only after the durable human approval and successful execution claim.
5. The confirmed result is saved as succeeded. Repeated requests return that saved
   result. Rejection never invokes a tool. Prepared/approved actions expire.
6. An exception after claim becomes unknown. A process crash can leave executing.
   Neither state is automatically retried. Check Atlassian before creating a new
   action; an external success followed by a lost response cannot be ruled out.

The durable record is the recovery boundary. LangGraph checkpoints are deliberately
short-lived inside a single approved invocation; no interrupted graph, Python agent,
MCP tool closure, or OAuth token is serialized into the approval journal. This avoids
requiring a graph checkpoint to survive across runtime replacements.

## Backend persistence

`backend/state.py` stores encrypted records in SQLite. It atomically consumes OAuth
state and claims local actions. Session keys are hashes of browser session tokens.
The encryption key and database are under `APP_STATE_DIRECTORY`; the Docker named
volume persists both. Protect and back up the directory together. Losing the key
makes those records unreadable. Do not copy it into an image or source control.
The volume must be writable by UID 1000 when running the supplied backend image.

OAuth remains the existing Atlassian browser flow. Tokens/PKCE material stay in
backend encrypted storage, never in frontend state or approval API responses.
Restart preserves auth; logout and reconnect change the authentication epoch.
Automatic refresh or provider-wide token revocation is not implemented: reconnect
when Atlassian credentials expire. Local logout clears this app's persisted session.

SQLite supports one backend host with a shared local data volume, not independent
replicas on separate disks. A distributed backend session store is a later deployment
choice. Keep the existing single-backend topology for this build.

## Optional remote write configuration

Local writes use encrypted SQLite approvals and the current OAuth flow by default.
For an eventual AgentCore deployment, set on the backend:

```dotenv
WRITE_EXECUTION=agentcore
AGENTCORE_RUNTIME_ARN=<runtime ARN>
AGENTCORE_APPROVAL_TABLE=document-agent-approvals-dev
ATLASSIAN_SECRET_PREFIX=document-agent/dev/atlassian
```

Set the same `AGENTCORE_APPROVAL_TABLE` on the runtime, or supply
`--approval-table document-agent-approvals-dev` to `deploy.py`. Generation remains
independently selectable using `DOCUMENT_EXECUTION`. With no table configured, the
runtime refuses write operations.

The updated bootstrap template defines an encrypted DynamoDB table (partition key
`id`, TTL `purge_at`), runtime read/conditional-write permissions, and access to
Secrets Manager under `document-agent/dev/atlassian/*`. It outputs an unattached
`BackendWritePolicyArn` for the trusted backend identity. Keep the configured secret
prefix consistent with the IAM scope. No template is applied as part of coding.

The backend writes approvals to DynamoDB and publishes only the user's access token
and expiry to a versioned Secrets Manager secret per application session. Refresh
tokens remain in the backend. The invocation contains only operation, action ID,
and owner reference. The runtime retrieves the saved approved action, claims it,
then retrieves AWSCURRENT credentials and verifies their version/fingerprint/expiry.
Changing credentials or logging out rotates the secret; old approvals cannot use
an old secret version. Logout must successfully invalidate the remote secret before
reporting success. Permissions to invoke this runtime belong only to the trusted
backend, not directly to browser users.

Logout is checked again just before the tool is sent, but cannot cancel a request
already accepted by Atlassian. Secrets for abandoned sessions need a retention/cleanup
policy in an eventual hosted deployment. Expired approval records cannot execute even
if DynamoDB's asynchronous TTL cleanup has not removed them yet.

## Status and recovery

`GET /writes/{id}` returns only the owner's action, status, expiry, and confirmed result.
It never exposes credential references or fingerprints. The UI retains the action ID
on an uncertain result, hides send controls for submitted/unknown actions, and can
refresh status to recover a result saved after a timeout or backend restart. A full
Streamlit session reset can still lose the client-held ID; there is no action-history
list UI in this phase. Server records remain durable.

During rollback, resolve all submitted writes before changing WRITE_EXECUTION:
local and remote stores are separate, and switching modes does not migrate records.

## Validation limits

Tests cover session/approval reopening, encrypted payloads, expiry, logout/reconnect,
concurrent claims, rejected and unapproved calls, remote credential version changes,
backend-to-runtime reference-only calls, and no retry after an uncertain outcome.
AWS services and Atlassian writes are mocked. Live DynamoDB/Secrets Manager policies,
AgentCore deployment, and authenticated publishing need separate environment checks.
The GitHub workflow tests the Phase 2 branch; automatic deployment stays restricted
to the Phase 1 development branch. This preserves the code-only scope.

Implementation verification: 59 automated tests passed locally. A separate real
Uvicorn process restart recovered a browser session, a saved test identity, and
a pending action; rejecting it after restart sent no external write. The LangChain
approval path was also exercised with a fake model and mocked MCP tool.
