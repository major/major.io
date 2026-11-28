# AWS hosting baseline (WP01)

| Item | Value |
|---|---|
| Captured | 2026-11-28, starting about 15:13 America/Chicago (CST) |
| Repo state | Branch `migration/aws-foundation` at `4da7c214c` |
| Scope | Read-only baseline. No AWS, GitHub, DNS, or hosting changes were made. |
| Method | Repo files, a clean `git archive` build in a scratch directory, anonymous HTTP GET checks, public DNS queries, and the sources listed below |

Re-check any value marked "observed" before a cut-over. The live site and DNS can change.

## Summary

- The live site is served by GitHub Pages. The apex `major.io` has four IPv4 and four IPv6 addresses for GitHub Pages. `www.major.io` is a CNAME to `major.github.io.`.
- The GitHub Pages deploy workflow runs on push to `main`, on manual run, and on a daily schedule. The file declares 6:17 AM Eastern, which is 5:17 AM America/Chicago.
- The deploy Hugo version is `0.170.1` (`.hugo-version`). The PR build still pins `0.160.1`.
- The theme is `panr/hugo-theme-terminal/v4` v4.2.6. `AGENTS.md` still names PaperMod in several places. That text is stale.
- A clean build makes 2,850 files (98,299,254 bytes). `feed/index.xml` exists only after the deploy copy step.
- The Bunny CDN workflow is manual only and dry-runs by default. Nothing in this baseline shows it as live.
- `major.io` is an unsigned delegation. The `.io` parent has no DS record for it, and Porkbun publishes no DNSKEY for it.

## Sources

| ID | Source | Used for |
|---|---|---|
| S1 | Porkbun KB, "How to Add DNS Records on Porkbun": https://kb.porkbun.com/article/231-how-to-add-dns-records-on-porkbun (page says last updated April 15, 2026) | ALIAS behavior: passes only A and AAAA for web hosting, allowed on the root domain |
| S2 | AWS CloudFront FAQ: https://aws.amazon.com/cloudfront/faqs/ | Monthly free allowance of 1 TB transfer and 10 million requests across the account, then pay-as-you-go |
| S3 | Hugo v0.170.0 release notes: https://github.com/gohugoio/hugo/releases/tag/v0.170.0 | Extended edition removed, `hugo_extended_*` aliases, Dart Sass only, `hugoVersion.extended` deprecated |
| S4 | Hugo v0.170.1 release checksums (`hugo_0.170.1_checksums.txt`) from the release assets | SHA-256 of the extended and standard Linux x64 archives |
| S5 | Repo files at `4da7c214c` (paths and lines below) | Pins, workflows, redirects, container and Wrangler config |
| S6 | Live HTTP and DNS queries, dated 2026-11-28 | Observed behavior, listed in the tables below |

## Pins and tooling

| Item | Value | Source |
|---|---|---|
| Deploy Hugo | `0.170.1` | `.hugo-version`; read by `github_pages.yml` and `scripts/build-cloudflare.sh` (S5) |
| PR build Hugo | `0.160.1` (hardcoded `HUGO_VERSION`) | `.github/workflows/pr_build.yml:16` (S5) |
| Hugo module minimum | `min: 0.146.0`, `extended: true` | `hugo.yaml:55-57` (S5) |
| Theme | `github.com/panr/hugo-theme-terminal/v4` v4.2.6 | `go.mod:5`, `hugo.yaml:59` (S5) |
| Site base URL | `https://major.io/` | `hugo.yaml:1` (S5) |
| s3deploy (Bunny only) | `2.16.0` | `.github/workflows/bunnycdn.yml:24` (S5) |
| BusyBox image (Docker only) | `busybox:1.38.0` pinned by digest | `Dockerfile:1` (S5) |

Hugo 0.170.0 removed the extended edition (S3). The `hugo_extended_*` archive names remain as aliases "to avoid breaking existing CI setups." Checked against S4: `hugo_extended_0.170.1_linux-amd64.tar.gz` and `hugo_0.170.1_linux-amd64.tar.gz` both have SHA-256 `841a5462853aefc9942e4de1e8a5d75584b6a5181941e6ad3f1d745190e03cd8`.

Risks for later work (not changed here):

