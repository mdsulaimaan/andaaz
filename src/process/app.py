"""Runs when a Transcribe job finishes (EventBridge "Transcribe Job State Change").

COMPLETED: save the Tamil transcript (status TRANSCRIBED), turn it into a
           structured recipe, save it as "recipe" (status READY).
FAILED:    save the reason (status FAILED).

USE_BEDROCK=true  -> the Strands agent on Amazon Nova Lite makes the recipe;
                     if it fails for any reason, the fallback extractor is used.
USE_BEDROCK=false -> the fallback extractor (no AI model) makes the recipe.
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


def make_recipe(transcript_ta, title=None, use_bedrock=USE_BEDROCK):
    """Transcript -> checked recipe dict, using Bedrock or the fallback."""
    recipe = None
    if use_bedrock:
        try:
            import bedrock_agent  # loads the Strands SDK only when needed
            recipe = bedrock_agent.extract(transcript_ta, title)
        except Exception as error:
            print(f"Bedrock agent failed, using the fallback extractor: {type(error).__name__}: {error}")
            recipe = fallback.extract(transcript_ta, title)
            recipe["notes"] = ("The Bedrock agent failed, so the simple fallback extractor was used. "
                               + recipe["notes"])
    else:
        recipe = fallback.extract(transcript_ta, title)
    return sanity.check_recipe(recipe, transcript_ta)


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
