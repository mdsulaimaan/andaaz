"""Runs when a Transcribe job finishes (EventBridge "Transcribe Job State Change").

COMPLETED: save the Tamil transcript (status TRANSCRIBED), turn it into a
           structured recipe, save it as "recipe" (status READY).
FAILED:    save the reason (status FAILED).

The rule-based fallback extractor always decides the facts (ingredients,
amounts, the cook's Tamil sentences).
USE_BEDROCK=true  -> hybrid: the Strands agent on Amazon Nova Lite rewrites
                     each step in clear English; steps that fail the
                     invention check (or a failed Bedrock call) keep the
                     plain Amazon Translate English.
USE_BEDROCK=false -> steps use plain Amazon Translate English.
Either way the sanity checks run on the result.
"""

import json
import os

import boto3

import fallback
import sanity
from recipe import to_dynamodb

TABLE_NAME = os.environ.get("TABLE_NAME", "Recipes")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
USE_BEDROCK = os.environ.get("USE_BEDROCK", "false").lower() == "true"

_table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
_s3 = boto3.client("s3", region_name=REGION)
_transcribe = boto3.client("transcribe", region_name=REGION)


def transcript_text(transcribe_json):
    """Pull the plain text out of Transcribe's output file."""
    transcripts = transcribe_json.get("results", {}).get("transcripts", [])
    return " ".join(t.get("transcript", "") for t in transcripts).strip()


def make_recipe(transcript_ta, title=None, use_bedrock=USE_BEDROCK, ask=None):
    """Transcript -> checked recipe dict.

    The fallback extractor always decides the facts: ingredients, amounts and
    each step's Tamil sentence. With Bedrock on (the hybrid), the agent only
    rewrites each step in clearer English; any step that fails the
    invention check keeps the plain Amazon Translate English.
    `ask` lets tests replace the real agent.
    """
    recipe = fallback.extract(transcript_ta, title)
    if use_bedrock:
        apply_bedrock_steps(recipe, ask)
    return sanity.check_recipe(recipe, transcript_ta)


def apply_bedrock_steps(recipe, ask=None):
    """Swap in the agent's English steps where they pass the check (in place).

    Fallback routing, step by step:
      1. The agent rewrites every step.
      2. Each step is checked (bedrock_agent.check_step). A step that fails
         goes back to the agent once, with the reason.
      3. A step that fails again, or any step when Bedrock is down or replies
         with something unusable, keeps the plain Amazon Translate English.
    """
    try:
        import bedrock_agent  # loads the Strands SDK only when needed
    except Exception as error:
        print(f"Bedrock agent could not load, keeping Amazon Translate steps: {error}")
        recipe["notes"] = ("The Bedrock agent failed, so the steps use plain Amazon Translate. "
                           + recipe["notes"])
        return
    kwargs = {"ask": ask} if ask else {}
    steps = recipe["steps"]

    def check(step, en):
        draft = None if step["en"] == fallback.NO_TRANSLATION else step["en"]
        return bedrock_agent.check_step(en, draft, recipe["ingredients"], step["ta"])

    # Try 1: every step.
    try:
        english = bedrock_agent.rewrite_steps([s["ta"] for s in steps], recipe["ingredients"], **kwargs)
    except Exception as error:
        print(f"Bedrock agent failed, keeping Amazon Translate steps: {type(error).__name__}: {error}")
        recipe["notes"] = ("The Bedrock agent failed, so the steps use plain Amazon Translate. "
                           + recipe["notes"])
        return
    problems = {}
    accepted = {}
    for index, (step, en) in enumerate(zip(steps, english)):
        problem = check(step, en) if en else "gave no English"
        if problem:
            problems[index] = problem
        else:
            accepted[index] = en

    # Try 2: only the steps that failed, told why.
    if problems:
        order = sorted(problems)
        feedback = [(n, problems[i]) for n, i in enumerate(order, start=1)]
        try:
            retry = bedrock_agent.rewrite_steps([steps[i]["ta"] for i in order], recipe["ingredients"],
                                                feedback=feedback, **kwargs)
        except Exception as error:
            print(f"Bedrock retry failed: {type(error).__name__}: {error}")
            retry = [None] * len(order)
        for i, en in zip(order, retry):
            problem = check(steps[i], en) if en else problems[i]
            if problem:
                problems[i] = problem
            else:
                accepted[i] = en
                del problems[i]

    for index, en in accepted.items():
        steps[index]["en"] = en
    for index, problem in problems.items():
        print(f"Step {steps[index]['step']}: kept Translate version; AI step {problem}")
    recipe["notes"] = recipe["notes"].replace(
        "Made by the simple fallback extractor (no AI model).",
        "Ingredients and amounts by the rule-based extractor; English steps rewritten by "
        "the Bedrock agent (Amazon Nova Lite) from the cook's own sentences.")
    if problems:
        rejected = [f"step {steps[i]['step']} ({problems[i]})" for i in sorted(problems)]
        recipe["notes"] += (" The AI wording was rejected for " + "; ".join(rejected)
                            + ", so the plain Amazon Translate wording is shown there.")


def handler(event, context):
    detail = event.get("detail", {})
    job_name = detail.get("TranscriptionJobName", "")
    status = detail.get("TranscriptionJobStatus")

    # Every Transcribe job in the account sends this event; skip ones that
    # aren't ours (our job names are recipe IDs).
    recipe_id = job_name
    item = _table.get_item(Key={"recipeId": recipe_id}).get("Item")
    if item is None:
        print(f"Job {job_name} is not an Andaaz recipe; ignoring")
        return

    if status != "COMPLETED":
        # The event usually carries the reason; if not, ask Transcribe.
        reason = detail.get("FailureReason")
        if not reason:
            job = _transcribe.get_transcription_job(TranscriptionJobName=job_name)
            reason = job["TranscriptionJob"].get("FailureReason", "Unknown error")
        set_status(recipe_id, "FAILED", failureReason=reason)
        print(f"{recipe_id}: transcription failed: {reason}")
        return

    obj = _s3.get_object(Bucket=BUCKET_NAME, Key=f"transcripts/{recipe_id}.json")
    text = transcript_text(json.loads(obj["Body"].read()))
    set_status(recipe_id, "TRANSCRIBED", transcriptTa=text)
    print(f"{recipe_id}: saved transcript ({len(text)} characters)")

    try:
        recipe = make_recipe(text, item.get("title"))
    except Exception as error:
        print(f"{recipe_id}: could not build the recipe: {error}")
        set_status(recipe_id, "FAILED", failureReason=f"Recipe extraction failed: {error}")
        return
    set_status(recipe_id, "READY", recipe=to_dynamodb(recipe))
    print(f"{recipe_id}: recipe ready ({len(recipe['ingredients'])} ingredients)")


def set_status(recipe_id, status, **extra):
    """Update the recipe's status (plus any extra fields) in DynamoDB."""
    fields = {"status": status, **extra}
    _table.update_item(
        Key={"recipeId": recipe_id},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames={f"#{k}": k for k in fields},
        ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
    )