- `hugo.yaml` still sets `hugoVersion.extended: true`. S3 says this setting is deprecated and has no effect.
- At baseline commit `4da7c214c`, `AGENTS.md` said Hugo "must be Extended." That was stale for 0.170. This branch corrects that text.
- Every workflow downloads `hugo_extended_*`. S3 says those aliases exist to avoid breaking CI, so later Hugo releases may drop them. Move to the standard archive in a later work package.
- The PR build (0.160.1) and deploy build (0.170.1) use different Hugo versions.
- S3 says Dart Sass is now the only transpiler. The site repo has no Sass sources (`assets/**/*.scss` and `*.sass` count 0). The theme module was not checked.

## Deploy paths

Only the GitHub Pages path is confirmed live (S6). The other rows are inventory from S5.

| Path | Trigger | State | Notes |
|---|---|---|---|
| GitHub Pages (`github_pages.yml`) | Push to `main`, manual, cron `17 6 * * *` with `timezone: America/New_York` | Live (observed) | Builds with the Pages `--baseURL`, then copies `public/index.xml` to `public/feed/index.xml` (`github_pages.yml:65-68`). |
| Bunny CDN (`bunnycdn.yml`) | Manual only. `dry_run` defaults to `true`. | Not confirmed live | s3deploy 2.16.0 to `https://de-s3.storage.bunnycdn.com`, region `de`. `.s3deploy.yml` turns off gzip. AGENTS.md says stock s3deploy sends a default ACL header that Bunny documents as unsupported, so a dry run does not prove uploads work. |
| Cloudflare Pages | `sh scripts/build-cloudflare.sh`, output `public` | Not confirmed live | Reads `.hugo-version`. Uses `CF_PAGES_URL` as `--baseURL` when set. |
| Cloudflare Workers (`wrangler.jsonc`) | Serves the `public` assets directory | Not confirmed live | Expects a prebuilt `public/`. |
| Docker (`Dockerfile`) | Copies `public/` to `/home/static`, runs `busybox httpd` on port 3000 | Not confirmed live | Expects a prebuilt `public/`. |
| `static/_redirects` | Netlify-style redirect file | Not live on GitHub Pages | Maps `/feed`, `/feed/rss`, `/feed/atom` variants to `/index.xml`. Live `/feed/rss` and `/feed/atom` return 404 (see the HTTP table). |

Schedule time: `cron: '17 6 * * *'` with `timezone: America/New_York` is 5:17 AM America/Chicago, both before and after DST changes. Whether GitHub applies the `timezone` key as written is not verified here. Confirm the scheduled run time in the Actions run history before WP11.

## Build baseline

Source: a clean `git archive 4da7c214c` copy, built into a fresh output directory. The worktree was not used because Hugo writes `resources/_gen/` there.

| Metric | Value |
|---|---|
| Files in `public/` | 2,850 |
| Total bytes | 98,299,254 (about 93.7 MiB, about 98 MB) |
| Hugo pages | 1,409 |
| Paginator pages | 262 |
| Non-page files | 77 |
| Static files | 162 |
| Aliases (legacy redirect pages) | 938 |
| `sitemap.xml` URLs | 1,016 |
| `404.html` title | `404 Page not found :: Major Hayden` |
| `feed/index.xml` in plain build | Absent (added by the GitHub Pages copy step) |
| `.well-known/webfinger` in build | Present (566 bytes, from `static/.well-known/webfinger`) |
| `CNAME` and `_redirects` in build | Present (copied from `static/`) |

The build warns that Git history is unavailable (`enableGitInfo: true`). Use a clone instead of `git archive` if Git-based dates matter.

### Build recipe

This recipe creates a fresh scratch directory each run, checks the archive by its exact filename before extracting, fails on HTTP errors, and checks the outputs. Run it from any directory. Set `REPO` to the worktree path.

