# AWS release and acceptance

The Terraform in this repo deploys the **read-only investigator**. It runs the Next.js dashboard, FastAPI investigator and Java engine with Bedrock and CloudWatch evidence. It does not run the Korson commit proxy or give the investigator authority to apply changes.

| What you want to run | What needs to be set up |
| --- | --- |
| Korson Shadow pilot | One existing agent host, the Python package, a loopback proxy, and a protected writable directory for traces and SQLite. Configure the upstream tool API and its existing credentials. The agent continues to use its own model provider. |
| Active commit guard | Start with a single HTTP route whose upstream enforces a strong `If-Match` condition, correlate reads with `X-Korson-Run`, and set `KORSON_RECEIPT_KEY` through your secret store. For MCP mutations and multi-resource writes, integrate the managed SDK gateway with a registered conditional adapter that checks the full read set during apply. |
| Hosted AI investigator | Bootstrap ECR, build and push the three images, then apply the application stack. Check Bedrock access, the deployment region, the budget email, and AWS account permissions before applying. |

There is no guard-specific Terraform module. A Shadow pilot can run on the same private CPU host as the agent without an additional database or inference service. Use persistent, backed-up storage for pilot evidence. The current transparent proxy keeps in-progress read sets in memory, so route a pilot client to one process and start a new run after a restart. Keep the proxy on loopback.

Terraform defines the environment in two stages. The bootstrap stack creates three immutable ECR repositories. The release script builds and pushes the Java engine, FastAPI agent, and Next.js dashboard and writes the resulting image digests for Terraform. The application stack creates a two-AZ VPC, a private ALB, CloudFront HTTPS, an ECS Fargate service, private encrypted RDS PostgreSQL, CloudWatch logs, IAM, Secrets Manager, and a monthly AWS Budget notification. The UI uses the HTTPS hostname assigned by CloudFront. A custom domain is optional.

The application starts with a real configured Nova model in Amazon Bedrock and real CloudWatch and ECS evidence. The default target is the running AgentReconcile AWS workload. Set the optional Terraform `target` object to investigate a different ECS service, ALB and log group in the same account and region. IAM scopes ECS and Logs to that target and permits metric reads and model inference. The app can issue only the configured read operations. It has no remediation or infrastructure write tool.

## Deploy

Use AWS CLI v2 with an authenticated deployment profile, Terraform 1.14, Docker with Buildx, and PowerShell 7. Keep state and plan files in a protected directory. This release's Terraform state contains generated runtime secrets. A team deployment should configure an encrypted remote state backend with narrowly scoped access before applying.

Use an existing authenticated profile or set up an IAM Identity Center profile with `aws configure sso`, then sign in with `aws sso login --profile <local-sso-profile>`. Use a distinct immutable image release tag for each build you want to deploy. Review each saved Terraform plan before applying. [AWS CLI Identity Center setup](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html)

```powershell
$env:AWS_PROFILE = '<local-sso-profile>'
$env:AWS_REGION = 'us-east-1'
aws sts get-caller-identity

terraform -chdir=ops/aws/bootstrap init
terraform -chdir=ops/aws/bootstrap plan -out=bootstrap.tfplan
terraform -chdir=ops/aws/bootstrap apply bootstrap.tfplan

./ops/aws/publish-images.ps1 -Release 'v0.2.0' -Profile $env:AWS_PROFILE

terraform -chdir=ops/aws/infrastructure init
terraform -chdir=ops/aws/infrastructure plan -var='budget_email=operator@example.org' -out=release.tfplan
terraform -chdir=ops/aws/infrastructure apply release.tfplan
terraform -chdir=ops/aws/infrastructure output url
```

The browser sign-in uses username `operator` and the `operator` field of the runtime secret in AWS Secrets Manager. Retrieve that field through your authorized AWS session. The application role connects to RDS using certificate and hostname verification. A one-shot ECS container creates the database role using the RDS-managed admin secret. The running application containers receive the restricted database credentials.

The product mode routes the home page to the live investigator and disables the scenario endpoints on the dashboard. The Java service and agent API are task-local. The ALB origin is internal. Fargate task ENIs can egress over HTTPS and accept dashboard connections from the ALB security group. The CloudFront-to-ALB hop uses the private VPC origin. Single-operator authentication protects the deployment. For a custom HTTPS hostname, supply `viewer = { domain = "operations.example.org", zone_id = "Z..." }`. Terraform requests and DNS-validates an ACM certificate, configures the TLS 1.2 viewer policy, and adds Route 53 aliases in the existing zone. A team rollout needs an identity provider and per-principal authorization.

## Acceptance checks

1. Verify the deployment reached steady state, the private ALB has healthy targets, and the CloudFront URL rejects unauthenticated dashboard requests.
2. Make ordinary HTTPS requests to the workload, then wait for the configured CloudWatch collection window. Ask the live investigator to explain workload health and request behavior.
3. Verify the response names Bedrock and the configured Nova model. Compare cited measurements with CloudWatch, check provider-reported tokens, and record the total wall-clock time. Examine how the app handles an empty metric series.
4. Verify the run is retrievable by ID. Restart the service and verify the saved record is still available. Test fail-closed behavior by removing access to the target in a disposable environment.
5. Record the model ID, region, real traffic source and window, score each material claim against its cited evidence, and publish observed costs and limitations.

Run `./ops/aws/smoke-live.ps1 -Profile $env:AWS_PROFILE` after deployment for an authenticated Bedrock investigation and PostgreSQL retrieval check. It keeps the retrieved operator credential in process memory and prints run metadata only. The smoke test makes one billable investigation.

## Cost and teardown

The light-usage planning estimate in us-east-1 is **$65–$100/month** for one always-on 1-vCPU/2-GiB Fargate task, one single-AZ `db.t4g.micro` instance with 20 GiB storage, one ALB, and basic usage charges for public IPv4, CloudFront, CloudWatch, ECR, Secrets Manager, and Nova Lite. The Fargate compute estimate is about $36 per 730 hours and the ALB base estimate is about $16 before processed traffic. The remaining range includes the database and variable charges. A 48-hour validation with prompt teardown is estimated at **$5–$10** excluding tax and unusual usage. Extra tasks, traffic, snapshots, prolonged cleanup, or changed rates can increase cost. The AWS Budget notification sends an alert and does not cap spending. Review an AWS Pricing Calculator estimate and prepare a destroy plan for a short acceptance run before applying. [AWS Fargate and ELB sample rates](https://docs.aws.amazon.com/solutions/latest/prebid-server-deployment-on-aws/cost1.html) · [RDS pricing](https://aws.amazon.com/rds/postgresql/pricing/) · [Amazon Nova pricing examples](https://aws.amazon.com/blogs/machine-learning/effective-cost-optimization-strategies-for-amazon-bedrock/).

For a disposable deployment, set `keep_final_snapshot=false` in its Terraform plan only when there is explicit authorization to discard the database on teardown. Otherwise keep the default final snapshot and include its storage in ongoing costs. Run a destroy plan and inspect its scope before applying it. Then remove only the release images you created and destroy the bootstrap repositories if they are no longer needed. Verify the ECS service, ALB, CloudFront distribution, RDS instance and retained snapshots, log groups, runtime secrets, and ECR storage in the target account. Secrets typically have a recovery window. CloudFront disablement and deletion can take several minutes.

## Scope validated locally

Terraform offline validation covers provider schemas and resource graph constraints. Provider mock tests exercise the private database and origin, HTTPS entry, and deployment rollback configuration. An actual AWS plan and apply require AWS credentials with the relevant permissions, and region-specific quotas and Bedrock model access must be checked in that account.
