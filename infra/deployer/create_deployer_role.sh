#!/usr/bin/env bash
# Creates (or updates) the IAM role "andaaz-deployer" that SAM uses to deploy.
# Run it while signed in with `aws login` (your normal credentials).
# No access keys are created and no secrets are written anywhere.
set -euo pipefail
cd "$(dirname "$0")"

ROLE=andaaz-deployer

# Fill the placeholders in the policy files with your account and login IDs.
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
LOGIN_USERID=$(aws sts get-caller-identity --query UserId --output text)
fill() { sed -e "s|ACCOUNT_ID|$ACCOUNT_ID|g" -e "s|LOGIN_USERID|$LOGIN_USERID|g" "$1"; }

# 1) The role itself, with the trust policy (who may use it).
if aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" \
    --policy-document "$(fill trust-policy.json)"
else
  aws iam create-role --role-name "$ROLE" \
    --description "Deploys the andaaz SAM stack in ap-southeast-2" \
    --assume-role-policy-document "$(fill trust-policy.json)" >/dev/null
fi

# 2) The permissions (what it may do), as an inline policy on the role.
aws iam put-role-policy --role-name "$ROLE" --policy-name andaaz-sam-deploy \
  --policy-document "$(fill permissions-policy.json)"

echo "Role ready: arn:aws:iam::$ACCOUNT_ID:role/$ROLE"
