# AWS hosting operator guide

> **Status: partial and not applied.** The local template includes the foundation, CloudFront, log delivery, and the GitHub OIDC deployment role. WP08 adds a guarded uploader and a manual preview workflow. WP09 covers the budget proposal, unprivileged PR checks, and this runbook. No migration resources have been applied or tested live. Do not apply the partial template. GitHub Pages, not Cloudflare, serves the live site.

| Item | Value |
|---|---|
| Status | Local template and uploader; read-only discovery; WP09 cost and CI controls for review. No migration resources applied. |
| Production ready | No |
| Region | `us-east-1` only |
| Live site | GitHub Pages, unchanged. An existing CloudFront distribution holds the apex alias but does not serve production traffic. |
| Baseline | [aws-hosting-baseline.md](aws-hosting-baseline.md) |
| Pending live verification | Approved staging execution (WP10), budget configuration and verification, OIDC assume and negative policy tests, preview and live deployments, log delivery, and separate traffic DNS approval (WP11). |

## Foundation files (WP02 to WP04)

| Path | Purpose |
|---|---|
| `infrastructure/template.yaml` | At `2c5620d71`: content bucket, log bucket, their bucket policies, and the ACM certificate. CloudFront is the WP05 addition. WP05 does not add Route 53 or IAM resources. |
| `infrastructure/stack-policy.json` | Allows updates. Denies replace and delete on both buckets. |
| `infrastructure/parameters.example.json` | Example parameter list. Copy it outside Git before you use it. |
| `infrastructure/requirements-dev.txt` | Pins `cfn-lint==1.61.0` for local lint. |
| `infrastructure/tests/test_foundation.py` | Six foundation tests for the template and stack policy at `2c5620d71`. |

## Parameters

