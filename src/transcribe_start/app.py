"""Runs when an audio file lands in S3 under audio/.

It starts an Amazon Transcribe batch job for that recipe and marks the
recipe as TRANSCRIBING. Transcribe writes its result to
transcripts/{recipeId}.json in the same bucket.

Transcribe is paid by the minute, so before starting a job it reads how long
the voice note really is (audio_length.py) and takes those minutes from a
daily allowance. When the allowance is used up, the recipe fails with a
clear message instead of costing money.

The upload link stays valid for 15 minutes, so the measured bytes are saved
to checked/{recipeId}.{ext}, which no upload link can write to, and
Transcribe (and playback) use that copy. Swapping in a longer file after the
check changes nothing.
"""

import os
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

from audio_length import audio_length

TABLE_NAME = os.environ.get("TABLE_NAME", "Recipes")
REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
DEFAULT_LANGUAGE = "ta-IN"
# Transcribe is paid by the minute, so very large files are refused.
# 20 MB is far more than a 10-minute phone recording needs.
MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_AUDIO_SECONDS = 15 * 60        # one voice note can be at most 15 minutes
DAILY_AUDIO_SECONDS = 30 * 60      # all voice notes together: 30 minutes a day (UTC)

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
        # Only the first upload of a new recipe is checked and transcribed.
        # This ignores a repeated S3 event and a second upload to the same link.
        if not claim_upload(recipe_id):
            print(f"{recipe_id} was already handled; deleting the extra upload {key}")
            _s3.delete_object(Bucket=bucket, Key=key)
            continue

        # The S3 event already says how big the file is: refuse big ones
        # before Transcribe is started, and delete them so they cost nothing.
        size = record["s3"]["object"].get("size", 0)
        if size > MAX_AUDIO_BYTES:
            refuse(bucket, key, recipe_id, "The voice note is bigger than 20 MB. Please send a shorter one")
            continue

        # How long is it really? (Read from the audio, not trusted from the name.)
        data = _s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        measured = audio_length(data)
        if measured is None:
            refuse(bucket, key, recipe_id,
                   "We couldn't read this voice note. Please send it as a WhatsApp voice note, "
                   ".m4a, .mp3, .ogg, .webm, .wav or .amr file")
            continue
        seconds, media_format = measured
        if seconds > MAX_AUDIO_SECONDS:
            refuse(bucket, key, recipe_id,
                   f"The voice note is {seconds / 60:.0f} minutes long. "
                   f"Please send one shorter than {MAX_AUDIO_SECONDS // 60} minutes")
            continue
        if not take_audio_seconds(seconds):
            refuse(bucket, key, recipe_id,
                   "Today's listening time is used up. Please try again tomorrow")
            continue

        # Save exactly the bytes we measured where no upload link can write,
        # then drop the upload itself.
        checked_key = "checked/" + key.rsplit("/", 1)[-1]
        _s3.put_object(Bucket=bucket, Key=checked_key, Body=data)
        _s3.delete_object(Bucket=bucket, Key=key)

        try:
            _transcribe.start_transcription_job(
                TranscriptionJobName=recipe_id,
                LanguageCode=item.get("language", DEFAULT_LANGUAGE),
                MediaFormat=media_format,
                Media={"MediaFileUri": f"s3://{bucket}/{checked_key}"},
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

        set_status(recipe_id, "TRANSCRIBING", transcriptionJobName=recipe_id,
                   audioKey=checked_key, audioSeconds=str(seconds))
        print(f"Started transcription job {recipe_id}")


def claim_upload(recipe_id, table=None):
    """Mark the recipe's upload as being handled. False if it already was.

    The condition makes this true exactly once per recipe, even when S3
    sends the event twice or two uploads arrive together.
    """
    table = table or _table
    try:
        table.update_item(
            Key={"recipeId": recipe_id},
            UpdateExpression="SET uploadClaimed = :yes",
            ConditionExpression="#st = :uploading AND attribute_not_exists(uploadClaimed)",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":yes": True, ":uploading": "UPLOADING"},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def take_audio_seconds(seconds, table=None, today=None):
    """Take `seconds` from today's listening allowance. False when it won't fit.

    One counter item per day ("daily-audio#2026-12-19") in the Recipes table.
    The condition makes DynamoDB refuse the addition if it would go over the
    allowance, even when several uploads arrive at the same moment.
    """
    table = table or _table
    today = today or datetime.now(timezone.utc).date().isoformat()
    whole = int(seconds) + 1  # round up to whole seconds
    try:
        table.update_item(
            Key={"recipeId": f"daily-audio#{today}"},
            UpdateExpression="ADD #s :sec",
            ConditionExpression="attribute_not_exists(#s) OR #s <= :room",
            ExpressionAttributeNames={"#s": "seconds"},
            ExpressionAttributeValues={":sec": whole, ":room": DAILY_AUDIO_SECONDS - whole},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def refuse(bucket, key, recipe_id, reason):
    """Don't transcribe this file: delete it (so it costs nothing) and say why."""
    print(f"{key} refused: {reason}")
    _s3.delete_object(Bucket=bucket, Key=key)
    set_status(recipe_id, "FAILED", failureReason=reason)


def set_status(recipe_id, status, **extra):
    """Update the recipe's status (plus any extra fields) in DynamoDB."""
    fields = {"status": status, **extra}
    _table.update_item(
        Key={"recipeId": recipe_id},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames={f"#{k}": k for k in fields},
        ExpressionAttributeValues={f":{k}": v for k, v in fields.items()},
    )
