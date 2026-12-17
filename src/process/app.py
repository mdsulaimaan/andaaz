"""Runs when a Transcribe job finishes (EventBridge "Transcribe Job State Change").

For now it only saves the Tamil transcript to the recipe as transcriptTa and
sets status TRANSCRIBED, or sets FAILED with the reason. Later this is where
the recipe gets extracted (Bedrock or the fallback extractor).
"""

import json
import os

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "Recipes")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
REGION = os.environ.get("AWS_REGION", "ap-southeast-2")

_table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
_s3 = boto3.client("s3", region_name=REGION)
_transcribe = boto3.client("transcribe", region_name=REGION)


def transcript_text(transcribe_json):
    """Pull the plain text out of Transcribe's output file."""
    transcripts = transcribe_json.get("results", {}).get("transcripts", [])
    return " ".join(t.get("transcript", "") for t in transcripts).strip()


def handler(event, context):
    detail = event.get("detail", {})
    job_name = detail.get("TranscriptionJobName", "")
    status = detail.get("TranscriptionJobStatus")

    # Every Transcribe job in the account sends this event; skip ones that
    # aren't ours (our job names are recipe IDs).
    recipe_id = job_name
    if "Item" not in _table.get_item(Key={"recipeId": recipe_id}):
        print(f"Job {job_name} is not an Andaaz recipe; ignoring")
        return

    if status == "COMPLETED":
        obj = _s3.get_object(Bucket=BUCKET_NAME, Key=f"transcripts/{recipe_id}.json")
        text = transcript_text(json.loads(obj["Body"].read()))
        set_status(recipe_id, "TRANSCRIBED", transcriptTa=text)
        print(f"{recipe_id}: saved transcript ({len(text)} characters)")
    else:
        # The event usually carries the reason; if not, ask Transcribe.
        reason = detail.get("FailureReason")
        if not reason:
            job = _transcribe.get_transcription_job(TranscriptionJobName=job_name)
            reason = job["TranscriptionJob"].get("FailureReason", "Unknown error")
        set_status(recipe_id, "FAILED", failureReason=reason)
        print(f"{recipe_id}: transcription failed: {reason}")


def set_status(recipe_id, status, **extra):
    """Update the recipe's status (plus any extra fields) in DynamoDB."""
    fields = {"status": status, **extra}
    _table.update_item(
        Key={"recipeId": recipe_id},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames={f"#{k}": k for k in fields},
        ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
    )
