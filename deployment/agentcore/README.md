# AgentCore development deployment (Phase 1)

GitHub is the source of code and deployment automation. No CodeCommit copy is used.
The runtime supports document generation and rewriting, with optional approved writes described in [Phase 2](PHASE2.md). The Streamlit UI (8501),
FastAPI adapter (8080), Atlassian OAuth, and approved writes remain on the existing host.
Runtime invocation payloads contain no OAuth credentials. Remote publishing retrieves version-bound credentials only after a durable approval claim.

## Current deployment status

The existing project `.env` credentials resolve to account `144831534428` in
`eu-west-1`. STS succeeds. AWS denies `bedrock-agentcore:ListAgentRuntimes` and
`ecr:DescribeRepositories`. No AgentCore runtime or ECR repository has been created
by this integration. AWS CLI's separately configured default credentials are invalid;
use the project credential configuration locally, or a valid deployment role.
Do not copy `.env` credentials to GitHub or bake them into an image.

## One-time AWS administrator setup

1. Create or reuse an IAM OIDC provider for `https://token.actions.githubusercontent.com`,
   audience `sts.amazonaws.com` in the target AWS account.
2. Apply `bootstrap.json` with CloudFormation, specifying that provider ARN and
   `Stage=dev, the exact GitHubOidcSubject, and BedrockModelResources`. Acknowledge
   `CAPABILITY_NAMED_IAM`. This creates a development ECR repository, a runtime
   execution role, and a GitHub deployment role. Review the policy scope before applying;
   supply exact model/profile ARNs including cross-region destination models.
3. The template deliberately references an existing OIDC provider instead of taking
   ownership of the account-wide provider. It retains ECR on stack deletion.
4. The deployment role can publish images and create/update only `document_agent_dev`
   runtimes. Production permissions and deployments are outside Phase 1.

## GitHub configuration

Create a GitHub environment named `agentcore-development`. In repository Actions
variables (not only environment variables), configure:

| Variable | Value |
| --- | --- |
| `AWS_REGION` | `eu-west-1` |
| `AGENTCORE_DEPLOY_ROLE_ARN` | CloudFormation `DeployRoleArn` output |
| `AGENTCORE_EXECUTION_ROLE_ARN` | CloudFormation `RuntimeRoleArn` output |
| `BEDROCK_MODEL_ID` | Existing `.env` `BEDROCK_MODEL_ID` |

OIDC trust is restricted to this repository and the `agentcore-development`
environment. Limit permitted deployment branches for that environment to
`codex/agentcore-phase1`. The workflow also checks the branch. Pull requests run
only tests with no AWS deployment credentials. If the deployment role variable is
missing, deployment is skipped; passing tests alone do not mean AWS was deployed.

Push `codex/agentcore-phase1`, or manually run **AgentCore development** on that
branch after configuring variables. Tests must pass before the ARM64 container is
built and published to ECR. The image tag is the commit SHA; deployment waits for
READY and saves the runtime ARN/version as an Actions artifact and job summary.
If retrying a failed run after its image was already pushed, reuse the published
SHA image and run `deploy.py` rather than overwrite an immutable tag.

## Connect the current backend after deployment

Grant its AWS principal `bedrock-agentcore:InvokeAgentRuntime` on the new runtime ARN
and its endpoint ARNs (`<runtime-arn>/runtime-endpoint/*`). Set these values in the
local `.env`:

```dotenv
DOCUMENT_EXECUTION=agentcore
AGENTCORE_RUNTIME_ARN=<runtime ARN from the successful deployment>
AGENTCORE_QUALIFIER=DEFAULT
```

Restart the backend, then refresh the UI to create a fresh application session.
The backend's AWS credentials sign calls; they are never passed to the runtime.
The runtime's execution role obtains Bedrock credentials through the AWS chain.
Only draft content and its supplied source passages are sent for generation.
Each backend session receives a separate random UUID for AgentCore calls.
Generation is stateless: revisions send the previous draft and its original sources.
The remote adapter closes response streams and does not retry or fall back silently.

Run the full UI check: generate a short draft, verify citations, rewrite using
feedback, confirm the review view updates, then repeat in a second browser session.
Do not mark deployment complete until these checks run against a real runtime.

## Local runtime and rollback

```powershell
python -m uvicorn integrations.agentcore.runtime:app --host 127.0.0.1 --port 8080
```

Use `/ping` for health and `/invocations` for generation. Run this separately from
the normal backend if both would bind 8080. The JSON body uses `operation=generate`
with `topic`, `source_content`, `size`, `space`, and optional `parent_page_id`, or
`operation=revise` with `preview` and optional `feedback`.

For rollback, set `DOCUMENT_EXECUTION=local`, restart the backend, and refresh the UI.
Existing sessions select their execution location when they are created. Backend sessions and local approvals now persist in encrypted state; see the Phase 2 notes.
Version rollback in AWS can use a previous immutable image with `deploy.py`.
The CloudFormation template, workflow, and deployment script still need live AWS
validation once deployment permissions are available.

## Verification performed during implementation

- 41 automated tests passed, including backend-to-runtime generation/revision contract,
  separate session IDs, invalid responses, sanitized failures, and deploy create/update paths.
- Local runtime `/ping` returned Healthy. Real Bedrock generation and rewriting both
  returned HTTP 200 through `/invocations` using the existing `.env` credentials.
- Sample short documents exceeded the target word range; quality reports remain in the
  response. HTTP success does not imply all document quality checks passed.
- Runtime container publication, IAM bootstrap, GitHub OIDC login, and live hosted
  AgentCore invocation remain unverified because deployment permissions are unavailable.

Production release controls and remaining live checks are documented in [PRODUCTION.md](PRODUCTION.md).
