#!/usr/bin/env bash
# Remotion Lambda: deploy the function, upload the ViralHighlight site, then render.
# https://www.remotion.dev/docs/recorder/lambda-rendering
set -euo pipefail
cd "$(dirname "$0")"

REGION="${REMOTION_AWS_REGION:-eu-north-1}"
SITE="${REMOTION_SITE_NAME:-viral-highlight}"
ENTRY="${REMOTION_ENTRY:-../frontend/remotion/index.ts}"
export AWS_PROFILE="${AWS_PROFILE:-streamclip-deploy}"
export REMOTION_AWS_REGION="$REGION"

PUBLIC_DIR="${REMOTION_PUBLIC_DIR:-../frontend/public}"

# 2048 MB RAM is Remotion's default. 2048 MB disk holds a ~200 MB segment
# plus Chrome. framesPerLambda stays unset so a render uses many short Lambdas.
npx remotion lambda functions deploy \
  --memory=2048 \
  --disk=2048 \
  --timeout=900 \
  --region="$REGION"
npx remotion lambda sites create "$ENTRY" \
  --site-name="$SITE" \
  --region="$REGION" \
  --public-dir="$PUBLIC_DIR"

if [[ $# -ge 1 ]]; then
  COMPOSITION="$1"
  shift
  npx remotion lambda render "$SITE" "$COMPOSITION" --region="$REGION" "$@"
fi
