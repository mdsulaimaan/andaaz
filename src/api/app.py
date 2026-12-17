"""HTTP API handlers for recipes.

Three Lambda functions share this file, each with its own handler and its
own (minimal) permissions in template.yaml:
  POST /recipes             -> create_recipe
  GET  /recipes/{id}        -> get_recipe
  GET  /recipes?ids=a,b,c   -> list_recipes

There is no sign-in. A recipe's ID is a random UUID that nobody can guess,
so the ID works like a private key: whoever has a recipe's link can open it,
and nobody can list everyone's recipes.
"""

import base64
import json
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

TABLE_NAME = os.environ.get("TABLE_NAME", "Recipes")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
REGION = os.environ.get("AWS_REGION", "ap-southeast-2")

DEFAULT_LANGUAGE = "ta-IN"
UPLOAD_URL_SECONDS = 15 * 60  # the upload link works for 15 minutes
AUDIO_URL_SECONDS = 60 * 60   # the playback link works for 1 hour
DAILY_LIMIT = 30              # at most 30 new recipes per day (UTC), to cap AWS costs
MAX_LIST_IDS = 50             # GET /recipes reads at most 50 IDs at once

# A recipe ID looks like 1b409c03-0999-40f9-a1ae-e7640ecae6b3.
UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

# File extension -> (MediaFormat for Transcribe, Content-Type for the upload).
# Transcribe has no "opus" format: .opus files are Ogg containers, so we say "ogg".
AUDIO_TYPES = {
    "webm": ("webm", "audio/webm"),
    "ogg": ("ogg", "audio/ogg"),
    "opus": ("ogg", "audio/ogg"),
    "m4a": ("m4a", "audio/mp4"),
    "mp3": ("mp3", "audio/mpeg"),
    "mp4": ("mp4", "audio/mp4"),
    "wav": ("wav", "audio/wav"),
    "flac": ("flac", "audio/flac"),
    "amr": ("amr", "audio/amr"),
}

# AWS clients are created once per Lambda container and reused.
# The S3 client uses the regional endpoint and SigV4 so presigned links
# work straight away, even for a brand-new bucket.
_dynamodb = boto3.resource("dynamodb", region_name=REGION)
_table = _dynamodb.Table(TABLE_NAME)
_s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4"),
)


# ---------- small helpers (no AWS calls, easy to unit test) ----------

