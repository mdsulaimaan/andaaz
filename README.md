# Andaaz

Live: https://main.d1t6nwurdx18g7.amplifyapp.com

Demo video: https://www.youtube.com/watch?v=2uy0ndz3rRQ

கை அளவு · measured by hand

Andaaz is the Hindi word for a cook's by-feel estimate; கை அளவு (kai alavu) is the Tamil way of saying the same thing.

## The problem

In many Tamil homes, the festive dishes made for Pongal and other winter festivals live only in one cook's memory. Nobody writes them down, because the cook measures by feel: "oru kai" (a handful), "oru glass", "konjam" (a little). When the family wants to cook the same dish next year, or the cook isn't there to ask, the recipe is gone.

A voice note is how families already share these recipes on WhatsApp. But a voice note in Tamil is hard to cook from, and its amounts are vague. Andaaz turns that voice note into a recipe anyone in the family can follow, without losing how the cook said it.

## What Andaaz does

Andaaz turns a cook's Tamil voice note into a clear recipe card, and keeps the cook's own words beside every measured amount.

1. The family records the cook on the Andaaz page, or uploads a voice note they already saved, like one from WhatsApp.
2. Andaaz writes down the Tamil speech and pulls out the ingredients, amounts and steps.
3. The recipe card shows each ingredient with the cook's exact Tamil words next to an amount someone new can measure, such as "1 glass, about 200 ml".
4. Andaaz checks every amount for mistakes that would ruin the dish. When speech-to-text heard "one and a half glasses" as "15 glasses", the card flags it as a question to ask the cook instead of printing it as fact. Amounts the cook didn't give, like "konjam", also become questions in a "Check with the cook" list.
5. The recipe card has a player for the original voice note, so the recipe keeps the cook's voice too.

Each recipe is saved and can be shared with a link, so a family builds up its own cookbook in the cook's voice.

## How it's built on AWS

Andaaz runs fully serverless on AWS in the Sydney region (ap-southeast-2), deployed as one AWS SAM template.

1. AWS Amplify Hosting serves the web page where the family records or uploads the voice note.
2. Amazon API Gateway (HTTP API) and AWS Lambda give the page a secure upload link and let it read finished recipes.
3. Amazon S3 stores each voice note. A new file starts the next step on its own.
4. Amazon Transcribe turns the Tamil speech (ta-IN) into text.
5. Amazon EventBridge notices when the transcript is ready and starts a Lambda function that builds the recipe card and runs the amount checks.
6. Amazon DynamoDB saves each recipe, its status and the cook's original words.

Amazon Translate turns the Tamil into English for the steps and for any ingredient names Andaaz doesn't already know.

The recipe step is a hybrid. Rules and a Tamil measures list decide the ingredients and amounts, so no amount is ever guessed by AI. Amazon Bedrock (Amazon Nova Lite, called inside the Sydney region) runs through a Strands agent and rewrites each of the cook's Tamil sentences as a clear English step. A code check then rejects any step that mentions an ingredient or action the cook didn't say, and uses the Amazon Translate version instead. I set it up this way after an early test where the model wrote the whole recipe: it invented "soak" and "drain" steps and called chilli "pepper". One switch in the template turns Bedrock off, and Andaaz keeps working on rules and Translate alone.

### Fallback routing

Bedrock writes the English for every step, but it never gets the last word. Each step takes the first route that works:

1. **Bedrock's English**, if it passes the code check. The check rejects a step that adds an ingredient, measure, number or cooking action that isn't in that Tamil sentence, changes the dish (tomato rice into "tomato curry"), leaves out an ingredient, or adds a "not" or "without" the cook didn't say.
2. **Bedrock's second try.** A rejected step goes back to the agent once, with the reason.
3. **Amazon Translate's English.** Used for a step that fails twice, and for every step if Bedrock is down, times out or sends back something unusable.
4. **Rules only.** With `UseBedrock=false` in `samconfig.toml`, Bedrock is never called and the steps use Amazon Translate.

The ingredients, amounts and "check with the cook" questions come from the rules on every route, so they are the same whichever route a step took. The card's notes say which steps fell back and why.

The real flow, as `template.yaml` wires it:

