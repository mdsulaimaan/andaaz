# Andaaz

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

## Accuracy test

Andaaz got every amount right except one, across 3 real family recipes with about 30 ingredients. While each dish was cooked, my mom used her usual measures, and I compared her real amounts with what Andaaz put on the recipe card.

The one miss was "kaal kilo", a quarter kilo (250 g), which came out as 15 kg. I've since fixed it: Andaaz now reads Tamil fraction words like kaal (a quarter), arai (a half), mukkaal (three quarters) and onnarai (one and a half), and flags any single ingredient over 5 kg or 5 litres for the cook to check.

## AI tools used

* Claude (Anthropic): helped me with the AWS SAM template and the IAM policies.
* Amazon Transcribe: the speech-to-text inside the app.
* Amazon Translate: turns the Tamil steps and unknown ingredient names into English.
* Amazon Bedrock with Amazon Nova Lite: rewrites each step in clear English. It does not decide ingredients or amounts.
* Strands Agents SDK (open source): runs the Nova Lite agent and its one tool, which looks up Tamil measure words.

## What's next

* Let the family measure their own glass, ladle and spoon once, so every "about 200 ml" becomes their real kitchen measure instead of a starting guess.
* Let the cook answer the "check with the cook" questions with a second voice note, and update the recipe on its own.
* Add Hindi and other Indian languages that Transcribe supports, so more families can save their festive recipes.
