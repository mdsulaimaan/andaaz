# Andaaz — project rules for Claude Code

**Andaaz** (Hindi for a cook's "by feel" measuring) turns a home cook's voice note
into a clear recipe card.

A family records the home cook (a mother, aunt, grandparent or anyone who cooks by
feel) speaking in **Tamil**, or uploads an old saved voice note (for example a
WhatsApp voice note). The app:

1. keeps the original voice recording,
2. turns it into a recipe card with real measurements, and
3. lists questions to ask the cook wherever an amount is unclear ("a handful", "enough salt").

Hackathon theme: make winter easier or bring festive cheer (festive family cooking).

## Hard rules (never break these)

### AWS region
- Use **ap-southeast-2 (Sydney)** for everything.
- The account cannot use other regions or cross-Region features.
- **Never** use cross-Region inference profiles: no model IDs starting with
  `us.`, `eu.`, `apac.`, `au.` or `global.`.

### Credentials
- Credentials come from `aws login` (cached temporary credentials).
- **Never** create IAM access keys.
- **Never** write secrets, keys or tokens into any file (code, config, `.env`, docs).

### Cost: $20 spend limit
- Use only pay-per-use, serverless services:
  S3, Lambda, API Gateway (HTTP API), DynamoDB on-demand, Amazon Transcribe,
  Amazon Translate, Amazon EventBridge, Amazon Bedrock, AWS Amplify Hosting.
- **Never** create NAT gateways, VPCs, OpenSearch, RDS, EC2, or anything billed by the hour.

### Infrastructure
- One AWS SAM template (`template.yaml`) for all infrastructure. SAM CLI 1.175 is installed.
- Lambda functions use **Python 3.12** on **arm64**.

### Deploying
- Plain `aws login` credentials fail on any template with the SAM transform
  ("security token included in the request is invalid").
- So SAM deploys through the IAM role `andaaz-deployer`, via the `andaaz` profile
  (already set in `samconfig.toml`). Its trust policy allows only my login.
- Its permissions are least-privilege and live in `infra/deployer/`. When a new
  AWS service or resource type is added to the template, extend
  `permissions-policy.json`, **show me the change first**, then apply it with
  `infra/deployer/create_deployer_role.sh`.

- The web page (`web/`) is hosted on AWS Amplify Hosting (no Git). Redeploy it
  with `./scripts/deploy_web.sh`, which uses my normal `aws login` session.
  Live at https://main.d1t6nwurdx18g7.amplifyapp.com
- CORS (API and S3) allows only that address, via `WebOrigin` in `samconfig.toml`.

### Bedrock
- Model: `amazon.nova-lite-v1:0` in ap-southeast-2, called in-region (plain model ID, no prefix).
- Bedrock access may still be blocked on the account, so the app must keep working without it.
- Setting `USE_BEDROCK=false` switches to the fallback (rule-based) extractor.

## How to work with me

- I understand Python concepts but I'm still learning to write code.
- For each file you create, explain it in two or three plain sentences.
- Keep the code simple and well commented. Prefer clear, boring code over clever code.
- After each finished step: run the checks (tests, `sam validate`, etc.), then make a
  git commit with a clear message.
- Keep `AI_TOOLS.md` up to date: it lists every AI tool used (Claude Code as a dev tool,
  and Amazon Transcribe / Translate / Bedrock as product features). The hackathon
  writeup must list them.
