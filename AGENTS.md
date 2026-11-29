# AGENTS.md

## Project shape
- This repo is a Hugo static site for `https://major.io/`; `hugo.yaml` is the source of truth.
- Hugo 0.170.0 and later have one edition. Earlier versions had a separate Extended edition. `.hugo-version` pins the deploy version, while `hugo.yaml` declares the minimum supported version. `hugoVersion.extended` in `hugo.yaml` is deprecated and has no effect.
- The PaperMod theme is a Hugo module in `go.mod`; the Go module exists for theme/module management, not application code.
- Posts live under `content/posts/` as page bundles like `content/posts/2026/example-slug/index.md`; keep post assets beside `index.md` and use front matter `cover.image` with `cover.relative: true` for bundled images.

## Commands
- Production build command, also used by PR CI (the Hugo versions differ; see the Hugo bullets above): `HUGO_ENVIRONMENT=production HUGO_ENV=production hugo --gc --minify`.
- If only the downloaded CI binary is available, CI runs `./hugo --gc --minify` after fetching the `hugo_extended_*` archive. For Hugo 0.170.0 and later, that name is a legacy alias for the single edition.
- Cloudflare Pages uses `sh scripts/build-cloudflare.sh`; it downloads the `hugo_extended_*` archive for the version in `.hugo-version`, uses `CF_PAGES_URL` as `--baseURL` when present, and writes `public/`.
- There is no site test, lint, pre-commit, Makefile, justfile, or Taskfile suite. Verify content and theme changes with a Hugo build. The `infrastructure/` checks are listed under AWS migration below.

## Build and deploy gotchas
- GitHub Pages deploys daily at 6:17 AM Eastern using `timezone: America/New_York` in `.github/workflows/github_pages.yml`; GitHub can delay scheduled runs.
- GitHub Pages deploy builds with `--baseURL` from Pages, then copies `public/index.xml` to `public/feed/index.xml`; keep that RSS compatibility behavior if editing deploy flow.
- `static/_redirects` maps `/feed`, `/feed/rss`, and `/feed/atom` variants to `/index.xml` for hosts that honor Netlify-style redirects.
- `wrangler.jsonc` and the BusyBox `Dockerfile` both expect a prebuilt `public/` directory.
- Generated or local-only paths are ignored: `public/`, `resources/_gen/`, `.hugo_build.lock`, `.wrangler`, `.dev.vars*`, and `.env*`.

## Custom theme surface
- `layouts/_default/rss.xml` overrides PaperMod RSS and emits full post content in `<description>`.
- `layouts/partials/extend_head.html` preloads local fonts from `static/fonts/`.
- PaperMod CSS overrides belong in `assets/css/extended/`; current overrides define local fonts, show cover images on tag pages, and widen `--main-width` to `840px`.

