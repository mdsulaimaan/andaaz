"""Tests for the security fixes: no table scan, the daily limit, the 20 MB limit.

Fake tables and clients stand in for AWS, so nothing here reaches the real account.
"""

import json

from botocore.exceptions import ClientError

from helpers import load_lambda

api = load_lambda("api")
start = load_lambda("transcribe_start")

ID_A = "1b409c03-0999-40f9-a1ae-e7640ecae6b3"
ID_B = "63303522-cf76-45a3-8d02-657c041f58ae"


# ---------- GET /recipes only reads the IDs it is given ----------

class FakeDynamoDB:
    """Records batch_get_item calls and answers from a small dict."""

    def __init__(self, items):
        self.items = items
        self.calls = []

    def batch_get_item(self, RequestItems):
        self.calls.append(RequestItems)
        keys = RequestItems[api.TABLE_NAME]["Keys"]
        found = [self.items[k["recipeId"]] for k in keys if k["recipeId"] in self.items]
        return {"Responses": {api.TABLE_NAME: found}}

    def scan(self, **kwargs):  # must never be used again
        raise AssertionError("list_recipes must not scan the table")


def list_with(ids_param, items):
    fake = FakeDynamoDB(items)
    event = {"queryStringParameters": {"ids": ids_param} if ids_param is not None else None}
    reply = api.list_recipes(event, None, dynamodb=fake)
    return reply, fake


def test_list_without_ids_returns_nothing_and_reads_nothing():
    reply, fake = list_with(None, {})
    assert reply["statusCode"] == 200
    assert json.loads(reply["body"]) == {"items": []}
    assert fake.calls == []


def test_list_reads_only_the_ids_asked_for_newest_first():
    items = {
        ID_A: {"recipeId": ID_A, "title": "Old", "createdAt": "2026-12-16T10:00:00+00:00"},
        ID_B: {"recipeId": ID_B, "title": "New", "createdAt": "2026-12-17T10:00:00+00:00"},
    }
    reply, fake = list_with(f"{ID_A},{ID_B}", items)
    body = json.loads(reply["body"])
    assert [i["title"] for i in body["items"]] == ["New", "Old"]
    asked = [k["recipeId"] for k in fake.calls[0][api.TABLE_NAME]["Keys"]]
    assert asked == [ID_A, ID_B]


def test_list_leaves_out_transcripts():
    _reply, fake = list_with(ID_A, {})
    projection = fake.calls[0][api.TABLE_NAME]["ProjectionExpression"]
    assert "transcript" not in projection.lower()


def test_list_ignores_bad_and_repeated_ids():
    assert api.ids_from_query({"queryStringParameters": {
        "ids": f"{ID_A},{ID_A.upper()},daily-count#2026-12-17,../x,"}}) == [ID_A]


def test_list_reads_at_most_50_ids():
    many = ",".join(f"00000000-0000-4000-8000-{n:012d}" for n in range(80))
    assert len(api.ids_from_query({"queryStringParameters": {"ids": many}})) == api.MAX_LIST_IDS


def test_get_recipe_refuses_ids_that_are_not_recipe_ids():
    # The daily counter lives in the same table; it must never be readable.
    reply = api.get_recipe({"pathParameters": {"id": "daily-count#2026-12-17"}}, None)
    assert reply["statusCode"] == 404


# ---------- the daily limit of new recipes ----------

class FakeCounterTable:
    """Behaves like DynamoDB's conditional ADD on one counter per day."""

    def __init__(self):
        self.counts = {}

    def update_item(self, Key, ConditionExpression, ExpressionAttributeValues, **kwargs):
        key = Key["recipeId"]
        count = self.counts.get(key)
        if count is not None and count >= ExpressionAttributeValues[":limit"]:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.counts[key] = (count or 0) + ExpressionAttributeValues[":one"]


def test_daily_limit_allows_30_then_refuses():
    table = FakeCounterTable()
    results = [api.take_daily_slot(table, today="2026-12-17") for _ in range(31)]
    assert results[:30] == [True] * 30
    assert results[30] is False


def test_daily_limit_starts_again_the_next_day():
    table = FakeCounterTable()
    for _ in range(30):
        api.take_daily_slot(table, today="2026-12-17")
    assert api.take_daily_slot(table, today="2026-12-18") is True


def test_create_recipe_answers_429_when_the_limit_is_used_up(monkeypatch):
    monkeypatch.setattr(api, "take_daily_slot", lambda: False)
    reply = api.create_recipe({"body": json.dumps({"ext": "m4a"})}, None)
    assert reply["statusCode"] == 429
    assert "limit" in json.loads(reply["body"])["error"]


def test_other_dynamodb_errors_are_not_hidden():
    class BrokenTable:
        def update_item(self, **kwargs):
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")
    try:
        api.take_daily_slot(BrokenTable(), today="2026-12-17")
    except ClientError:
        return
    raise AssertionError("expected the error to be raised")


# ---------- the 20 MB limit before Transcribe ----------

class FakeStartTable:
    def __init__(self):
        self.updates = []

    def get_item(self, Key):
        return {"Item": {"recipeId": Key["recipeId"], "mediaFormat": "m4a", "language": "ta-IN"}}

    def update_item(self, **kwargs):
        self.updates.append(kwargs["ExpressionAttributeValues"])


class FakeTranscribe:
    class exceptions:
        class ConflictException(Exception):
            pass

    def __init__(self):
        self.jobs = []

    def start_transcription_job(self, **kwargs):
        self.jobs.append(kwargs["TranscriptionJobName"])


class FakeS3:
    def __init__(self):
        self.deleted = []

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)


def run_upload(monkeypatch, size):
    table, transcribe, s3 = FakeStartTable(), FakeTranscribe(), FakeS3()
    monkeypatch.setattr(start, "_table", table)
    monkeypatch.setattr(start, "_transcribe", transcribe)
    monkeypatch.setattr(start, "_s3", s3)
    event = {"Records": [{"s3": {"bucket": {"name": "b"},
                                 "object": {"key": f"audio/{ID_A}.m4a", "size": size}}}]}
    start.handler(event, None)
    return table, transcribe, s3


def test_big_upload_is_refused_before_transcribe(monkeypatch):
    table, transcribe, s3 = run_upload(monkeypatch, start.MAX_AUDIO_BYTES + 1)
    assert transcribe.jobs == []
    assert s3.deleted == [f"audio/{ID_A}.m4a"]
    assert table.updates[-1][":status"] == "FAILED"


def test_upload_of_exactly_20_mb_is_transcribed(monkeypatch):
    table, transcribe, s3 = run_upload(monkeypatch, start.MAX_AUDIO_BYTES)
    assert transcribe.jobs == [ID_A]
    assert s3.deleted == []
    assert table.updates[-1][":status"] == "TRANSCRIBING"
