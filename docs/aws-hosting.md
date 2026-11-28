# AWS hosting operator guide

> **Status: partial and not applied.** WP02 to WP04 built the local foundation. WP05 adds the CloudFront configuration to the template. This guide records read-only discovery and describes the design and future staging procedure. No new stack or distribution has been deployed or tested live. Do not apply the partial template. GitHub Pages, not Cloudflare, serves the live site.

| Item | Value |
|---|---|
| Status | Local foundation and WP05 template implementation, plus read-only discovery. No migration resources applied. |
| Production ready | No |
| Region | `us-east-1` only |
| Live site | GitHub Pages, unchanged. An existing CloudFront distribution holds the apex alias but does not serve production traffic. |
| Baseline | [aws-hosting-baseline.md](aws-hosting-baseline.md) |
| Deferred beyond WP05 | Traffic DNS (WP11), log delivery and `LogPrefix`, OIDC and uploader IAM parameters, cost budgeting, PR CI |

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

The parameters file is a native CloudFormation list of `ParameterKey` and `ParameterValue` objects. See `infrastructure/parameters.example.json`. AWS CLI v2 accepts it with `file://`.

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

## Local checks (no AWS calls)

Run these from the repository root:

```bash
# 🔍 Lint the template with the pinned cfn-lint
uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt cfn-lint -r us-east-1 -t infrastructure/template.yaml

# 🧪 Run the infrastructure tests
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt python -m unittest discover -s infrastructure/tests -v
```

Foundation run on 2026-11-28, about 3:27 PM America/Chicago: `cfn-lint` exited 0 and all six tests passed. These results do not cover WP05.

WP05 verification at `4618e5b3e`: pinned `cfn-lint` passed and all 13 tests passed. See the evidence ledger for the separate AWS template validation result.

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
| IAM OIDC | One existing GitHub OIDC provider. Reuse it in the later OIDC work rather than creating a duplicate. |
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

# 4. IAM OIDC providers (IAM is global, so no --region). Used by later work packages.
aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "<ARN from step 4>" \
  --query 'Url' --output text

# 🔍 5. Confirm the old distribution's status, alias, and origin type.
aws cloudfront get-distribution --region "$REGION" --id E2CVUP8JO07HJ2 \
  --query 'Distribution.{Status:Status,Enabled:DistributionConfig.Enabled,Aliases:DistributionConfig.Aliases.Items,Origins:DistributionConfig.Origins.Items[].DomainName}' \
  --output json
```

Warning: `list-certificates` is a starting point, not a full inventory. Listing every key type, as in step 3, widens the search. Other default filters, such as the certificate origin (for example, ACME origins), can still omit certificates, so an empty result does not prove that no matching certificate exists. For a wider read-only inventory, use the ACM console. The template's default `RSA_2048` key is inside the default scope. Reference: https://docs.aws.amazon.com/cli/latest/reference/acm/list-certificates.html

## Proposal: change set only

Creating a change set needs explicit operator approval, even though nothing executes. Do not use `create-stack` or `deploy` without `--no-execute-changeset`. The change set is the only creation path in this runbook.

```bash
aws cloudformation deploy --region "$REGION" --stack-name "$STACK" \
  --template-file infrastructure/template.yaml \
  --parameter-overrides "file://$PARAMETERS_FILE" \
  --no-execute-changeset --no-fail-on-empty-changeset
```

AWS CLI v2.38.0 `deploy` behavior, from reviewing the CLI source (not live verified):

| Stack state | Result | Meaning |
|---|---|---|
| Absent, or `REVIEW_IN_PROGRESS` | Exit 0, CREATE change set | First creation. Expect `Add` for every resource. |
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
- On CREATE, every action is `Add`.
- On UPDATE, stop for any `Replacement` of `True` or `Conditional`, any `Remove`, any new IAM resource or policy, or any new paid service. Do not go on to execution until the operator reviews it.
- The change set has no policy flag. Set the stack policy in a separate step (see below).
- Cost: the change set does not show cost. Review both S3 buckets (storage and requests) and the WP05 CloudFront usage. The ACM certificate is free only if it is a public, non-exportable certificate used with ACM-integrated AWS services. Confirm this against current AWS pricing. Cost budgeting is deferred.

IAM capabilities: the foundation and WP05 do not require `--capabilities`. A later work package that adds IAM roles must add `CAPABILITY_IAM`. Add `CAPABILITY_NAMED_IAM` only if a role or policy gets an explicit name.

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

- Do not paste raw logs or sample log lines into Git, tickets, or chat.
- The log bucket is private, requires TLS, and uses SSE-S3.
- Log delivery and `LogPrefix` are deferred to a later work package.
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

## Evidence ledger (as of 2026-11-28)

| Area | Status | Evidence |
|---|---|---|
| WP01 external baseline | Observed | [aws-hosting-baseline.md](aws-hosting-baseline.md): GitHub Pages is live, DNS and HTTP checks, build recipe reran end to end |
| WP02 to WP04 local foundation | Local validation only | `cfn-lint` exit 0. Six unittest tests passed. The parameters example has no automated test. |
| WP05-02 guide update | Docs only | `git diff --check`. No new AWS or DNS calls. |
| AWS and production discovery | Observed, read-only | Explicit `default` profile, absent stack, foundation template validation, ACM, IAM OIDC, legacy CloudFront alias holder, and GitHub Pages DNS and HTTP. See discovery above. |
| WP05 CloudFront | Implemented in the template, not deployed or tested live | At `4618e5b3e`, all 13 tests, pinned `cfn-lint`, and AWS CloudFormation `validate-template` in `us-east-1` passed. These checks did not create a stack or test the distribution, routing, or redirects live. |
| Change set, execution, stack policy, termination protection, alias transfer and reconciliation | Not run. Needs approval. | Steps listed above |
| ACM DNS validation | Not run. Needs approval. | Steps listed above |
| Traffic DNS, log delivery, OIDC and uploader IAM, budgets, PR CI | Deferred beyond WP05 | No changes made |

The existing AWS resources in discovery are not migration resources. None of the new controls have been deployed by this work. This guide does not claim that WP09 or any later work package is complete.

## Open items

- Confirm the account and approve a short-lived profile for changes. The `default` profile was verified for read-only discovery only.
- Confirm the Porkbun TTLs and export the full zone, including MX and TXT records, before WP11.
- Resolve the [WP05 `www` redirect and CAA gates](#wp05-cloudfront-design) before enabling `www`.
- Define a cost budget. Cost budgeting is deferred.
- Decide on an ignore rule for real parameter files if one is ever kept in the repository. `.gitignore` does not change in WP05.
- Confirm the GitHub Pages scheduled run time in the Actions history (see the baseline).