```bash
#!/usr/bin/env bash
set -euo pipefail

REPO="${REPO:-$HOME/git/major/major.io/.worktrees/aws-foundation}"
COMMIT=4da7c214c
HUGO_VERSION=0.170.1
ARCHIVE="hugo_extended_${HUGO_VERSION}_linux-amd64.tar.gz"
BASE=~/.cache/opencode-tmp/major-io-aws-wave1
mkdir -p "$BASE"
W=$(mktemp -d "$BASE/build.XXXXXX")   # fresh directory every run

cd "$W"
curl --fail --silent --show-error --location -o "$ARCHIVE" \
  "https://github.com/gohugoio/hugo/releases/download/v${HUGO_VERSION}/${ARCHIVE}"
curl --fail --silent --show-error --location -o checksums.txt \
  "https://github.com/gohugoio/hugo/releases/download/v${HUGO_VERSION}/hugo_${HUGO_VERSION}_checksums.txt"

# Check the exact archive name before extracting.
grep -F "  ${ARCHIVE}" checksums.txt > expected.sha256
sha256sum -c expected.sha256

mkdir src
tar xzf "$ARCHIVE" -C . hugo
git -C "$REPO" archive "$COMMIT" | tar -x -C src

cd src
HUGO_ENVIRONMENT=production HUGO_ENV=production "$W/hugo" --gc --minify --destination "$W/out/public"

OUT="$W/out/public"
test -s "$OUT/index.html"
test -s "$OUT/index.xml"
test -s "$OUT/sitemap.xml"
test -s "$OUT/404.html"
grep -q '<title>404 Page not found :: Major Hayden</title>' "$OUT/404.html"
test ! -e "$OUT/feed/index.xml"   # added only by the GitHub Pages deploy step

echo "files=$(find "$OUT" -type f | wc -l)"
echo "bytes=$(find "$OUT" -type f -printf '%s\n' | awk '{s+=$1} END {print s}')"
echo "sitemap_urls=$(grep -o '<loc>' "$OUT/sitemap.xml" | wc -l)"
echo "scratch=$W"
```

Expected: `files=2850`, `bytes=98299254`, `sitemap_urls=1016`. Remove the scratch directory when done. The `hugo` binary is about 61 MB.

Observed: the recipe was reproduced on 2026-11-28. It exited 0 with the same counts: `files=2850`, `bytes=98299254`, and `sitemap_urls=1016`.

## Live HTTP baseline

All checks are anonymous GET requests with `curl --compressed`, without following redirects. Visitor request IDs and IPs are not recorded. Date of observation: 2026-11-28.

| Request | Observed result | Used for |
|---|---|---|
| `https://major.io/` | 200, `rel=canonical` to self | Smoke test |
| `/p/fixing-invalid-helos/` | 200, self canonical | Post route |
| `/p/fixing-invalid-helos` (no slash) | 301 to slash form | Trailing slash rule |
| `/p/mysql-time-zone-different-from-system-time-zone/index.html` | 200, canonical to slash form | Index file rule |
| `/p/pxeboot-netboot.xyz-on-mikrotik-router/` | 200, self canonical | Dotted slug |
| Same slug, no slash, `?m=1&m=2` | 301, query kept, to slash form | Query preservation |
| `/2006/12/26/fixing-invalid-helos/` | 200, meta refresh and canonical to `/p/fixing-invalid-helos/` | Legacy alias |
| `/2022/09/02/pxe-boot-netboot.xyz-on-a-mikrotik-router/` | 200, meta refresh and canonical to the new slug | Legacy alias |
| `/2019/01/27/using-the-pressure-stall-information-interface-in-kernel-4.20/` | 200, meta refresh to `/p/using-the-pressure-stall-information-interface-in-kernel-4/` | Legacy alias with dotted path |
| `/page/1/` | 200, meta refresh and canonical to `/` | Pagination |
| `/page/2/` | 200, canonical to `/` | Pagination |
| `/posts/page/2/` | 200, canonical to `/posts/` | Pagination |
| `/index.xml`, `/feed/`, `/feed/index.xml` | 200, `application/xml` | RSS |
| `/feed` | 301 to `/feed/` | RSS redirect |
| `/feed/rss`, `/feed/rss/`, `/feed/atom`, `/feed/atom/` | 404 | Do not assume `_redirects` is live |
| `/sitemap.xml` | 200, `application/xml` | Sitemap |
| `/404.html` | 200, self canonical | Error document |
| `/aws-migration-baseline-missing-20261128/` | 404, same error document, canonical `/404.html` | Unknown path behavior |
| `/.well-known/webfinger` | 404 (file exists in build) | Do not publish it by accident on AWS |
| `/CNAME`, `/_redirects` | 200, `application/octet-stream` | Public today, review before AWS |
| `/bundle.min.js` | 200, `application/javascript`, gzip | Asset |
| `/favicon.ico` | 200, `image/vnd.microsoft.icon`, gzip | Asset |
| `/fonts/JetBrainsMono-Regular.woff2` | 200, `font/woff2`, no encoding | Asset |
| `http://major.io/`, `http://www.major.io/` | 301 to `https://major.io/` | Redirect rule |
| `https://www.major.io/p/fixing-invalid-helos/?a=1&a=2&empty=` | 301, `location: https://major.io/p/fixing-invalid-helos/?a=1&a=2&empty=` | Path and query kept, including empty value |

