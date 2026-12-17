"""Runs when an audio file lands in S3 under audio/.

It starts an Amazon Transcribe batch job for that recipe and marks the
recipe as TRANSCRIBING. Transcribe writes its result to
transcripts/{recipeId}.json in the same bucket.
"""

import os
from urllib.parse import unquote_plus

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "Recipes")
REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
DEFAULT_LANGUAGE = "ta-IN"
# Transcribe is paid by the minute, so very large files are refused.
# 20 MB is far more than a 10-minute phone recording needs.
MAX_AUDIO_BYTES = 20 * 1024 * 1024

_table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
_transcribe = boto3.client("transcribe", region_name=REGION)
_s3 = boto3.client("s3", region_name=REGION)


def recipe_id_from_key(key):
    """'audio/1234-abcd.m4a' -> '1234-abcd'"""
    file_name = key.rsplit("/", 1)[-1]
    return file_name.rsplit(".", 1)[0]


def handler(event, context):
    # One S3 event can hold several uploaded files.
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])  # S3 URL-encodes keys
        recipe_id = recipe_id_from_key(key)

        item = _table.get_item(Key={"recipeId": recipe_id}).get("Item")
        if item is None:
            print(f"No recipe for {key}; ignoring")
            continue

        # The S3 event already says how big the file is: refuse big ones
        # before Transcribe is started, and delete them so they cost nothing.
        size = record["s3"]["object"].get("size", 0)
        if size > MAX_AUDIO_BYTES:
            print(f"{key} is {size} bytes, over the {MAX_AUDIO_BYTES} limit; refused")
            _s3.delete_object(Bucket=bucket, Key=key)
            set_status(recipe_id, "FAILED",
                       failureReason="The voice note is bigger than 20 MB. Please send a shorter one")
            continue

        try:
            _transcribe.start_transcription_job(
                TranscriptionJobName=recipe_id,
                LanguageCode=item.get("language", DEFAULT_LANGUAGE),
                MediaFormat=item["mediaFormat"],
                Media={"MediaFileUri": f"s3://{bucket}/{key}"},
                OutputBucketName=bucket,
                OutputKey=f"transcripts/{recipe_id}.json",
            )
        except _transcribe.exceptions.ConflictException:
            # A job with this name already exists (S3 sent the event twice).
            print(f"Job {recipe_id} already exists; nothing to do")
            continue
        except Exception as error:  # e.g. an unsupported language code
            print(f"Could not start job for {recipe_id}: {error}")
            set_status(recipe_id, "FAILED", failureReason=str(error))
            continue

        set_status(recipe_id, "TRANSCRIBING", transcriptionJobName=recipe_id)
        print(f"Started transcription job {recipe_id}")


def set_status(recipe_id, status, **extra):
    """Update the recipe's status (plus any extra fields) in DynamoDB."""
    fields = {"status": status, **extra}
    _table.update_item(
        Key={"recipeId": recipe_id},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames={f"#{k}": k for k in fields},
        ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
    )
