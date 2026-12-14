# Phase 3: release preparation and operations

This is code and configuration for review. Nothing in this phase creates AWS
resources automatically. Main stays unchanged until the team reviews and merges
the AgentCore branches. A production deployment and live sign-off are still pending.

## Release controls

The production workflow is manually dispatched, only from `main`, and uses the
`agentcore-production` GitHub environment with OIDC. Before use, an administrator
must configure required reviewers, prevent self-review where supported, and restrict
the environment to main. YAML cannot create or enforce those repository settings.
Use separate production environment variables for the deployment/execution role
ARNs, model ID, and region. Never reuse the development deployment role for production.

Three workflow actions are available:

- `candidate`: build an ARM64 image, pin its ECR digest, create a new immutable runtime
  version, and create `candidate_<version>`. The named production endpoint stays put.
- `promote`: run generation and rewrite against that named candidate, requiring usable
  output and passing quality reports; then move the production endpoint only if its
  current version equals the operator's explicit expected version.
- `rollback`: move production to a previous READY version using the same expected-
  version guard. It does not regenerate documents or retry previously submitted writes.

All actions run tests first. Production releases are serialized in GitHub Actions.
Manual console changes can still race the control-plane API; coordinate operators.
The release plan, including previous and target versions, is saved before switching
and uploaded even if the switch fails. A failed switch must be inspected before retry.
The job can pass only on main; pushing an AgentCore branch runs CI without deploying.

Use `AGENTCORE_QUALIFIER=production` on the backend. Production startup refuses remote execution with DEFAULT. DEFAULT automatically follows
new runtime versions, so it is not the production release selector. Existing runtime
sessions may remain associated with their previous version: use fresh application
sessions to verify a promotion or rollback. Preserve the backend state volume.

## AWS configuration when deployment is authorized

The single `bootstrap.json` supports `Stage=dev` or `Stage=prod`, creating separate
repositories, roles, tables, and secret prefixes. Supply exact Bedrock model and
inference-profile ARNs in `BedrockModelResources`; wildcards are rejected. Cross-region
profiles need their permitted destination foundation-model ARNs as well.
Supply the exact GitHub OIDC subject for the protected environment; repositories
using immutable subject claims must include their owner/repository IDs. Check the
actual claim rather than guessing it. Stage and environment must match.

The production backend's secret prefix is `document-agent/prod/atlassian`; development
uses `document-agent/dev/atlassian`. Set `AGENTCORE_APPROVAL_TABLE` to the matching
stage's table. The backend policy is an output and must be attached to its trusted
identity separately. Runtime invocation access is for the backend, not browser users.
The runtime's externally accessible invocation surface is protected by AgentCore IAM.
Do not expose the plain runtime container as an unauthenticated public server.

## Backend access and resource limits

Set `APP_ENV=production` and supply the same `BACKEND_API_KEY` (at least 32 random
characters) to the backend and Streamlit server environments. The backend refuses
production startup without it. The frontend sends it server-to-server as X-Api-Key;
it is never put in browser markup or query strings. Keep Compose's localhost bindings.
This service key does not replace end-user login or HTTPS when hosting the UI publicly;
put those behind your organization's authenticated HTTPS ingress.

Requests default to at most 1 MiB (`MAX_REQUEST_BYTES`), enforced even without a
Content-Length header. Each process accepts at most four concurrent HTTP requests
(`MAX_CONCURRENT_OPERATIONS`); health endpoints stay available. Capacity overflow
returns 429, oversized requests return 413, and neither reaches the operation.
Bedrock output is capped using `BEDROCK_MAX_TOKENS`; the deployment helper accepts
1..8192. These limits bound individual requests/processes, not account-wide spending
or service autoscaling. Avoid automatic retry of publishing operations.

## Monitoring and cost alerts

Backend/runtime emit content-free CloudWatch Embedded Metric Format JSON to stdout:
request count, server/client error counts, duration, and confirmed/unconfirmed writes.
Each HTTP response carries a generated X-Request-Id for correlation within that
service. This is request correlation, not full distributed tracing. Metric dimensions
are limited to Service and Environment; session IDs and document titles are excluded.
No request body, OAuth token, service key, or supplied path/query is emitted by this
telemetry. Native AWS AgentCore tracing must be enabled and its data capture reviewed
separately before using it with confidential content.

Runtime stdout is collected by AgentCore. Local/backend Docker stdout needs an
operator-configured CloudWatch log collector before those metrics appear in AWS.
`monitoring.json` defines runtime error/latency alarms, an unconfirmed-write alarm,
and an account-wide monthly budget email alert. SNS alarm delivery requires a valid
configured topic/subscription. The budget is an alert, not a hard spending ceiling;
it includes the account's other workloads. Notifications are inactive until an
operator deploys the template with their destination details.

After log groups exist, run `log_retention.py` with the exact runtime ID to set 30-day
retention only on its groups. Re-run after new endpoints/log groups are created.
Reconcile old session secrets and retained images through an operator-owned cleanup
policy after confirming no pending actions depend on them. No automatic deletion
of credentials, approvals, images, or application data is introduced here.

## Rollback example

Read previousVersion and targetVersion from the release manifest, then:

```powershell
python deployment/agentcore/release.py --region eu-west-1 --runtime-id <id> --version <previousVersion> --expected-version <currentVersion>
```

The first promotion has previousVersion=none, so there is no earlier release to restore; disable ingress and follow the operator recovery procedure if needed.

Never blindly roll back a deployment after another operator has released a newer
version. A code rollback does not undo Confluence pages or Jira issues already created.
Do not reset executing/unknown approval records to approved. Resolve them against
Atlassian before issuing a new action. Changing WRITE_EXECUTION does not migrate
local and remote journals; drain or resolve submissions first.

## Live release sign-off (not yet performed)

1. Verify protected GitHub environment, least-privilege roles, matching model access,
   durable backend volume/backup, and production endpoint configuration.
2. Deploy a candidate and run smoke checks. Oversized or invalid generated documents
   fail the quality gate; investigate rather than bypass it.
3. In a sandbox Atlassian destination, connect OAuth; generate, rewrite, and review;
   reject one action and confirm no item was created.
4. Approve a Confluence page and Jira issue; confirm returned IDs and exact content.
   Repeat the decision request and confirm there is only one item.
5. Verify restart recovery, logout/expiry, unknown-outcome status, metrics/alarm delivery,
   and restoration to the recorded previous version using fresh sessions.
6. Record runtime ARN/version, image digest, GitHub commit, check results, and reviewer
   sign-off. Only then describe the hosted deployment as production verified.

## Implementation validation

Automated tests exercise production key enforcement, body/concurrency limits,
content-free metrics, exact-version deployment waits, guarded promotion/rollback,
quality-gate refusal, log-retention scope, and preservation of the rollback plan
when an endpoint update fails. Live AWS/Atlassian sign-off remains outstanding.
