#!/usr/bin/env bash
# ☁️ Deploy the built Hugo site to the private AWS content bucket.
#
# Preview is the default: s3deploy -try reports changes and writes nothing remotely.
# Live preflights the same -try output, uploads, proves the upload left nothing
# pending, and only then creates one /* CloudFront invalidation.
#
# Why the extra verification passes: pinned s3deploy v2.16.0 returns upload and
# delete API errors (lib/deployer.go, main.go), but max-delete truncates instead
# of failing and DeleteObjects ignores per-key errors in a 200 response
# (lib/store.go, lib/s3.go). A preflight -try rejects an over-cap delete set
# before writing, and a post-upload -try is the only local proof that the
# release is complete. Never loop a cap to clear it.
set -euo pipefail

readonly REQUIRED_REGION="us-east-1"
readonly CONFIG_FILE=".s3deploy.aws.yml"
readonly SOURCE_DIR="public"
readonly MIN_PUBLIC_FILES=1000
readonly MAX_DELETE=256
readonly REQUIRED_PATHS=(index.html 404.html sitemap.xml index.xml feed/index.xml)

# 🧾 The pinned terminal summary from lib/stats.go: "Deleted %d of %d, uploaded
# %d, skipped %d (%.0f%% changed)". Numbers are plain decimal with no padding.
readonly SUMMARY_RE='^Deleted (0|[1-9][0-9]*) of (0|[1-9][0-9]*), uploaded (0|[1-9][0-9]*), skipped (0|[1-9][0-9]*) \([0-9]+% changed\)$'
readonly HIDDEN_RE='(^|/)\.[^/]+'