## AWS migration (`infrastructure/`)
- Partial and not applied. Do not apply the partial template. Read-only discovery on 2026-11-28 found no `major-io` stack and confirmed that GitHub Pages, not Cloudflare, serves production. The old CloudFront distribution holds `major.io` but does not serve production traffic. First approved staging execution is WP10; traffic DNS stays behind WP11.
- Region: `us-east-1` only. Guide: `docs/aws-hosting.md`. Baseline: `docs/aws-hosting-baseline.md`.
- WP05 plans CloudFront with a private regional S3 REST origin and OAC. Stage with `AttachSiteAliases=false` and `IncludeWww=false` only after approval. Test the generated hostname first. Do not delete the old distribution. The same-account apex alias transfer needs its own approval, followed by a reviewed CloudFormation change set to declare the alias. Traffic DNS stays behind the separate WP11 gate.
- WP06 adds CloudFront standard logging v2 to the private log bucket: JSON, S3 delivery, explicit `cloudfront/` prefix with Hive date partitions, no legacy logging, and no CloudWatch log group. No delivery exists yet. Never commit raw logs; they contain IP addresses and referrers that can include query strings. Read the log bucket only with a separate read-only identity.
- WP07 adds a GitHub OIDC deployment role. Pass the existing provider ARN as `ExistingGitHubOidcProviderArn`; do not create a duplicate. Trust is `repo:major/major.io:ref:refs/heads/main` with audience `sts.amazonaws.com`, and there is no GitHub environment by default. The role has no `RoleName`, so use `CAPABILITY_IAM`, not `CAPABILITY_NAMED_IAM`. It has no log, IAM, CloudFormation, versioning, or content-read access. The draft template proposes removing only `PreviewOnlyDeny`; it does not change the deployed role. Where deployed, the deny blocks writes, deletes, ACL changes, and new invalidations even if `-try` is omitted. Do not bypass it. Removal requires a separately approved CloudFormation change set and separate approval to execute it.
- Keep CloudFormation operator, deployment, and log-reading identities separate. Before running the live workflow, confirm the approved change set was executed and verify the results of the pending WP07 negative trust and role policy diagnostics.
- `verify-aws-trust.yml` checks STS denial using `AWS_DEPLOY_ROLE_ARN`: push to `aws/verify-oidc-denials` for the branch subject, a PR changing the diagnostic workflow for the PR subject, and manual dispatch on `main` for the wrong audience. This does not establish fork or cross-repository coverage or test the deployment role's permissions.
- WP08 adds `.s3deploy.aws.yml`, `scripts/deploy-aws.sh`, and a main-only AWS workflow. Pushes to `main` and the daily GitHub Pages schedule select `live`. Manual runs default to `preview` and require an explicit `live` choice to publish. Unknown events and invalid or missing manual modes fail before credentials are configured. Only the deploy job gets AWS credentials, and the preview session policy limits them to locating and listing the content bucket in preview mode. Every live run checks that its SHA still matches remote `main` immediately before calling the helper.
- The AWS workflow pins s3deploy v2.16.0 by checksum and actions by SHA. An unprivileged Hugo job builds fresh with `.hugo-version`, copies `public/index.xml` to `public/feed/index.xml`, and runs `--mode validate` before packaging. The deploy helper checks the downloaded tree again. Hidden paths, including WebFinger, are omitted; at least 1,000 visible regular files are required. Live preflight stops before writes above 256 deletes. Postflight verifies content and key convergence, not metadata, before invalidation. Never overlap or cancel releases. To revert through this workflow, the revert must be on current `main`; only a separately reviewed one-off helper change may add `-force` to the mutating call without changing the guards. The initial live release and staging artifact byte verification succeeded. Recurring live publication is not yet verified.
- Do not reuse the existing apex-only ACM certificate without separate approval.
- WP09 uses the existing `Monthly Budget` outside the stack. Read-only discovery verified an unfiltered $10 USD monthly cost budget with one email subscriber for an alert when actual spend exceeds 80% ($8). No AWS changes or extra alerts are proposed, and delivery was not tested. Confirm member versus consolidated payer billing scope before relying on it. Other charges in that billing view count; delayed alerts do not cap spending.
- WP09 PR checks use pinned CloudFormation lint, offline infrastructure tests, actionlint, and a Hugo build. They use no AWS credentials or OIDC and never create or execute change sets. Review release notes and update affected tool pins, checksums, and action SHAs together; rerun the relevant checks. Check the exact integrated template against the 51,200-byte inline limit before proposing a change set.
- Local checks (no AWS calls; run from the repo root):
  - `uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt cfn-lint -r us-east-1 -t infrastructure/template.yaml`
  - `PYTHONDONTWRITEBYTECODE=1 uv run --no-project --python 3.13 --with-requirements infrastructure/requirements-dev.txt python -m unittest discover -s infrastructure/tests -v`
- Operator approval: use only an approved, short-lived AWS CLI v2 profile. Discovery verified the explicit `default` profile but did not approve it for changes. Verify the STS identity and region before every mutation. Get explicit operator approval for each change set, execution, stack policy, termination protection, ACM validation record, alias transfer, and DNS change.
- Keep AWS account IDs, ARNs, secrets, and sensitive parameter overrides out of Git.

## Maintenance rules
- Update this `AGENTS.md` in the same change whenever substantial site architecture, build, deploy, theme override, content layout, or workflow behavior changes.
- Treat `scripts/make-bundles.py`, `scripts/migrate-slugs.py`, `scripts/move-images.py`, and `scripts/remove-disqus-id.py` as one-off migration utilities. Read them before running because they rename or rewrite content in place.
