#!/usr/bin/env bash
# Deploys the web/ folder to AWS Amplify Hosting (Sydney), without Git.
# Run from anywhere:   ./scripts/deploy_web.sh
#
# Uses your normal `aws login` session. The first run creates the Amplify app
# "andaaz" and its "main" branch; later runs reuse them. Each run zips web/,
# uploads the zip, and starts a deployment (no build step, no Git).
set -euo pipefail
cd "$(dirname "$0")/.."

REGION=ap-southeast-2
APP_NAME=andaaz
BRANCH=main

# 1) Find the app, or create it the first time.
APP_ID=$(aws amplify list-apps --region "$REGION" \
  --query "apps[?name=='$APP_NAME'].appId | [0]" --output text)
if [ "$APP_ID" = "None" ] || [ -z "$APP_ID" ]; then
  echo "Creating Amplify app '$APP_NAME'..."
  APP_ID=$(aws amplify create-app --region "$REGION" --name "$APP_NAME" \
    --platform WEB --query app.appId --output text)
fi

# 2) Find the branch, or create it the first time.
if ! aws amplify get-branch --region "$REGION" --app-id "$APP_ID" \
     --branch-name "$BRANCH" >/dev/null 2>&1; then
  echo "Creating branch '$BRANCH'..."
  aws amplify create-branch --region "$REGION" --app-id "$APP_ID" \
    --branch-name "$BRANCH" --stage PRODUCTION >/dev/null
fi

# 3) Zip web/ so index.html sits at the top of the zip.
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
# Skip macOS files and any scratch file whose name starts with "_".
(cd web && zip -qr "$WORK/web.zip" . -x '.DS_Store' -x '_*')

# 4) Ask Amplify for an upload link, upload the zip, start the deployment.
read -r JOB_ID UPLOAD_URL < <(aws amplify create-deployment --region "$REGION" \
  --app-id "$APP_ID" --branch-name "$BRANCH" \
  --query '[jobId, zipUploadUrl]' --output text)
curl --fail --silent --show-error -X PUT -T "$WORK/web.zip" \
  -H "Content-Type: application/zip" "$UPLOAD_URL"
aws amplify start-deployment --region "$REGION" --app-id "$APP_ID" \
  --branch-name "$BRANCH" --job-id "$JOB_ID" >/dev/null

# 5) Wait until it's live.
echo -n "Deploying (job $JOB_ID)"
while true; do
  STATUS=$(aws amplify get-job --region "$REGION" --app-id "$APP_ID" \
    --branch-name "$BRANCH" --job-id "$JOB_ID" --query job.summary.status --output text)
  case "$STATUS" in
    SUCCEED) echo " done."; break ;;
    FAILED|CANCELLED) echo " $STATUS"; exit 1 ;;
    *) echo -n "."; sleep 3 ;;
  esac
done

DOMAIN=$(aws amplify get-app --region "$REGION" --app-id "$APP_ID" \
  --query app.defaultDomain --output text)
echo "Live at: https://$BRANCH.$DOMAIN"