### CSS fingerprint sample

| Field | Observed value |
|---|---|
| URL | `/css/bundle-all.min.fbae904f66fbbfd9e7b92f97cd20c093a650acca8a4d3de216a7af3589f7bea6.css` |
| Status and type | 200, `text/css; charset=utf-8` |
| Headers | `content-encoding: gzip`, `cache-control: max-age=600`, `vary: Accept-Encoding` |
| Body size (decoded) | 22,224 bytes |
| SHA-256 of decoded body | `fbae904f66fbbfd9e7b92f97cd20c093a650acca8a4d3de216a7af3589f7bea6` (matches the file name) |

Header patterns seen on GitHub Pages:

- Pages, aliases, assets, and 301 responses: `cache-control: max-age=600` and `vary: Accept-Encoding`.
- 404 responses: no `cache-control` header.
- HTML, XML, and most assets: gzip. Some small pages (for example `/page/1/`) return identity encoding.

## DNS baseline

Authoritative answers were read from Porkbun's four nameservers with `+norecurse`.

| Record | Value | TTL | Notes |
|---|---|---|---|
| `major.io` NS (child zone) | `curitiba.ns.porkbun.com.`, `fortaleza.ns.porkbun.com.`, `maceio.ns.porkbun.com.`, `salvador.ns.porkbun.com.` | 86400 | Served by the Porkbun authorities. |
| `major.io` NS (delegation at `.io`) | Same four names | 3600 | Read from `a0.nic.io` with `+norecurse`. |
| `major.io` A | `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153` | Up to 600 observed | See the rollback table. |
| `major.io` AAAA | `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153`, `2606:50c0:8003::153` | Up to 600 observed | GitHub Pages IPv6. |
| `www.major.io` CNAME | `major.github.io.` | Up to 600 observed | Queried at `curitiba.ns.porkbun.com`. |
| `major.io` CNAME | None at the apex | | Apex is A and AAAA only. |
| `major.io` CAA | None | | |
| `io` CAA (`a0.nic.io`) | None | | NOERROR, no CAA answer or authority record. |
| `www.major.io` CAA | Through the CNAME to `major.github.io.`: `issue` and `issuewild` for `digicert.com`, `letsencrypt.org`, and `sectigo.com` | 2975 | No Amazon CAs listed. An ACM certificate for `www` would fail CAA. Enabling it needs an approved plan that changes the current records or picks an approved alternative for `www`. Approval alone does not fix CAA. |

Observed TTLs: Porkbun authorities answered the A query with up to 600 seconds (600 on three nameservers). Some answers show a lower remaining TTL (Fortaleza 515, Salvador 207 on an earlier query), which suggests cached answers. This baseline does not confirm the configured TTL. Confirm the actual TTL in the Porkbun zone before WP11.

### DNSSEC status

| Check | Query | Observed |
|---|---|---|
| `.io` DS for `major.io` at `a0.nic.io` | `dig @a0.nic.io major.io DS +dnssec +norecurse` | NOERROR, no DS answer. NSEC3 records in the authority section prove the absence. |
| Same at `a2.nic.io`, `b0.nic.io`, `c0.nic.io` | Same query | NOERROR, no DS answer, NSEC3 proof. |
| `.io` DNSKEY at `a0.nic.io` | `dig @a0.nic.io io DNSKEY +norecurse` | NOERROR, 4 DNSKEY records. `.io` is signed. |
| `major.io` DNSKEY at Porkbun | `dig @curitiba.ns.porkbun.com major.io DNSKEY +norecurse` | NOERROR, no DNSKEY answer. |

Conclusion: `major.io` is an observed unsigned delegation. Its parent zone has no DS, and Porkbun publishes no DNSKEY. Keep the current settings. Recheck this before WP11, because enabling DNSSEC at Porkbun would need a DS record at `.io`, and a bad DS record can make the domain unresolvable.

Porkbun ALIAS (S1): ALIAS records pass only A and AAAA for web hosting, and they can be used on the root domain. This supports an apex ALIAS to an AWS endpoint later. Public A and AAAA answers do not show what is set in the Porkbun control panel, so this baseline cannot rule out an ALIAS or other hidden record. Confirm the record set in the zone before WP11.

MX, TXT, and other records are not inventoried in WP01. Export the full Porkbun zone before WP11.

## Rollback reference