def _json_number(value):
    """DynamoDB returns numbers as Decimal; turn them into int or float for JSON."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Can't turn {type(value).__name__} into JSON")


def response(status_code, body):
    """Build the reply API Gateway expects."""
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False, default=_json_number),
    }


def parse_body(event):
    """Return the JSON request body as a dict ({} if missing or invalid)."""
    raw = event.get("body") or "{}"
    # API Gateway base64-encodes the body when the request has no text
    # Content-Type (e.g. a plain `curl -d`), so decode it first.
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def get_extension(body):
    """Find the file type from "ext" (e.g. "m4a") or "fileName" (e.g. "amma.m4a")."""
    ext = body.get("ext") or ""
    if not ext and "." in (body.get("fileName") or ""):
        ext = body["fileName"].rsplit(".", 1)[1]
    return str(ext).lower().lstrip(".")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_recipe_id(value):
    """True only for a real recipe ID (so other table items, like the daily counter, stay hidden)."""
    return isinstance(value, str) and UUID_PATTERN.fullmatch(value) is not None


def ids_from_query(event):
    """'?ids=a,b,c' -> the valid recipe IDs, without repeats, at most MAX_LIST_IDS."""
    raw = (event.get("queryStringParameters") or {}).get("ids") or ""
    ids = []
    for part in raw.split(","):
        part = part.strip().lower()
        if is_recipe_id(part) and part not in ids:
            ids.append(part)
    return ids[:MAX_LIST_IDS]


def take_daily_slot(table=None, today=None):
    """Count one new recipe for today. False when today's limit is already used up.

    One counter item per day ("daily-count#2026-12-17") in the Recipes table.
    The condition makes DynamoDB refuse the +1 once the count reaches the limit,
    even when many requests arrive at the same moment.
    """
    table = table or _table
    today = today or datetime.now(timezone.utc).date().isoformat()
    try:
        table.update_item(
            Key={"recipeId": f"daily-count#{today}"},
            UpdateExpression="ADD #n :one",
            ConditionExpression="attribute_not_exists(#n) OR #n < :limit",
            ExpressionAttributeNames={"#n": "count"},
            ExpressionAttributeValues={":one": 1, ":limit": DAILY_LIMIT},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


# ---------- handlers ----------

def create_recipe(event, context):
    """POST /recipes  body: {"title": "...", "ext": "m4a", "language": "ta-IN"}"""
    body = parse_body(event)

    ext = get_extension(body)
    if ext not in AUDIO_TYPES:
        allowed = ", ".join(AUDIO_TYPES)
        return response(400, {"error": f"Unsupported file type '{ext}'. Use one of: {allowed}"})
    media_format, content_type = AUDIO_TYPES[ext]

    # Every new recipe starts paid AWS work (Transcribe, Translate, Bedrock),
    # so the whole app accepts only DAILY_LIMIT new recipes a day.
    if not take_daily_slot():
        return response(429, {"error": f"Today's limit of {DAILY_LIMIT} new recipes is used up. Please try again tomorrow."})

    recipe_id = str(uuid.uuid4())
    audio_key = f"audio/{recipe_id}.{ext}"

    # Save the recipe first, so the S3 trigger can find it after the upload.
    item = {
        "recipeId": recipe_id,
        "title": str(body.get("title") or "Untitled recipe"),
        "language": str(body.get("language") or DEFAULT_LANGUAGE),
        "status": "UPLOADING",
        "audioKey": audio_key,
        "mediaFormat": media_format,
        "createdAt": now_iso(),
    }
    _table.put_item(Item=item)

    # A short-lived link the browser can PUT the audio file to.
    upload_url = _s3.generate_presigned_url(
        "put_object",
        Params={"Bucket": BUCKET_NAME, "Key": audio_key, "ContentType": content_type},
        ExpiresIn=UPLOAD_URL_SECONDS,
    )

    return response(201, {
        "recipeId": recipe_id,
        "uploadUrl": upload_url,
        # The upload must send exactly this header, because it is part of the signature.
        "uploadHeaders": {"Content-Type": content_type},
        "item": item,
    })


def get_recipe(event, context):
    """GET /recipes/{id}"""
    recipe_id = (event.get("pathParameters") or {}).get("id")
    if not is_recipe_id(recipe_id):
        return response(404, {"error": "Recipe not found"})
    result = _table.get_item(Key={"recipeId": recipe_id})
    if "Item" not in result:
        return response(404, {"error": "Recipe not found"})
    item = result["Item"]

    # A short-lived link so the page can play the cook's original voice note.
    if item.get("audioKey") and item.get("status") != "UPLOADING":
        item["audioUrl"] = _s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": BUCKET_NAME, "Key": item["audioKey"]},
            ExpiresIn=AUDIO_URL_SECONDS,
        )
    return response(200, item)


def list_recipes(event, context, dynamodb=None):
    """GET /recipes?ids=a,b,c - a short summary of the recipes this browser knows.

    Only the IDs asked for are read (no table scan), so nobody can list
    other families' recipes. Transcripts are left out of the summary.
    """
    ids = ids_from_query(event)
    if not ids:
        return response(200, {"items": []})

    dynamodb = dynamodb or _dynamodb
    request = {TABLE_NAME: {
        "Keys": [{"recipeId": i} for i in ids],
        "ProjectionExpression": "recipeId, #t, #s, createdAt, #r.#t",
        "ExpressionAttributeNames": {"#t": "title", "#s": "status", "#r": "recipe"},
    }}
    items = []
    for _attempt in range(3):  # DynamoDB may hand back some keys to retry
        result = dynamodb.batch_get_item(RequestItems=request)
        items.extend(result.get("Responses", {}).get(TABLE_NAME, []))
        request = result.get("UnprocessedKeys") or {}
        if not request:
            break

    items.sort(key=lambda i: i.get("createdAt", ""), reverse=True)
    return response(200, {"items": items})