| Name | Type | Default | Rule |
|---|---|---|---|
| `DomainName` | String | None (required) | Lower-case DNS name with at least one dot, such as `major.io`. Maximum 64 characters. ACM limits the common name to 64 octets. |
| `IncludeWww` | String | `"false"` | `"true"` adds `www.<DomainName>` to the certificate and, in WP05, to CloudFront only if `AttachSiteAliases` is also `"true"`. Keep `"false"` for staging and the apex transfer. See the [`www` redirect and CAA gates](#wp05-cloudfront-design) before setting `"true"`. |
| `AttachSiteAliases` (WP05) | String | `"false"` | `"false"` creates the target distribution without site aliases. `"true"` declares the apex alias and, only if `IncludeWww` is `"true"`, the `www` alias. For this migration, do not set `"true"` until the approved apex transfer succeeds. |
| `ContentNoncurrentRetentionDays` | Number | `7` | Days to keep noncurrent content versions. Minimum 1. Changing it needs operator approval. |
| `LogRetentionDays` | Number | `365` | Days to keep log objects. Minimum 1. Changing it needs operator approval. |
| `ExistingGitHubOidcProviderArn` (WP07) | String | None (required) | Exact ARN of the account's existing GitHub OIDC provider. Keep the value outside Git. Use the sentinel `CREATE` only when no provider exists and the operator explicitly approves creating one in this stack. See [WP07](#wp07-github-oidc-and-deployment-role). |
| `BudgetAlertEmail` (WP09) | String | None (required) | Operator-approved recipient for both alerts. Keep the real address outside Git. |
| `BudgetLowerThresholdUsd` (WP09) | Number | `5` | Lower actual-spend alert in USD. Must be positive and strictly below the upper threshold. The operator checks this before approval. |
| `BudgetUpperThresholdUsd` (WP09) | Number | `10` | Upper actual-spend alert and monthly budget amount in USD. Must be positive and strictly above the lower threshold. The operator checks this before approval. |

The parameters file is a native CloudFormation list of `ParameterKey` and `ParameterValue` objects. See `infrastructure/parameters.example.json`. AWS CLI v2 accepts it with `file://`. WP06 adds no parameters; the `cloudfront/` prefix is fixed by the delivery configuration.

The example has no secrets. If your real overrides are sensitive, keep them out of Git. Store the real file outside the repository, for example under `~/.config/major-io-aws/`. The repository `.gitignore` does not ignore parameter files, so never create the real file inside the worktree.

## Outputs

Outputs appear only after the stack reaches `CREATE_COMPLETE` or `UPDATE_COMPLETE`. The stack does not complete until the certificate is `ISSUED`, so do not rely on outputs during the ACM step.

For WP05 staging, read `DistributionId` and `DistributionDomainName` from the completed stack.

| Output | Value |
|---|---|
| `ContentBucketName` | Bucket that stores the built static site |
| `LogBucketName` | Bucket that stores log objects |
| `CertificateArn` | ACM certificate ARN. Validate it with DNS records outside the stack. |
| `DeploymentRegion` | Region where the stack ran |
| `DistributionId` | Target CloudFront distribution ID |
| `DistributionDomainName` | Generated CloudFront hostname for staging |
| `DeployRoleArn` (WP07) | IAM role that the main-branch GitHub Actions workflow assumes through OIDC |

`DeployRoleArn` is a WP07 output. It does not exist until the WP07 template change is applied and the stack completes; confirm it with `describe-stacks` before adding it to GitHub. Do not put the ARN in Git.

Retrieve them after completion:

```bash
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query 'Stacks[0].Outputs' --output table
```

## Protections

| Resource | Protection |
|---|---|
| `ContentBucket` | `Retain` on delete and replace. SSE-S3 (AES256). All public access blocked. `BucketOwnerEnforced`. Versioning on. Noncurrent versions expire after `ContentNoncurrentRetentionDays`. Incomplete multipart uploads abort after 7 days. Expired delete markers are removed. |
| `LogBucket` | `Retain` on delete and replace. SSE-S3. All public access blocked. `BucketOwnerEnforced`. Objects expire after `LogRetentionDays`. No versioning. |
| `ContentBucketPolicy`, `LogBucketPolicy` | Deny any request that does not use TLS. These policies have no `Retain`. |
| `SiteCertificate` | DNS validation. The template creates no Route 53 records. The `www` name is added only when `IncludeWww` is `"true"`. |
| Stack policy | Allows `Update:*`. Denies `Update:Replace` and `Update:Delete` on both buckets. |

Notes:

- Bucket names are not fixed in the template. CloudFormation generates them.
- A stack policy applies to updates only. It does not block `DeleteStack`. Termination protection blocks stack deletion. `Retain` protects the buckets, not the stack.
- Never bypass `Retain`, termination protection, or the stack policy without a separately approved procedure.

## WP05 CloudFront design

- CloudFront reads from the private content bucket's regional S3 REST endpoint, not an S3 website endpoint. Origin Access Control (OAC) signs the origin requests. The bucket policy grants CloudFront `s3:GetObject` for the target distribution only. Keep S3 public access blocked.
- Viewers use `GET` and `HEAD`; HTTP redirects to HTTPS. Enable gzip and Brotli compression for eligible responses. The cache key uses the object path and the normalized `Accept-Encoding` for compression variants, not cookies, query strings, or other viewer headers. This does not remove query strings from viewer redirects.
- On the shared distribution, CloudFront's `redirect-to-https` viewer protocol policy runs before the viewer-request function canonicalizes the host. With `www` enabled, `http://www.major.io/` therefore takes two hops: first to `https://www.major.io/`, then to `https://major.io/`. The [current GitHub Pages baseline](aws-hosting-baseline.md#live-http-baseline) redirects directly to `https://major.io/` in one hop.
- Keep `IncludeWww="false"` until the operator explicitly accepts the two-hop difference or chooses another design, and the [CAA gate](#caa-check-before-any-www-name) is met. Before enabling `www` for public traffic, verify the actual HTTP `Location` chain in an approved staging check and confirm it matches the accepted design.
- Map origin `403` and `404` responses to Hugo's `/404.html` with HTTP status `404`. A private S3 origin can return `403` for a missing key. This mapping also hides real origin permission failures from viewers. If a known uploaded page returns `404`, check that the object exists and verify the OAC and bucket policy before concluding it is missing.
- Preserve Hugo's directory index routes for both extensionless and dotted slugs, and leave direct asset paths intact. Do not assume any dot makes a path a file. Preserve slash redirects and their query strings as shown in the [HTTP baseline](aws-hosting-baseline.md#live-http-baseline).
- Keep the baseline RSS copy at `public/feed/index.xml`: `/feed/` serves that object and `/index.xml` still works. Do not infer `/feed/rss` or `/feed/atom` redirects from `static/_redirects`; GitHub Pages returns `404` for them.

These are expected behaviors of the template, not live CloudFront results.

## WP06 standard logging v2

Status: implemented in the template, not applied. No migration log bucket, delivery, or log object exists yet. Nothing in this section is observed output.

CloudFront standard logging v2 delivers to the private `LogBucket` through CloudWatch Logs delivery resources in `us-east-1`. Do not enable legacy ACL-based CloudFront logging and do not add a CloudWatch log group.

| Resource | Configuration |
|---|---|
| `AWS::Logs::DeliverySource` | `ResourceArn` is the target distribution ARN. `LogType` is `ACCESS_LOGS`. |
| `AWS::Logs::DeliveryDestination` | S3 destination for the log bucket. `OutputFormat` is `json`. |
| `AWS::Logs::Delivery` | Source and destination ARNs, the fields below, `S3SuffixPath` `cloudfront`, and `S3EnableHiveCompatiblePath` `true`. |
| `LogBucketPolicy` | Allows the log delivery service principal to write under `cloudfront/`, restricted by source account and delivery source ARN. The delivery depends on this policy. |
| Lifecycle | `LogRetentionDays` (default 365) expires objects. No versioning. |

The object key starts with the explicit `cloudfront/` prefix, then Hive date partitions for year, month, and day, which is the plan's `/{yyyy}/{MM}/{dd}` layout. The exact emitted key comes from the delivery configuration and the Hive setting. Confirm it from the first delivered objects; it is unverified.

Record fields:

`date`, `time`, `c-ip`, `c-country`, `asn`, `x-host-header`, `cs-uri-stem`, `cs-method`, `cs(User-Agent)`, `cs(Referer)`, `sc-status`, `sc-bytes`, `x-edge-result-type`, `x-edge-location`, `time-taken`, `x-edge-request-id`, `cs-protocol`, `cs-protocol-version`, `ssl-protocol`.

These fields support traffic, cache, status, latency, protocol, and geographic summaries. Excluded on purpose: `cs-uri-query`, cookies, `x-forwarded-for`, and request bodies. `cs-uri-stem` is the path CloudFront received. Whether it shows the original viewer path or a function-rewritten key is unverified. Do not assume either behavior until a labeled request is checked.

Privacy:

- `c-ip` is personal data. `cs(Referer)` can contain full URLs, including query strings with tokens, email addresses, or search terms. `cs(User-Agent)` can identify a client. Treat every log object as sensitive.
- Do not paste raw log lines, object keys, or samples into Git, tickets, chat, or pull requests. Report aggregates only.
- The log bucket is private, TLS-only, and encrypted with SSE-S3. Read it only with a separate read-only log-reader identity, never with the deployment role.
- Retention is `LogRetentionDays`, default 365. Shortening it needs operator approval because it destroys the available history.

Delivery behavior:

- A new delivery can take up to 12 hours to set up, and records can arrive up to 24 hours late. These limits come from reviewed AWS documentation, not a live run.
- Delivery is best effort. Records can be delayed, duplicated, or missing, and a quiet prefix does not prove that logging is broken.
- The staging distribution only produces records when it receives requests. Generate identified test requests before judging delivery.
- Do not promise complete audit coverage from these logs.

Unverified until an approved live delivery:

- Live JSON schema, field names, and field types.
- Compression and file extension. This guide assumes gzip for downloads; confirm it from the first objects.
- The exact key and Hive partition segments under `cloudfront/`.
- Cache hits, redirects, and 404 records. The plan expects `x-edge-result-type` and `sc-status` to show them, but no record has been checked.
- Correlation through `x-edge-request-id`, including whether it survives function rewrites and invalidations.
- That anonymous `GetObject` and `ListBucket` on the log bucket are denied.

### Retrieve a bounded prefix (read-only)

Use an approved read-only profile. Keep the local copy private, bounded to one date, and remove it after the summary.

```bash
export AWS_PROFILE="<approved-read-only-log-profile>"   # separate from the deploy role
export REGION=us-east-1
export LOG_BUCKET="<LogBucketName output>"
PRIVATE_DIR="$HOME/.local/state/major-io-logs/$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p -m 700 "$PRIVATE_DIR"

# 🔎 Metadata only. Stop after 20 keys, then choose one date prefix.
aws s3api list-objects-v2 --region "$REGION" --bucket "$LOG_BUCKET" \
  --prefix "cloudfront/" --max-items 20 \
  --query 'Contents[].[Key,Size,LastModified]' --output table

# 📥 Preview the bounded download, then run it without --dryrun.
aws s3 cp --recursive --dryrun \
  "s3://$LOG_BUCKET/cloudfront/<partition from the listing>/" "$PRIVATE_DIR"
aws s3 cp --recursive --only-show-errors \
  "s3://$LOG_BUCKET/cloudfront/<partition from the listing>/" "$PRIVATE_DIR"
```

Notes:

- Do not use `--no-sign-request`. That would test anonymous access, not the approved identity.
- Keep the prefix to one date partition, not the whole bucket. `aws s3 cp --recursive` does not delete, unlike `sync`.
- The `<partition from the listing>` placeholder is deliberate because the live key layout is unverified.
- `umask 077` and mode 700 keep IP addresses and referrers private. Remove the directory after the summary.

### Summarize locally with Polars

Tested locally on 2026-11-28 with synthetic gzip JSONL outside the repository. The run asserted one path count of 2 and a status 200 count of 4. Polars `scan_ndjson` detects gzip from the `.gz` suffix, so keep the downloaded suffix. Adjust the path and fields after the live schema is verified.

```python
# 🧮 Local aggregation only. Prints counts, never raw log lines.
import glob
import polars as pl

paths = sorted(glob.glob("logs/**/*.gz", recursive=True))
if not paths:
    raise SystemExit("no .gz log files under logs/")

logs = pl.scan_ndjson(paths, infer_schema_length=10_000).with_columns(
    pl.col("sc-status").cast(pl.Int64)
)

print("Top paths")
print(
    logs.group_by("cs-uri-stem").len()
    .sort("len", descending=True)
    .head(10)
    .collect()
)

print("Status counts")
print(logs.group_by("sc-status").len().sort("sc-status").collect())
```

If the delivered files are not gzip or not line-delimited JSON, decompress them first, or use `pl.read_json` for a JSON array. That variant is unverified.

Do not commit downloaded files or converted copies. The summary is counts only, but paths and referrers can still be sensitive, so review it before sharing.

### Troubleshooting delivery and drift

Source and sink are separate:

- Source: the `DeliverySource` must point at the target distribution ARN and use `ACCESS_LOGS`. Check it with `aws logs get-delivery-source --name "<source name>"`.
- Sink: the `DeliveryDestination`, the `Delivery`, the bucket policy, and the `cloudfront/` prefix must agree. Check `get-delivery-destination`, `get-delivery --id`, and the bucket policy. One source can feed several deliveries.
- If objects are absent, first confirm that the distribution served requests in the window, then allow for the 12-hour setup and 24-hour late delivery limits.
- If delivery exists but writes fail, check the bucket policy conditions, the bucket region, and the lifecycle rule. Do not open the bucket to make delivery pass.
- If the listing itself returns `AccessDenied`, first check the separate log-reader identity, bucket output, and allowed prefix. Reader access and delivery write access are independent. If delivery is still missing after the expected window, record the request time, distribution ID and delivery state privately, then review the source, destination and policy together before proposing a fix. Retest with fresh labeled traffic after any approved fix.

AWS Logs can add or require a bucket policy statement for the delivery. If CloudFormation does not declare that statement, drift detection reports the bucket policy as modified, and a later stack update can remove it. Do not overwrite or clean the policy by hand. Capture the service statement, add it to the template policy in a reviewed change set, and make the delivery depend on the policy. Recheck `LogBucketPolicy` drift after the update.

Do not diagnose by copying raw log content. Metadata from `list-objects-v2` and the delivery configuration are enough to find most failures.

## WP07 GitHub OIDC and deployment role

Status: implemented in the template, not applied. No migration OIDC role, trust policy, or GitHub variable is configured. The deployment workflow is WP08.

### Reuse the existing provider

Discovery found one GitHub OIDC provider, and its client ID list includes `sts.amazonaws.com`. Reuse it and do not create a duplicate.

| Parameter | Type | Default | Rule |
|---|---|---|---|
| `ExistingGitHubOidcProviderArn` | String | None (required) | Exact ARN of the account's existing GitHub OIDC provider. Provide it out of band; do not put the ARN in Git. Use the sentinel `CREATE` only when no provider exists and the operator explicitly approves creating one in this stack. |

The template must create `AWS::IAM::OIDCProvider` only for `CREATE`, and must not create it when an ARN is supplied. Do not import the shared provider into the stack. Do not enable both behaviors.

### Trust policy

| Claim | Required value |
|---|---|
| `aud` | `sts.amazonaws.com` |
| `sub` | `repo:major/major.io:ref:refs/heads/main` |

- Use exact `StringEquals` conditions. No `StringLike` wildcards on repository, branch, or audience.
- No GitHub environment by default. If one is adopted later, the subject becomes `repo:major/major.io:environment:<name>`, the environment must enforce branch restrictions, and the branch subject must be removed. Never combine branch and environment subjects.
- The `Federated` principal is the provider ARN from the parameter. It is not the role, the distribution, or the bucket.
- Keep pull request, fork, and other repository subjects out of the trust policy. Test them in WP08; a template review is not proof.

### Role and permissions

The role has no `RoleName`, so CloudFormation generates the name. Its change set needs `--capabilities CAPABILITY_IAM`; do not add `CAPABILITY_NAMED_IAM`.

| Scope | Actions | Notes |
|---|---|---|
| Content bucket | `s3:ListBucket`, `s3:GetBucketLocation` | Bucket ARN only. |
| Content objects | `s3:PutObject`, `s3:PutObjectAcl`, `s3:DeleteObject` | Allow scoped to `.../*` in the content bucket; all three actions are unconditionally denied by `PreviewOnlyDeny` during preview. |
| Distribution | `cloudfront:CreateInvalidation`, `cloudfront:GetInvalidation` | Allow scoped to the target distribution; `CreateInvalidation` is unconditionally denied by `PreviewOnlyDeny` during preview. |

Why `s3:PutObjectAcl`: pinned s3deploy v2.16.0 sends `x-amz-acl: bucket-owner-full-control` (`lib/s3.go:134`). The bucket stays `BucketOwnerEnforced`; this ACL grants no public access.

Excluded on purpose: `s3:GetObject`, all log bucket actions, `s3:DeleteObjectVersion`, `s3:ListBucketVersions`, versioning changes, `cloudfront:UpdateDistribution`, CloudFormation, IAM, and access to any other bucket. Do not add `s3:*` or a wildcard resource to make an upload pass.

### Separate identities

| Job | Identity | Allowed |
|---|---|---|
| CloudFormation operator | Approved short-lived human profile | Change sets, stack updates, stack policy, termination protection |
| Deployment | GitHub OIDC deployment role | Preview reads only: `PreviewOnlyDeny` blocks content writes, deletes, ACL changes, and invalidation creation even if `-try` is accidentally omitted. Live requires a separately approved CloudFormation change set to remove the deny. |
| Log reading | Separate read-only profile or role | `ListBucket` and `GetObject` on the log bucket prefix only |

Never reuse one identity for two jobs. The deployment role must not read logs, change infrastructure, or read content objects back.

### Negative checks

Before any live workflow, require all of these to fail:

- Assume the role from a pull request subject, a fork, another repository, or a non-`main` branch.
- Assume the role with a different audience.
- Read a log object, list the log bucket, get a content object, update the distribution, change the stack, or touch IAM with the deployment role.
- While `PreviewOnlyDeny` is in place, verify it blocks content uploads, ACL changes, deletes, and new invalidations regardless of CLI flags. Do not bypass the deny with another identity.

The template review and static tests only show the intended policy. Real workflow and `sts:AssumeRoleWithWebIdentity` tests remain pending and need operator approval. Do not run them from a docs change.

### Repository variables (no secrets)

After the stack completes, set these repository variables, not secrets: `AWS_DEPLOY_ROLE_ARN` (from `DeployRoleArn`), `AWS_REGION`, `AWS_CONTENT_BUCKET`, and `AWS_CLOUDFRONT_DISTRIBUTION_ID`. This docs change does not modify GitHub, and WP08 owns the workflow. Do not store static AWS keys.

## WP08 s3deploy and GitHub Actions

Status: implemented locally, not live verified. The AWS preview workflow, upload, invalidation, and OIDC assume tests remain unverified. WP07 negative trust and policy tests must pass before the first live deployment.

### Files and safety defaults

| Path | Purpose |
|---|---|
| `.github/workflows/deploy-aws.yml` | Manual dispatch on `main` only, with separate jobs. Hugo builds without AWS credentials or an OIDC token; the preview job alone has `id-token: write` and consumes the site as data. Actions are pinned by SHA. `aws-production` serializes runs without canceling one in progress. |
| `scripts/deploy-aws.sh` | `--mode validate` checks the artifact locally; preview is the default and uses `-try`. Live runs preflight, upload, and postflight before creating one `/*` invalidation. |
| `.s3deploy.aws.yml` | AWS uploader config: `public/`, `us-east-1`, gzip off, `bucket-owner-full-control`, `max-delete: 256`, hidden-path exclusion, and first-match cache routes. |
| `infrastructure/tests/test_aws_deploy.py` | Offline tests for guards, preview, live ordering, failures, cache routes, and workflow invariants. |

The helper selects `.s3deploy.aws.yml` explicitly. GitHub Pages remains unchanged.

Build a fresh `public/` tree. The build job runs `--mode validate` before packaging; the preview helper checks the tree again after download. Validation rejects symlinks and special files, requires nonempty `index.html`, `404.html`, `sitemap.xml`, `index.xml`, and `feed/index.xml`, and counts at least 1,000 eligible files. Only visible regular files qualify. Hidden paths are omitted from both the artifact and the upload, including `.well-known/webfinger`.

### Repository variables (after approval)

Create these in GitHub only after the stack completes and the operator approves. Read them from stack outputs, not guesses. Store variables, never secrets, and never static AWS keys.

| Variable | Source output | Value |
|---|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `DeployRoleArn` | Deployment role assumed through OIDC |
| `AWS_REGION` | `DeploymentRegion` | `us-east-1` |
| `AWS_CONTENT_BUCKET` | `ContentBucketName` | Private content bucket |
| `AWS_CLOUDFRONT_DISTRIBUTION_ID` | `DistributionId` | Target distribution for the wildcard invalidation |

```bash
aws --profile "${APPROVED_OPERATOR_PROFILE:?Set the approved CloudFormation profile}" \
  cloudformation describe-stacks --region us-east-1 --stack-name major-io \
  --query 'Stacks[0].Outputs' --output table
```

### Pin the CLI and build locally

From the repository root in a clean checkout, use one Bash session for the following blocks. This example downloads and verifies the same Linux x86-64 s3deploy archive as CI and tells the helper to use that exact binary:

```bash
set -euo pipefail
tool_dir=$(mktemp -d)
trap 'rm -rf -- "$tool_dir"' EXIT
archive=s3deploy_2.16.0_linux-amd64.tar.gz
digest=66ea2e9fe04b28784899c9d76c3813ffcd39ae602cc3933b205daa23a553f6dc
curl --fail --silent --show-error --location \
  --output "$tool_dir/$archive" \
  "https://github.com/bep/s3deploy/releases/download/v2.16.0/$archive"
printf '%s  %s\n' "$digest" "$tool_dir/$archive" | sha256sum --check --strict -
tar -xzf "$tool_dir/$archive" -C "$tool_dir" s3deploy
export S3DEPLOY_BIN="$tool_dir/s3deploy"
```

Use Hugo `0.170.1`, the current `.hugo-version` pin. Build with the same settings as CI and make the RSS compatibility copy:

```bash
HUGO_VERSION=$(cat .hugo-version)
[[ $(hugo version) =~ ^hugo[[:space:]]v${HUGO_VERSION//./\\.}(-[[:xdigit:]]{7,40})?([+[:space:]]|$) ]]
HUGO_ENVIRONMENT=production HUGO_ENV=production \
  hugo --gc --minify --cleanDestinationDir --baseURL "https://major.io/"
mkdir -p public/feed
cp public/index.xml public/feed/index.xml
scripts/deploy-aws.sh --mode validate
```

### Temporary credentials and preview

Use only an operator-approved, short-lived CLI v2 profile in a clean credential environment. Set `APPROVED_AWS_PROFILE`, `APPROVED_AWS_ACCOUNT`, and `APPROVED_AWS_CALLER_ARN` to the approved profile, account, and exact STS caller ARN. Set the target variables from the verified stack outputs. Run this check before preview and repeat it immediately before any live mutation:

```bash
set -euo pipefail
export AWS_PROFILE="${APPROVED_AWS_PROFILE:?Set the approved AWS profile}"
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_SECURITY_TOKEN
expected_identity="${APPROVED_AWS_ACCOUNT:?Set the approved account}"$'\t'"${APPROVED_AWS_CALLER_ARN:?Set the approved caller ARN}"
identity=$(aws sts get-caller-identity --region "$AWS_REGION" \
  --query '[Account, Arn]' --output text)
[[ $identity == "$expected_identity" ]]
export AWS_CONTENT_BUCKET="${AWS_CONTENT_BUCKET:?Set the ContentBucketName output}"
export AWS_CLOUDFRONT_DISTRIBUTION_ID="${AWS_CLOUDFRONT_DISTRIBUTION_ID:?Set the DistributionId output}"
```

Preview is the default. It passes `-try` and reports what would change. The role's temporary `PreviewOnlyDeny` unconditionally blocks S3 writes, ACL changes, deletes, and new CloudFront invalidations even if `-try` is accidentally omitted.

```bash
scripts/deploy-aws.sh
```

Do not add `-force`, `-distribution-id`, or static keys to preview.

### Authorization and serialized live releases

Before the first live run, complete the WP07 negative tests and use a separately approved CloudFormation change set to remove `PreviewOnlyDeny`. Do not bypass it with another identity. The workflow stays fixed to preview until a separate review approves enabling live mode.

A local live run and a CI live run need separate approvals. Do not overlap them or start a second local release. CI uses `aws-production` concurrency with `cancel-in-progress: false`; local operators must enforce the same serialization. Never cancel an in-flight release.

```bash
# 🚀 Only after deny removal, explicit run approval, and a fresh identity check.
scripts/deploy-aws.sh --mode live
```

S3 sync is not atomic: uploads and deletes are interleaved while readers can see the bucket. Hashed asset names make one build's assets immutable for cache purposes, but the uploader deletes objects absent from the new build. Prior hashed assets are therefore not a rollback store. Content bucket versioning keeps noncurrent versions for the retention window, but the deployment role cannot read or restore them. Roll back by redeploying the previous known-good Git revision with the same pinned tooling and invalidating `/*`.

### Deletes, verification, and invalidation

`max-delete: 256` truncates a larger delete set instead of failing. The helper's preflight `-try` checks that the plan covers every eligible file and halts before writes if more than 256 deletes are pending. After upload, a second `-try` requires zero pending uploads or deletes and a skip count equal to the eligible file count. This verifies content and key convergence as reported by s3deploy, not metadata. Do not loop uploads to clear the cap or raise it without review.

On success, the helper creates exactly one explicit `/*` invalidation. Capture its ID and, if release verification needs it, wait for completion:

```bash
aws cloudfront wait invalidation-completed \
  --distribution-id "$AWS_CLOUDFRONT_DISTRIBUTION_ID" --id "<Invalidation.Id>"
```

If the upload, verification, or invalidation fails, the helper exits nonzero and does not invalidate after a failed upload or verification. Do not announce success. For a partial upload, inspect the preview plan and use an approved serialized live run of the intended or last known-good revision. Do not invalidate unverified content.

### Diagnose unexpected 403/404 and stale responses

- On the generated CloudFront hostname, compare a known page, a direct asset, and a deliberately missing path. Capture status, `Location`, `Age`, `X-Cache`, and `x-amz-cf-id` for comparison. A viewer `404` can be a mapped origin `403`; the error page alone does not identify the cause.
- For a known page, check the slash redirect and expected `index.html` key against the built artifact. Have an authorized operator verify that exact S3 key, including case, and verify the distribution's regional REST origin, OAC, and bucket policy source ARN. Check that `/404.html` is also present. Do not make S3 public or grant the deploy role content reads. Use [private log diagnostics](#troubleshooting-delivery-and-drift) when records are available.
- If the origin is correct but the edge is stale, use the invalidation ID or read-only invalidation history to check whether the request was accepted, then wait for `Completed`. A CLI error or timeout is not proof that nothing was submitted. If nothing was submitted and the origin is verified, fix the failure and use the normal approved, serialized release flow. Do not issue repeated raw invalidations. A query string does not bypass this cache key.
- Retest the exact affected paths after completion with a fresh client to rule out browser caching. If an error or bad release persists, stop and diagnose the origin, behavior, and cache headers; if needed, use the approved [rollback procedure](#rollback-and-cleanup) and redeploy the last known-good revision. Do not change traffic DNS to fix a staging issue.

### Metadata-only changes

s3deploy can skip objects with unchanged content even when their metadata differs. For an approved one-off correction, separately review a temporary helper change that adds `-force` only to the mutating upload invocation. Keep both `-try` passes, key-count and deletion-cap checks, tree validation, and release serialization intact. Run the helper through the normal live approval and authorization gates. Expect a full re-upload. Do not add `-force` to the workflow or use raw upload or invalidation commands. Verify the actual headers with an authorized read identity, not by granting content reads to the deployment role. Do not announce success based on postflight alone.

### Do not weaken security to make an upload pass

An AccessDenied or ACL error is a signal to review the role, bucket ownership, and config. Do not enable public ACLs, public bucket access, ACL-based public reads, `s3:*`, content-read or version-delete permissions, or static keys to make a release succeed. Keep the CloudFormation operator, deployment, and log-reading identities separate.

### Local evidence so far

The checksum-verified s3deploy v2.16.0 release ran against Moto on loopback with 1,000 eligible objects and a fake invalidation command. Preview made no mutations; the sync skipped unchanged objects, updated a changed object, deleted a removed object, and excluded WebFinger. Metadata-only changes required `-force`. Offline tests exercise the helper's failure guards. No AWS account, CI runner, or CloudFront edge was involved.

## WP09 PR and local checks (no AWS calls)

Ordinary PR checks cover CloudFormation lint, offline infrastructure tests (including security invariants and inline CloudFront rewrite behavior), workflow lint with `actionlint`, and a production Hugo build. They need no AWS credentials or OIDC token and do not create or execute change sets. Keep them separate from the approved main-only AWS preview.

When updating tools, review the release notes and update the relevant pins and checksums together: the dev requirements for `cfn-lint`, the workflow pin for `actionlint`, `.hugo-version` for the deploy Hugo version, and any workflow-specific Hugo pin. Review the declared minimum in `hugo.yaml` if compatibility changes. Update action SHAs with the corresponding releases and rerun the affected offline checks in the PR. Keep local examples in sync with the workflows.

Run these from the repository root:

```bash
# 🔍 Lint the template with the pinned cfn-lint
uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt cfn-lint -r us-east-1 -t infrastructure/template.yaml

# 🧪 Run the infrastructure tests
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt python -m unittest discover -s infrastructure/tests -v
```

Foundation run on 2026-11-28, about 3:27 PM America/Chicago: `cfn-lint` exited 0 and all six tests passed. These results do not cover WP05.

WP05 verification at `4618e5b3e`: pinned `cfn-lint` passed and all 13 tests passed. See the evidence ledger for the separate AWS template validation result.

## WP09 budget proposal and cost model

The proposed `MonthlyCostBudget` (`AWS::Budgets::Budget`) tracks **monthly actual USD charges** without project or service filters. Two `GREATER_THAN` notifications email the approved recipient when tracked actual spend exceeds, not merely equals, each threshold. The defaults are **$5 and $10**; `BudgetUpperThresholdUsd` also sets the budget amount. Before any live configuration, the operator must check that both amounts are positive and the lower amount is strictly below the upper amount, confirm the billing scope and required `BudgetAlertEmail`, and explicitly approve the configuration. Review existing budgets first to avoid duplicate alerts. After approved configuration, verify the budget period, actual (not forecast) thresholds, billing scope, and recipient. No paid monitoring is part of this proposal.

The budget does not isolate the site. In a member account it covers that member's billing view; in the management or payer account an unfiltered budget can cover consolidated charges across member accounts. Shared and unrelated charges in the applicable view can trigger it. Confirm which billing view applies before approval. AWS updates budget data about every 8 to 12 hours, with additional billing and notification lag possible. Alerts are not spending caps and do not stop traffic or charges. See [AWS Budgets guidance](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html).

Use CloudFront **pay-as-you-go**, initially `PriceClass_All` unless measured traffic supports a cheaper class. This is not a CloudFront flat-rate plan. AWS documents monthly allowances of 1 TB transfer, 10 million eligible requests, and 2 million CloudFront Functions invocations, shared across the consolidated billing organization, not reserved for this site. Check remaining shared allowance and applicable rates before relying on it. See [pay-as-you-go pricing](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/) and the [CloudFront FAQ](https://aws.amazon.com/cloudfront/faqs/).

Example monthly estimate, assuming the shared allowances have room, S3 Standard in `us-east-1`, and stable volume:

| Component | Assumed usage and estimated charge |
|---|---|
| CloudFront CDN | 30 GB viewer transfer and 300,000 eligible requests: $0 within the shared allowance; overage depends on usage and geography. |
| CloudFront Functions | 300,000 invocations: $0 within the shared allowance. |
| Invalidations | 20 releases with one `/*` path each: $0 if within the first 1,000 paths per account per month; $0.005 per extra path. A wildcard counts as one path. See [invalidation pricing](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/PayingForInvalidation.html). |
| S3 current content | 2 GB average at $0.023/GB-month: $0.046. |
| S3 noncurrent content | 0.15 GB average at the default 7-day retention: about $0.0035. Larger or more frequent releases can increase this. |
| S3 log retention | 0.25 GB new logs per month with 365-day retention: about 3 GB at steady state, or $0.069/month. The log bucket is not versioned. |
| S3 requests | 12,000 PUT/LIST (including log writes) at $0.005/1,000 and 100,000 GET (including origin misses and log reads) at $0.0004/1,000: $0.10. |
| Standard log delivery | JSON delivery to S3 has no additional delivery fee; S3 storage and requests above still apply, and Parquet conversion costs extra. See [standard logging](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/standard-logging.html). |

That is about **$0.22/month** for the listed usage, before taxes, other account charges, or additional usage. It is not a zero-bill guarantee. See [S3 pricing](https://aws.amazon.com/s3/pricing/) and check actual usage, retention, and shared CloudFront headroom once staging is approved.

## AWS operator rules

1. Use an approved, short-lived AWS CLI v2 profile only. Discovery used `--profile default` explicitly; that result is not authorization to use it for changes. Confirm the intended account and principal with the operator before any change. Do not commit account IDs, ARNs, or secrets.
2. Use `REGION=us-east-1` for every command.
3. Before every command that creates, changes, or deletes anything, run `aws sts get-caller-identity --region "$REGION"` and confirm that `REGION` is `us-east-1`.
4. Get explicit operator approval for each of these steps: creating a change set, executing it, setting the stack policy, enabling termination protection, adding an ACM validation record, transferring a CloudFront alias, and making any DNS change. Alias transfer and WP11 traffic DNS require separate approvals.

Setup. These commands change nothing:

```bash
export AWS_PROFILE="<approved-short-lived-profile>"   # operator chooses
export REGION=us-east-1
export STACK=major-io                                    # fixed production stack name
export PARAMETERS_FILE="$HOME/.config/major-io-aws/parameters.json"   # outside the repository

aws sts get-caller-identity --region "$REGION"   # confirm the expected account and principal
[ "$REGION" = us-east-1 ] || echo "STOP: REGION must be us-east-1" >&2
```

## Read-only discovery (2026-11-28)

These observations are from prior read-only checks, not a new deployment or live test of WP05.

| Check | Observed result |
|---|---|
| AWS identity | The explicitly selected `default` profile returned a valid STS identity. |
| CloudFormation | Stack `major-io` did not exist in `us-east-1`. This discovery run validated the foundation template at `2c5620d71`. See the evidence ledger for the later WP05 validation. |
| IAM OIDC | One existing GitHub OIDC provider, and its client ID list includes `sts.amazonaws.com`. Reuse it by ARN via `ExistingGitHubOidcProviderArn`; do not create a duplicate. |
| CloudFront log delivery | Read-only view of the CloudWatch Logs delivery configuration templates showed S3 delivery support for CloudFront access logs, including suffix path and Hive-compatible path settings and `json` output. No delivery is configured. Actual emitted records are unverified. |
| ACM | One `ISSUED`, in-use certificate for `major.io` only in `us-east-1`. Discovery does not grant reuse; do not reuse it without separate approval. |
| CloudFront | The existing standard distribution `E2CVUP8JO07HJ2` was enabled and `Deployed`. It held `major.io` only and used a legacy S3 website origin. |
| Production DNS and HTTP | GitHub Pages served the live site, not Cloudflare. `www.major.io` was a CNAME to `major.github.io.` and redirected to the apex over HTTPS. |

Recheck before an approved change. The commands below call AWS but change nothing. Record new results with the date and time in America/Chicago, without account IDs, ARNs, or secrets in Git. See the [baseline](aws-hosting-baseline.md) for DNS and HTTP checks.

```bash
# 1. Does the stack exist? "does not exist" means it is absent.
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query 'Stacks[0].[StackStatus,EnableTerminationProtection]' --output text

# 2. Ask CloudFormation to validate the template (inline body, under 51,200 bytes)
aws cloudformation validate-template --region "$REGION" \
  --template-body "file://infrastructure/template.yaml"

# 3. ACM inventory in us-east-1. The CLI default key-type scope is partial (it omits ECDSA and other RSA sizes).
#    For a full inventory, use the ACM console or list every key type explicitly.
aws acm list-certificates --region "$REGION" \
  --includes keyTypes=RSA_1024,RSA_2048,RSA_3072,RSA_4096,EC_prime256v1,EC_secp384r1,EC_secp521r1 \
  --query 'CertificateSummaryList[].[CertificateArn,DomainName,Status]' --output table
aws acm describe-certificate --region "$REGION" --certificate-arn "<matching certificate ARN>" \
  --query 'Certificate.{Status:Status,Domain:DomainName,Names:SubjectAlternativeNames,InUseCount:length(InUseBy)}' \
  --output json

# 4. IAM OIDC providers (IAM is global, so no --region). Used by WP07.
aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "<ARN from step 4>" \
  --query 'ClientIDList' --output text

# 🔍 5. Confirm the old distribution's status, alias, and origin type.
aws cloudfront get-distribution --region "$REGION" --id E2CVUP8JO07HJ2 \
  --query 'Distribution.{Status:Status,Enabled:DistributionConfig.Enabled,Aliases:DistributionConfig.Aliases.Items,Origins:DistributionConfig.Origins.Items[].DomainName}' \
  --output json
```

Warning: `list-certificates` is a starting point, not a full inventory. Listing every key type, as in step 3, widens the search. Other default filters, such as the certificate origin (for example, ACME origins), can still omit certificates, so an empty result does not prove that no matching certificate exists. For a wider read-only inventory, use the ACM console. The template's default `RSA_2048` key is inside the default scope. Reference: https://docs.aws.amazon.com/cli/latest/reference/acm/list-certificates.html

## Proposal: change set only

Creating a change set needs explicit operator approval, even though nothing executes. Do not use `create-stack` or `deploy` without `--no-execute-changeset`. The change set is the only creation path in this runbook.

The integrated WP09 template measured 20,143 bytes, below the 51,200-byte inline `TemplateBody` limit. Before creating a change set, rerun `wc -c < infrastructure/template.yaml` on the exact revision you will submit. If it exceeds that limit, stop and get approval for a separate S3-backed template submission procedure; do not stage a template in S3 without approval.

```bash
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" \
  --template-file infrastructure/template.yaml \
  --parameter-overrides "file://$PARAMETERS_FILE" \
  --capabilities CAPABILITY_IAM \
  --no-execute-changeset --no-fail-on-empty-changeset
```

AWS CLI v2.38.0 `deploy` behavior, from reviewing the CLI source (not live verified):

| Stack state | Result | Meaning |
|---|---|---|
| Absent, or `REVIEW_IN_PROGRESS` | Exit 0, CREATE change set | First creation. Expect `Add` for every resource enabled by the supplied parameters, including `MonthlyCostBudget`. |
| Existing and normal | Exit 0, UPDATE change set | Review every `Modify`, `Remove`, and replacement. |
| No changes | Exit 0, no executable change set ID | Nothing to execute. Stop here. |
| Other change set failure | Nonzero exit | Read the error and stop. |

Capture the change set ID that the command prints:

```bash
CHANGE_SET_ID="<change set ID printed by the deploy command>"
```

If `deploy` prints no new change set ID, stop. Do not list older change sets and pick one. Based on the reviewed AWS CLI v2.38.0 `deploy` source (not live verified), a successful run prints the ARN of the newly created change set. An empty update exits 0 without an ARN.

Inspect the change set. `--stack-name` is required when you pass a name instead of an ARN:

```bash
aws cloudformation describe-change-set --region "$REGION" \
  --stack-name "$STACK" --change-set-name "$CHANGE_SET_ID" \
  --query '{Status:Status,Execution:ExecutionStatus,Reason:StatusReason,Changes:Changes[].ResourceChange.{Action:Action,Id:LogicalResourceId,Type:ResourceType,Replacement:Replacement}}' \
  --output json
```

Review checklist:

- `Status` is `CREATE_COMPLETE` and `ExecutionStatus` is `AVAILABLE`.
- On CREATE, every action is `Add`. Confirm `MonthlyCostBudget` is present as `AWS::Budgets::Budget`. On the first UPDATE introducing WP09 to a stack without it, expect an `Add` for that budget as well.
- On UPDATE, stop for any `Replacement` of `True` or `Conditional`, any `Remove`, any new IAM resource or policy, or any new paid service. Do not go on to execution until the operator reviews it.
- The change set has no policy flag. Set the stack policy in a separate step (see below).
- Cost: the change set does not show cost. Review the [budget proposal and cost model](#wp09-budget-proposal-and-cost-model), including the operator-approved recipient and thresholds. The ACM certificate is free only if it is a public, non-exportable certificate used with ACM-integrated AWS services. Confirm this against current AWS pricing.

IAM capabilities: WP02 to WP06 do not need a capability. WP07 adds a deployment role with no `RoleName`, so the proposal command above passes `--capabilities CAPABILITY_IAM`. Do not add `CAPABILITY_NAMED_IAM` unless a later change gives a role or policy an explicit name. The capability flag does not authorize execution; the execution gate still applies.

## Execution gate

Do not execute a change set unless all of these are true:

- The operator explicitly approves this exact change set ID.
- WP05 through WP09 local scope is complete, and its preflight and review are ready. The first approved execution happens in WP10, before any traffic cutover. This partial template must not execute as it stands.
- You reviewed this change set in the current session. Do not reuse an old review.
- The identity and region checks passed just before execution.
- The operator accepts the manual ACM DNS validation step below.
- For the first CREATE, `AttachSiteAliases` and `IncludeWww` are both `"false"`. An UPDATE that sets `AttachSiteAliases` to `"true"` must follow the approved alias transfer below.
- The parameters are confirmed. Before `IncludeWww` is `"true"`, meet the [WP05 `www` redirect and CAA gates](#wp05-cloudfront-design) and obtain operator authorization.

Execute with the default rollback. Never pass `--disable-rollback`:

```bash
aws cloudformation execute-change-set --region "$REGION" \
  --stack-name "$STACK" --change-set-name "$CHANGE_SET_ID"
```

Enable termination protection as soon as AWS accepts `execute-change-set`, while the stack is still `CREATE_IN_PROGRESS`. This step applies to the approved CREATE only. For later updates, use the checks in "Before any UPDATE":

```bash
aws cloudformation update-termination-protection --region "$REGION" \
  --stack-name "$STACK" --enable-termination-protection

aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query 'Stacks[0].[StackStatus,EnableTerminationProtection]' --output text
```

The second value must be `True`. If it is not, stop and report.

Set the stack policy after CREATE completes and before any UPDATE. Until then, the buckets rely on `Retain` and termination protection. The change set cannot set a policy.

```bash
aws cloudformation set-stack-policy --region "$REGION" --stack-name "$STACK" \
  --stack-policy-body "file://infrastructure/stack-policy.json"

aws cloudformation get-stack-policy --region "$REGION" --stack-name "$STACK" --output json
```

## Before any UPDATE

Read the current state first. Do not change anything in this step without review. Requires `jq`.

```bash
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query 'Stacks[0].[StackStatus,EnableTerminationProtection]' --output text

aws cloudformation get-stack-policy --region "$REGION" --stack-name "$STACK" \
  --query StackPolicyBody --output text | jq -S . | diff - <(jq -S . infrastructure/stack-policy.json)
```

- Termination protection must be `True`.
- The stack policy must match `infrastructure/stack-policy.json`. An empty `diff` means it matches.
- If no policy is set, set it only after approval. If a different policy is set, stop. Do not overwrite it without a review.

## Watch and wait

Read the events. Timestamps are UTC. Convert them to America/Chicago in your notes:

```bash
aws cloudformation describe-stack-events --region "$REGION" --stack-name "$STACK" --max-items 20 \
  --query 'StackEvents[].[Timestamp,LogicalResourceId,ResourceStatus,ResourceStatusReason]' --output table
```

- **Create while ACM is pending:** do not sit in a waiter. Check the events by hand.
- **Create after the certificate is `ISSUED`:**

  ```bash
  aws cloudformation wait stack-create-complete --region "$REGION" --stack-name "$STACK"
  ```

  A nonzero waiter exit can mean a timeout or a terminal failure. Do not assume either. Check the actual stack status and events before you decide anything.
- **Update:** use `aws cloudformation wait stack-update-complete` the same way, and only after any pending ACM validation clears.
- **Empty update:** `deploy` exits 0 and prints no change set ID. Nothing changed. Record it. There is nothing to execute.
- **CREATE failure:** with the default rollback, the stack normally ends in `ROLLBACK_COMPLETE`. The stack record is not deleted. Read the first `FAILED` event, because later events are often follow-on errors. Buckets created before the failure stay because `Retain` keeps them. Any new attempt needs a new reviewed change set and separate approval. Do not delete and recreate the stack blindly.
- **`ROLLBACK_FAILED` or `UPDATE_ROLLBACK_FAILED`:** stop. Diagnose the cause and the resource impact first. Recovery needs its own approved plan.
- **UPDATE failure:** the stack goes through `UPDATE_ROLLBACK_IN_PROGRESS`, then normally `UPDATE_ROLLBACK_COMPLETE`. If it reaches `UPDATE_ROLLBACK_FAILED`, use `aws cloudformation continue-update-rollback` only after cause diagnosis, a resource impact review, and explicit approval. Never use it to skip resources as a shortcut.

## ACM DNS validation (manual)

After the approved execution, the stack pauses in `CREATE_IN_PROGRESS` until its new certificate is `ISSUED`. The outputs are not available yet. The existing apex-only certificate found in discovery is not approved for reuse.

Only add a validation record after the operator approves that exact record. Do not change any other DNS record.

1. Find the pending certificate. The default scope covers the template's default `RSA_2048` key, so this lookup is enough. It is not a full inventory:

   ```bash
   aws acm list-certificates --region "$REGION" --certificate-statuses PENDING_VALIDATION \
     --query 'CertificateSummaryList[].[CertificateArn,DomainName]' --output table
   ```

2. Confirm it belongs to this stack. Check that `DomainName` matches the parameter, the SAN list matches `IncludeWww`, the `Project` tag equals `$STACK`, and `CreatedAt` is close to the execution time:

   ```bash
   CERT_ARN="<certificate ARN from step 1>"

   aws acm describe-certificate --region "$REGION" --certificate-arn "$CERT_ARN" \
     --query 'Certificate.{Domain:DomainName,Names:SubjectAlternativeNames,Status:Status,Created:CreatedAt,Failure:FailureReason,Validation:DomainValidationOptions[].{Name:DomainName,Record:ResourceRecord}}' \
     --output json

   aws acm list-tags-for-certificate --region "$REGION" --certificate-arn "$CERT_ARN" --output table
   ```

3. Read `ResourceRecord` for each name. It has a `Name`, a `Type` (`CNAME`), and a `Value`. With `IncludeWww` set to `"true"`, there is one record for each name.

4. After approval, add the CNAME at Porkbun. Enter the Host as the record name with the zone suffix removed once. The names below are examples, not real values:

   | ACM `Name` | Porkbun Host | Porkbun Type | Porkbun Value |
   |---|---|---|---|
   | `_a1b2c3.major.io.` | `_a1b2c3` | CNAME | ACM `Value`, unchanged |
   | `_d4e5f6.www.major.io.` | `_d4e5f6.www` | CNAME | ACM `Value`, unchanged |

   Check the saved record against ACM. The control panel may display the trailing dot differently.

5. Verify public DNS. Expect the ACM value:

   ```bash
   dig +noall +answer CNAME _a1b2c3.major.io
   dig @curitiba.ns.porkbun.com +norecurse +noall +answer CNAME _a1b2c3.major.io
   ```

6. Wait for `ISSUED`. Check by hand at intervals. Do not loop tightly. Do not start a second stack or cancel the stack to get around a pending certificate.

   ```bash
   aws acm describe-certificate --region "$REGION" --certificate-arn "$CERT_ARN" \
     --query 'Certificate.Status' --output text
   ```

7. Keep the validation CNAME after `ISSUED`. ACM uses it to renew the certificate. Do not delete it.

Diagnostics:

- The stack events for `SiteCertificate` show the failure reason.
- `FailureReason` `CAA_ERROR` (a confirmed ACM API value) means CAA blocked issuance. See the CAA section. Do not add a DNS workaround.
- A missing or wrong validation record: compare the Porkbun record with ACM and the `dig` output. Fix only the validation record, and only after approval.
- ACM stops waiting after its validation time limit, and the request then fails. Check the current limit in the ACM documentation. Recovery is a new certificate request that follows this same approved procedure.

Future certificate replacements follow the same procedure. A SAN change on UPDATE, such as setting `IncludeWww` to `"true"`, replaces the certificate and may pause the stack for this manual DNS step. Wait until `ResourceRecord` is populated in `describe-certificate`. After approval, re-check the actual record for each hostname. The apex and `www` names each need their own record.

## CAA check before any `www` name

The apex and `www` answers differ. `www.major.io` is a CNAME to `major.github.io.`, so the CAA answer comes from the GitHub target.

| Name | Baseline observed 2026-11-28 | Effect on an ACM request |
|---|---|---|
| `major.io` (apex) | No CAA at the apex. No CAA at `.io`. | Not blocked by the observed CAA |
| `www.major.io` | Through the CNAME: `issue` and `issuewild` for `digicert.com`, `letsencrypt.org`, and `sectigo.com`. No Amazon CA. | An ACM request with `www` fails CAA |

Check the current answers, including `io`, which is part of the lookup for `major.io`. If they differ from this table, stop and update the baseline before you go on:

```bash
dig +noall +comments +answer CAA io
dig +noall +comments +answer CAA major.io
dig +noall +comments +answer CAA www.major.io
```

Read the status line first. `NOERROR` with no CAA answer means there is no CAA data. `NXDOMAIN`, `SERVFAIL`, or a timeout is a DNS problem, not "no CAA". Stop and investigate those.

Rules:

- Preflight before `IncludeWww` is `"true"`: the effective CAA for `www.major.io` must permit an Amazon CA. This template always requests a public ACM certificate for the SAN list, so a separate approved certificate plan alone does not permit `"true"`. Approval alone does not fix CAA. If CAA still blocks issuance, keep `IncludeWww` at `"false"`. Any approved alternate certificate arrangement for `www` needs separate reviewed implementation.
- Do not change the live `www` CNAME or any traffic DNS to solve certificate issuance.
- One blocked name blocks the whole certificate request.
- Adding a SAN later replaces the certificate resource. Expect a new ARN and a new DNS validation.
- References: [AWS CAA troubleshooting in the ACM User Guide](https://docs.aws.amazon.com/acm/latest/userguide/troubleshooting-caa.html) and [RFC 8659, section 3](https://www.rfc-editor.org/rfc/rfc8659#section-3).

## CloudFront staging and apex alias transfer

This is a future procedure, not evidence of a deployment or transfer. Keep the old distribution `E2CVUP8JO07HJ2` intact. Do not delete it or remove its alias to free the name.

1. Only after the later execution gate and separate approvals, create the target distribution with `AttachSiteAliases="false"` and `IncludeWww="false"`. Wait for `Deployed` and verify that it has no site aliases. Leave public traffic DNS unchanged.
2. Once test content is available, test the generated CloudFront hostname from `DistributionDomainName` first. Check HTTPS, `GET` and `HEAD`, a known page and asset, slash redirects for extensionless and dotted slugs, `/feed/`, and a missing path that must return the Hugo `404`. Check compression on an eligible asset and confirm that anonymous direct S3 access is denied. Stop if the checks fail.
3. Before requesting transfer approval, recheck that both distributions are standard and in the same account, the old one still holds `major.io`, and the target is deployed with an attached certificate that covers `major.io`. Use the new stack certificate, not the old one. Follow [AWS CloudFront alternate domain name move options](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/alternate-domain-names-move-options.html). This same-account transfer does not require moving public traffic DNS first.
4. With separate approval for the exact apex transfer, verify the AWS identity and region again, then use AWS CLI v2 `update-domain-association` with the **target** distribution ID and a fresh ETag from that target. If the ETag lookup fails or a transfer precondition fails, stop and recheck instead of retrying blindly.

   ```bash
   TARGET_DISTRIBUTION_ID="<DistributionId output from the completed stack>"
   TARGET_ETAG="$(aws cloudfront get-distribution --region "$REGION" \
     --id "$TARGET_DISTRIBUTION_ID" --query 'ETag' --output text)"
   # 🛑 Verify the target and its ETag before running the separately approved transfer.
   aws cloudfront update-domain-association --region "$REGION" --domain major.io \
     --target-resource "DistributionId=$TARGET_DISTRIBUTION_ID" --if-match "$TARGET_ETAG"
   ```

5. Wait for CloudFront to deploy the change and verify `major.io` is on the target and no longer on the old distribution. Reconcile CloudFormation with `AttachSiteAliases="true"` and `IncludeWww="false"` through a reviewed change set. Creating and executing that change set each need approval. Review it as an in-place update to the existing target, not a replacement. After the update, check drift and read both distributions' alias lists again. The target must hold only `major.io`; the old distribution must still exist and must not hold it.

## Traffic and cutover (deferred to WP11)

- Neither WP05 nor the alias transfer authorizes a traffic DNS change. Keep the GitHub Pages `A`, `AAAA`, and `www` CNAME records as they are until the separate WP11 approval.
- For the approved WP11 apex change, use an apex ALIAS with a blank Host and the verified target CloudFront hostname. Leave `www` unchanged unless its certificate, alias, and traffic DNS changes are separately approved and the [WP05 `www` redirect and CAA gates](#wp05-cloudfront-design) are met.
- Before any routing change, export the full Porkbun zone and confirm the TTLs. Use the rollback values in the baseline.

## Logs and retention

- Standard logging v2 and its field selection are specified in [WP06](#wp06-standard-logging-v2). Delivery and log objects do not exist yet.
- Do not paste raw logs, object keys, or sample lines into Git, tickets, or chat. Logs contain IP addresses, referrers that can include query strings, and user agents.
- The log bucket is private, requires TLS, uses SSE-S3, and has no versioning.
- Read logs only with a separate read-only identity. The deployment role has no log access.
- Default retention: 7 days for noncurrent content versions and 365 days for logs. Changing either value needs operator approval.

## Rollback and cleanup

- **Current host:** nothing to roll back from discovery. GitHub Pages is unchanged.
- **If traffic DNS changed:** restore the GitHub Pages DNS records from the saved Porkbun zone and baseline using the approved rollback procedure. Verify public DNS and HTTP.
- **If the apex alias must move back:** get separate approval and explicitly transfer `major.io` back to the old distribution using its ID as the target and a fresh ETag for it. Verify that the old distribution still has a certificate that covers the apex. Verify both alias lists after the move and reconcile CloudFormation to the resulting state through a reviewed change set. Do not assume a CloudFormation rollback restores an alias moved outside the stack.
- **Retained buckets:** `Retain` keeps the buckets after a failed CREATE or a stack delete. They stay outside the stack's tracking, and they still cost money.
- **Bucket policies:** the bucket policies do not have `Retain`. After a stack delete, a retained bucket may exist without its deny-cleartext policy. Check it after any delete:

  ```bash
  aws s3api get-bucket-policy --bucket "<bucket name>"
  ```

- **Adoption:** a new stack does not adopt retained buckets. Adoption needs a separate import plan.
- **Cleanup:** emptying or deleting a retained bucket needs separate approval. Review it with metadata only. Do not copy log content.
- **Stack deletion:** termination protection blocks `delete-stack`. Turning it off needs separate approval.

## Drift

Drift detection is read-only, but it starts a detection run:

```bash
aws cloudformation detect-stack-drift --region "$REGION" --stack-name "$STACK"

aws cloudformation describe-stack-drift-detection-status --region "$REGION" \
  --stack-drift-detection-id "<ID from the previous command>"

aws cloudformation describe-stack-resource-drifts --region "$REGION" --stack-name "$STACK" \
  --query 'StackResourceDrifts[].[LogicalResourceId,StackResourceDriftStatus]' --output table
```

Limits: drift detection covers only the resource types and properties that CloudFormation supports. `NOT_CHECKED` means the resource was not checked. A clean result does not prove that the stack matches the template.

## Evidence ledger (historical snapshot as of 2026-11-29)

| Area | Status | Evidence |
|---|---|---|
| WP01 external baseline | Observed | [aws-hosting-baseline.md](aws-hosting-baseline.md): GitHub Pages is live, DNS and HTTP checks, build recipe reran end to end |
| WP02 to WP04 local foundation | Local validation only | `cfn-lint` exit 0. Six unittest tests passed. The parameters example has no automated test. |
| WP05-02 guide update | Docs only | `git diff --check`. No new AWS or DNS calls. |
| AWS and production discovery | Observed, read-only | Explicit `default` profile, absent stack, foundation template validation, ACM, IAM OIDC, legacy CloudFront alias holder, and GitHub Pages DNS and HTTP. See discovery above. |
| WP05 CloudFront | Implemented in the template, not deployed or tested live | At `4618e5b3e`, all 13 tests, pinned `cfn-lint`, and AWS CloudFormation `validate-template` in `us-east-1` passed. These checks did not create a stack or test the distribution, routing, or redirects live. |
| WP06/WP07 guide update | Docs only | `git diff --check`; `bash -n` on the retrieval snippets; Polars run on synthetic gzip JSONL with asserted counts. No AWS calls, no log data, and no GitHub changes. The template changes for WP06/WP07 are not in this worktree; verify the parameter, resources, and `DeployRoleArn` against this guide when they land. |
| Change set, execution, stack policy, termination protection, alias transfer and reconciliation | Not run. Needs approval. | Steps listed above |
| ACM DNS validation | Not run. Needs approval. | Steps listed above |
| Log delivery, retrieval, and live schema | Not run. Needs approval and traffic. | Design above. No log objects exist. |
| WP08 uploader and workflow | Local implementation and tests only | See WP08 local evidence. No CI workflow run, live AWS upload, real CloudFront invalidation, or OIDC assume test. |
| OIDC deployment role and trust policy | Specified, not applied | Design above. Live assume and negative tests remain before the first live WP08 deployment. |
| Traffic DNS and GitHub variables | Deferred beyond WP07 | No GitHub variables set and no traffic DNS change. |
| Budgets and PR CI | Deferred | No changes made |

The ledger preserves what was recorded at the time, including deferrals that WP09 now addresses. Existing AWS resources in discovery are not migration resources. See the status above for current scope. This guide does not claim WP09 CI results or live deployment evidence.

## Open items

- Confirm the account and approve a short-lived profile for changes. The `default` profile was verified for read-only discovery only.
- Confirm the delivered key layout, JSON schema, and compression from the first approved delivery before relying on the local commands.
- Reconcile any service-added log delivery bucket policy statement through a reviewed change set.
- Run the OIDC negative trust and policy tests before the first live WP08 deployment.
- Approve the WP08 repository variables and a CI preview. Keep the workflow fixed to preview until separate review.
- Verify the deployment role's temporary `PreviewOnlyDeny` blocks mutations even without `-try`. Before approving live, remove the deny through a separately approved CloudFormation change set. Do not bypass it.
- Confirm the Porkbun TTLs and export the full zone, including MX and TXT records, before WP11.
- Resolve the [WP05 `www` redirect and CAA gates](#wp05-cloudfront-design) before enabling `www`.
- Confirm the budget account, email, and thresholds, obtain approval before any live configuration, and verify the resulting scope and settings after execution.
- Decide on an ignore rule for real parameter files if one is ever kept in the repository. `.gitignore` does not change in WP05.
- Confirm the GitHub Pages scheduled run time in the Actions history (see the baseline).