GitHub Pages stays live until a cut-over is approved. Before any routing change, save the zone and verify the values below in the Porkbun zone. Rollback means restoring these values.

| Record | Name | Value | Observed TTL (confirm in Porkbun) |
|---|---|---|---|
| A | `major.io` | `185.199.108.153` | Up to 600 observed |
| A | `major.io` | `185.199.109.153` | Up to 600 observed |
| A | `major.io` | `185.199.110.153` | Up to 600 observed |
| A | `major.io` | `185.199.111.153` | Up to 600 observed |
| AAAA | `major.io` | `2606:50c0:8000::153` | Up to 600 observed |
| AAAA | `major.io` | `2606:50c0:8001::153` | Up to 600 observed |
| AAAA | `major.io` | `2606:50c0:8002::153` | Up to 600 observed |
| AAAA | `major.io` | `2606:50c0:8003::153` | Up to 600 observed |
| CNAME | `www.major.io` | `major.github.io.` | Up to 600 observed |
| NS (child) | `major.io` | `curitiba`, `fortaleza`, `maceio`, `salvador` `.ns.porkbun.com.` | 86400 |

Resolvers can keep old answers for up to 600 seconds, the highest TTL observed. The configured TTL is still unconfirmed. Some resolvers ignore TTL. The delegation NS at `.io` has TTL 3600, so changes to the nameserver set take longer to propagate. Do not change NS records in WP01 or the cut-over work package without a separate approval.

## Cost and volume (illustrative)

Source for the allowance: S2. It says "1TB of data transfer and 10 million requests free each month across your account, any usage beyond these limits is billed at standard pay-as-you-go rates." Whether this applies to this account, and what the account already uses, is unknown. S2 also describes CloudFront flat-rate plans, which were not evaluated.

This is a planning example, not a price quote. Check current AWS pricing before any decision.

| Scenario | Calculation | Result |
|---|---|---|
| 1M requests per month, 100 KiB average response | 1,000,000 x 102,400 bytes | About 95.4 GiB transfer per month |
| Same, 1 KiB raw log line per request | 1,000,000 x 1,024 bytes | About 0.95 GiB raw logs per month, about 11.4 GiB over 12 months before compression |
| Share of the 10 million request allowance | 1M / 10M | About 10% |
| Share of the 1 TB transfer allowance | 95.4 GiB / about 931 GiB (1 TB decimal) | About 10% |
| Current site size | 98,299,254 bytes | About 98 MB, before deployment overhead |

Shared usage from other projects is not included.

## Open items and operator inputs

| Item | Status |
|---|---|
| AWS account, profile, and authorization for this work | Open. No account has been used. |
| AWS region | Target `us-east-1` only. Not confirmed for any resource. |
| Existing CloudFormation stacks, ACM certificate, and IAM OIDC provider | Unknown. Check before creating resources. |
| Actual traffic, usage against the S2 allowance, and budget | Unknown |
| Full Porkbun zone export, including MX and TXT records | Open, before WP11 |
| Confirm the Porkbun TTL values in the zone | Open, before WP11 |
| Confirm the GitHub Pages scheduled run time in the Actions history | Open |
| `www` CAA and ACM plan | Blocked by `www` CAA until an approved plan exists |
| `/.well-known/webfinger` and `/CNAME` on AWS | Both are in the build. Decide before any AWS publish step. |

## Re-check commands

Read-only commands for the checks above. Replace the resolver names only if the zone changes.

```bash
# Apex and www answers from Porkbun authorities
dig +norecurse +noall +answer @curitiba.ns.porkbun.com major.io A
dig +norecurse +noall +answer @curitiba.ns.porkbun.com major.io AAAA
dig +norecurse +noall +answer @curitiba.ns.porkbun.com www.major.io CNAME

# Delegation NS and TTL at the .io parent (the NS set is in the authority section)
dig +norecurse +noall +authority @a0.nic.io major.io NS

# DS and DNSKEY status (look for NOERROR and an empty answer)
dig @a0.nic.io major.io DS +dnssec +norecurse +comments
dig @curitiba.ns.porkbun.com major.io DNSKEY +norecurse +comments

# CAA at the .io parent
dig @a0.nic.io io CAA +norecurse +comments

# Live redirect and status checks (no -L, so redirects are visible)
curl -s -o /dev/null -D - --compressed "https://www.major.io/p/fixing-invalid-helos/?a=1&a=2&empty="
curl -s -o /dev/null -w '%{http_code} %{content_type}\n' --compressed https://major.io/feed/rss
```