usage() {
  cat <<'EOF'
Usage: scripts/deploy-aws.sh [--mode validate|preview|live]

The source is always the fixed public/ tree next to this config, and the
script must run from the repository root.

Environment for preview and live:
  AWS_REGION                       Must be us-east-1.
  AWS_CONTENT_BUCKET               Content bucket name.
  AWS_CLOUDFRONT_DISTRIBUTION_ID   Required in live mode.
  S3DEPLOY_BIN                     s3deploy binary (default: s3deploy on PATH).

Validate checks the local build without AWS settings or deployment commands.
Preview (default) passes -try and never uploads, deletes, or invalidates.
Live preflights, uploads, verifies with a second -try, then invalidates /*.
EOF
}

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

mode="preview"

while (($# > 0)); do
  case "$1" in
    --mode)
      (($# >= 2)) || die "--mode needs a value (validate, preview, or live)"
      mode=$2
      shift 2
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[[ $mode == validate || $mode == preview || $mode == live ]] ||
  die "unsupported mode '$mode' (allowed: validate, preview, live)"
[[ -f $CONFIG_FILE ]] || die "missing $CONFIG_FILE; run from the repository root"
[[ -L $SOURCE_DIR ]] && die "refusing symlinked source directory: $SOURCE_DIR"
[[ -d $SOURCE_DIR ]] || die "source directory '$SOURCE_DIR' is missing; build the site first"
if [[ $mode != validate ]]; then
  [[ -n ${AWS_CONTENT_BUCKET:-} ]] || die "set AWS_CONTENT_BUCKET to the content bucket name"
  [[ ${AWS_REGION:-} == "$REQUIRED_REGION" ]] || die "set AWS_REGION to $REQUIRED_REGION (got '${AWS_REGION:-unset}')"
  if [[ $mode == live ]]; then
    [[ -n ${AWS_CLOUDFRONT_DISTRIBUTION_ID:-} ]] || die "set AWS_CLOUDFRONT_DISTRIBUTION_ID before a live deploy"
  fi
fi

# 🧮 Count exactly the regular objects s3deploy will upload. Reject symlinks and
# special files anywhere, then exclude every hidden path component so .git,
# .well-known, and editor junk never enter the plan or the count.
eligible_count=0
# 🔎 Keep the walk's PID: EOF alone does not mean find succeeded.
exec {walk_fd}< <(find "$SOURCE_DIR" -mindepth 1 -print0)
walk_pid=$!
while IFS= read -r -d '' entry; do
  relative=${entry#"$SOURCE_DIR"/}
  if [[ -L $entry ]]; then
    die "refusing symlink in $SOURCE_DIR: $relative"
  fi
  if [[ -d $entry ]]; then
    continue
  fi
  if [[ ! -f $entry ]]; then
    die "refusing special file in $SOURCE_DIR: $relative"
  fi
  if [[ $relative =~ $HIDDEN_RE ]]; then
    continue
  fi
  eligible_count=$((eligible_count + 1))
done <&"$walk_fd"
exec {walk_fd}<&-
wait "$walk_pid" || die "could not enumerate $SOURCE_DIR"

for path in "${REQUIRED_PATHS[@]}"; do
  file="$SOURCE_DIR/$path"
  [[ -L $file ]] && die "the build is unsafe: $file is a symlink"
  [[ -f $file && -s $file ]] || die "the build is incomplete: $file is missing or empty"
done

# 🚧 A legitimate build is well above this floor; a smaller tree is truncated.
((eligible_count >= MIN_PUBLIC_FILES)) || die "the build looks incomplete: $eligible_count files, expected at least $MIN_PUBLIC_FILES"

if [[ $mode == validate ]]; then
  printf 'Validated %d files in %s\n' "$eligible_count" "$SOURCE_DIR"
  exit 0
fi

readonly S3DEPLOY="${S3DEPLOY_BIN:-s3deploy}"
deploy_args=(-config "$CONFIG_FILE" -source "$SOURCE_DIR" -bucket "$AWS_CONTENT_BUCKET" -region "$REQUIRED_REGION")

run_deploy() { "$S3DEPLOY" "${deploy_args[@]}" "$@"; }

# 📖 Parse one exact summary that must be the last non-empty output line. Sets
# SUMMARY_DELETED, SUMMARY_TOTAL, SUMMARY_UPLOADED, and SUMMARY_SKIPPED.
parse_summary() {
  local output=$1 context=$2 line last_line summary
  local -a matches=()
  while IFS= read -r line; do
    [[ -z $line ]] && continue
    last_line=$line
    if [[ $line =~ $SUMMARY_RE ]]; then
      matches[${#matches[@]}]=$line
    fi
  done <<< "$output"
  ((${#matches[@]} == 1)) || die "$context: expected exactly one s3deploy summary line, found ${#matches[@]}"
  summary=${matches[0]}
  [[ $summary == "$last_line" ]] || die "$context: the s3deploy summary is not the final output line"
  [[ $summary =~ $SUMMARY_RE ]] || die "$context: could not parse the s3deploy summary"
  SUMMARY_DELETED=${BASH_REMATCH[1]}
  SUMMARY_TOTAL=${BASH_REMATCH[2]}
  SUMMARY_UPLOADED=${BASH_REMATCH[3]}
  SUMMARY_SKIPPED=${BASH_REMATCH[4]}
}

if [[ $mode == preview ]]; then
  printf 'Preview: %d files in %s -> s3://%s (no remote changes)\n' \
    "$eligible_count" "$SOURCE_DIR" "$AWS_CONTENT_BUCKET"
  preview_output=$(run_deploy -try -v) || die "the preview deploy failed"
  printf '%s\n' "$preview_output"
  parse_summary "$preview_output" "preview"
  ((SUMMARY_UPLOADED + SUMMARY_SKIPPED == eligible_count)) ||
    die "preview: the plan covers $((SUMMARY_UPLOADED + SUMMARY_SKIPPED)) of $eligible_count eligible files; not trusting it"
  ((SUMMARY_TOTAL <= MAX_DELETE)) ||
    die "preview: $SUMMARY_TOTAL pending deletes, above the $MAX_DELETE cap; a live deploy would truncate"
  exit 0
fi

printf 'Live: %d files in %s -> s3://%s\n' "$eligible_count" "$SOURCE_DIR" "$AWS_CONTENT_BUCKET"

# 🛫 Reject an over-cap delete set before any live write. max-delete truncates
# rather than fails, so this is the only point where the full count is visible.
preflight_output=$(run_deploy -try) || die "the preflight check failed; not uploading"
parse_summary "$preflight_output" "preflight"
((SUMMARY_UPLOADED + SUMMARY_SKIPPED == eligible_count)) ||
  die "preflight: the plan covers $((SUMMARY_UPLOADED + SUMMARY_SKIPPED)) of $eligible_count eligible files; not uploading"
((SUMMARY_TOTAL <= MAX_DELETE)) ||
  die "preflight: $SUMMARY_TOTAL pending deletes, above the $MAX_DELETE cap; not uploading"

run_deploy -v || die "the upload failed; not invalidating"

printf 'Verifying the upload with a second -try pass\n'
verify_output=$(run_deploy -try) || die "the post-upload verification failed; not invalidating"
printf '%s\n' "$verify_output"
parse_summary "$verify_output" "post-upload verification"
((SUMMARY_DELETED == 0 && SUMMARY_TOTAL == 0 && SUMMARY_UPLOADED == 0)) ||
  die "post-upload verification found pending changes (deleted $SUMMARY_DELETED of $SUMMARY_TOTAL, uploaded $SUMMARY_UPLOADED); not invalidating"
((SUMMARY_SKIPPED == eligible_count)) ||
  die "post-upload verification skipped $SUMMARY_SKIPPED of $eligible_count eligible files; not invalidating"

invalidation_id=$(aws cloudfront create-invalidation \
  --distribution-id "$AWS_CLOUDFRONT_DISTRIBUTION_ID" \
  --paths '/*' \
  --query 'Invalidation.Id' \
  --output text) || die "the CloudFront invalidation failed; the release is uploaded but not invalidated"
[[ -n $invalidation_id && $invalidation_id != None ]] || die "the CloudFront invalidation returned no ID"

printf 'Invalidated /* on %s (invalidation %s)\n' "$AWS_CLOUDFRONT_DISTRIBUTION_ID" "$invalidation_id"
