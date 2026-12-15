# Direct AWS deployment for AgentCore

GitHub stores the code and runs tests/container health checks only. It does not
publish to ECR, sign in to AWS, or deploy the runtime. No GitHub identity provider,
repository AWS secrets, GitHub environment, or federated deployment role is required.

The Streamlit UI (8501) talks to the FastAPI backend (8080). The backend optionally
invokes AgentCore for generation, rewriting, and approved writes. That application
architecture is independent of where source code is stored.

## Current status and required access

The runtime and backend code are tested; no hosted AgentCore deployment has been
verified. The project's existing Bedrock credentials authenticate, but AWS denied
AgentCore runtime listing and ECR repository listing at the last check. Console login
and AWS CLI login are separate; configure an authorized AWS operator profile on the
machine that will build and deploy. Do not paste passwords or secret keys into chat.
Use your organization's SSO/role flow when available.

The machine needs Docker running and Python application dependencies installed.
An authorized AWS administrator applies `bootstrap.json` once using CloudFormation.
Its only parameters are `Stage` (dev or prod) and `BedrockModelResources` (exact model
and inference-profile ARNs, including destination models for cross-region profiles).
It creates a stage-specific ECR repository, runtime execution role, approval table,
and optional operator/backend IAM policies. It creates no AWS login identity or
external identity-provider trust. Acknowledge named IAM resources in the console.

The `DeploymentPolicyArn` output can be attached to an existing authorized AWS
operator identity by an administrator. It grants ECR publication, AgentCore
management/invocation, and permission to pass only this stage's execution role.
The one-time CloudFormation/IAM bootstrap requires separate administrator rights;
the operator policy does not grant permission to administer IAM or attach itself.
The `BackendWritePolicyArn` output is for the trusted application's AWS identity.
No existing identity provider or unrelated AWS role should be edited or deleted.

## Build and deploy directly (PowerShell)

Run from the repository root with a valid AWS CLI profile. The example uses the
development stage in Ireland. Select your own already-configured profile if needed.
The commands publish/create AWS resources; run them only when deployment is intended.

```powershell
$env:AWS_REGION = 'eu-west-1'
aws sts get-caller-identity
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $account -notmatch '^\d{12}$') { throw 'AWS deployment login is not ready' }
$registry = "$account.dkr.ecr.$env:AWS_REGION.amazonaws.com"
$repository = 'document-agent-agentcore-dev'
$revision = git rev-parse HEAD
aws ecr get-login-password --region $env:AWS_REGION | docker login --username AWS --password-stdin $registry
if ($LASTEXITCODE -ne 0) { throw 'ECR login failed' }
docker buildx build --platform linux/arm64 -f deployment/agentcore/Dockerfile -t "${registry}/${repository}:$revision" --push .
if ($LASTEXITCODE -ne 0) { throw 'Image build/publication failed' }
$digest = aws ecr describe-images --repository-name $repository --image-ids "imageTag=$revision" --query 'imageDetails[0].imageDigest' --output text
if ($LASTEXITCODE -ne 0) { throw 'Image lookup failed' }
$image = "${registry}/${repository}@$digest"
```

ECR tags are immutable. If the revision image already exists, reuse its digest
instead of rebuilding that tag. Then deploy using the bootstrap RuntimeRoleArn output:

```powershell
python deployment/agentcore/deploy.py --region eu-west-1 --name document_agent_dev --image $image --role <RuntimeRoleArn> --model <existing-Bedrock-model-ID> --approval-table document-agent-approvals-dev
```

Use `--production` and matching prod resources for a production candidate; see
[PRODUCTION.md](PRODUCTION.md) before changing its named endpoint. The deployment
script waits for the exact new version to be READY. Record its ARN, ID, version,
image digest, and source revision locally. A successful deployment still needs the
smoke and full UI checks below.

## Connect the backend after deployment

Give its AWS identity permission to invoke the deployed runtime and set in `.env`:

```dotenv
DOCUMENT_EXECUTION=agentcore
AGENTCORE_RUNTIME_ARN=<deployed runtime ARN>
AGENTCORE_QUALIFIER=DEFAULT
```

For production use the named `production` endpoint and the production access settings.
Remote approved writes additionally need `WRITE_EXECUTION=agentcore`, the matching
approval table, and the stage's Secrets Manager prefix; see [PHASE2.md](PHASE2.md).
Restart the backend and refresh the UI. OAuth sessions and local approvals persist
in the protected state volume. Tokens are never put in runtime invocation payloads.

Test generation, rewriting, quality reports, and separate user sessions. Test actual
approved publishing only in designated Confluence/Jira test destinations. These live
checks have not been performed against a hosted runtime yet.

## Local runtime and rollback

```powershell
python -m uvicorn integrations.agentcore.runtime:app --host 127.0.0.1 --port 8080
```

Use `/ping` for health and `/invocations` for generation/revision/approved-action
references. Do not run it on the normal backend's port simultaneously. For application
rollback, set DOCUMENT_EXECUTION=local and restart the backend. Resolve in-flight
writes before changing WRITE_EXECUTION; local and remote journals are separate.
For a production version rollback, use the guarded `release.py` command described
in the production runbook. A code rollback does not undo external published items.