```mermaid
flowchart TD
  family(["Family's browser"]) -->|"loads the page"| amplify["AWS Amplify Hosting: web/"]
  family -->|"POST /recipes, GET /recipes, GET /recipes/{id}"| api["API Gateway HTTP API (CORS: the Amplify site only; 5 requests/s)"]
  api --> create["Lambda: CreateRecipe"]
  api --> get["Lambda: GetRecipe"]
  api --> list["Lambda: ListRecipes"]
  create -->|"saves a new recipe"| ddb[("DynamoDB: Recipes table")]
  create -->|"returns a presigned upload link"| family
  family -->|"PUT the voice note"| audio[("S3: audio/")]
  audio -->|"ObjectCreated on audio/"| start["Lambda: TranscribeStart (measures the length, daily minutes limit)"]
  start -->|"saves the measured copy"| checked[("S3: checked/")]
  start -->|"StartTranscriptionJob, ta-IN"| transcribe["Amazon Transcribe"]
  transcribe -->|"reads"| checked
  transcribe -->|"writes the transcript"| transcripts[("S3: transcripts/")]
  transcribe -->|"Transcribe Job State Change"| eb["Amazon EventBridge rule"]
  eb --> process["Lambda: Process (rules + sanity checks)"]
  process -->|"reads"| transcripts
  process -->|"Tamil to English"| translate["Amazon Translate"]
  process -->|"clearer English steps (UseBedrock=true)"| bedrock["Amazon Bedrock: Nova Lite"]
  process -->|"saves the recipe card"| ddb
  get -->|"reads the recipe, signs a playback link"| ddb
  list -->|"reads only the IDs asked for"| ddb
```

Transcribe is paid by the minute, and a small file can hold hours of quiet audio, so the file size alone can't cap the cost. Before starting a job, TranscribeStart reads how long the voice note really is by counting its audio frames, not by trusting a length written in the file. It refuses notes over 15 minutes and stops for the day after 30 minutes of audio in total. Transcribe only reads the measured copy in `checked/`, which no upload link can write to, so a longer file can't be swapped in after the check. Together with 30 new recipes a day, this keeps a bad day at about a dollar.

## Accuracy test

Andaaz got every amount right except one, across 3 real family recipes with about 30 ingredients. While each dish was cooked, my mom used her usual measures, and I compared her real amounts with what Andaaz put on the recipe card.

The one miss was "kaal kilo", a quarter kilo (250 g), which came out as 15 kg. I've since fixed it: Andaaz now reads Tamil fraction words like kaal (a quarter), arai (a half), mukkaal (three quarters) and onnarai (one and a half), and flags any single ingredient over 5 kg or 5 litres for the cook to check.

## AI tools used

* Claude (Anthropic): helped me with the AWS SAM template and the IAM policies and with correcting code errors and security.
* Amazon Transcribe: the speech-to-text inside the app.
* Amazon Translate: turns the Tamil steps and unknown ingredient names into English.
* Amazon Bedrock with Amazon Nova Lite: rewrites each step in clear English. It does not decide ingredients or amounts.
* Strands Agents SDK (open source): runs the Nova Lite agent and its one tool, which looks up Tamil measure words.

## What's next

* Let the family measure their own glass, ladle and spoon once, so every "about 200 ml" becomes their real kitchen measure instead of a starting guess.
* Let the cook answer the "check with the cook" questions with a second voice note, and update the recipe on its own.
* Add Hindi and other Indian languages that Transcribe supports, so more families can save their festive recipes.

## Run it yourself

What you need:

* An AWS account. Everything runs in ap-southeast-2 (Sydney).
* AWS CLI v2, signed in with `aws login`.
* AWS SAM CLI.
* Python 3.12.

1. Create the deploy role, once. Plain `aws login` credentials can't deploy a template that uses the SAM transform, so SAM deploys through the `andaaz-deployer` role, which only your own login may use. Its permissions are in `infra/deployer/`.

   ```bash
   ./infra/deployer/create_deployer_role.sh
   ```

   Then add the `andaaz` profile that `samconfig.toml` uses to `~/.aws/config`, with your own account ID:

   ```ini
   [profile andaaz]
   role_arn = arn:aws:iam::<ACCOUNT_ID>:role/andaaz-deployer
   source_profile = default
   role_session_name = andaaz-deploy
   region = ap-southeast-2
   ```

2. Put the web page on Amplify Hosting. The script uses your normal `aws login` session, creates the Amplify app and its `main` branch the first time, and prints the live address.

   ```bash
   ./scripts/deploy_web.sh
   ```

3. In `samconfig.toml`, set `WebOrigin` to that address (it is the only site allowed to call the API and upload audio). Set `UseBedrock=false` if your account has no Bedrock access. Then build and deploy the backend; `samconfig.toml` already holds the stack name, region and profile.

   ```bash
   sam validate
   sam build
   sam deploy
   ```

4. Copy the `ApiUrl` that `sam deploy` prints into `web/config.js`, then deploy the page again:

   ```bash
   aws cloudformation describe-stacks --stack-name andaaz --region ap-southeast-2 --profile andaaz --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text
   ```

   ```bash
   ./scripts/deploy_web.sh
   ```

5. Run the tests:

   ```bash
   python3.12 -m venv .venv
   ```

   ```bash
   .venv/bin/pip install -r requirements-dev.txt -r src/process/requirements.txt
   ```

   ```bash
   .venv/bin/python -m pytest
   ```
