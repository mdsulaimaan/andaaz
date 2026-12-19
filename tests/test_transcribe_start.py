"""Tests for TranscribeStart: what happens between an upload and Transcribe.

Fake S3, DynamoDB and Transcribe stand in for AWS, so nothing here reaches
the real account. The audio is a 2-second tone from tests/fixtures/audio.
"""

from pathlib import Path

from botocore.exceptions import ClientError

from helpers import load_lambda

start = load_lambda("transcribe_start")

ID = "1b409c03-0999-40f9-a1ae-e7640ecae6b3"
TONE = (Path(__file__).parent / "fixtures" / "audio" / "tone.ogg").read_bytes()


def condition_failed():
    return ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")


class FakeTable:
    """The recipe item, the daily listening counter, and the conditions on them."""

    def __init__(self, status="UPLOADING", seconds_used=0):
        self.recipe = {"recipeId": ID, "status": status, "language": "ta-IN"}
        self.seconds_used = seconds_used

    def get_item(self, Key):
        return {"Item": dict(self.recipe)} if Key["recipeId"] == ID else {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, **kwargs):
        values = ExpressionAttributeValues
        if Key["recipeId"].startswith("daily-audio#"):
            if self.seconds_used > values[":room"]:
                raise condition_failed()
            self.seconds_used += values[":sec"]
        elif "uploadClaimed" in UpdateExpression:
            if self.recipe["status"] != "UPLOADING" or "uploadClaimed" in self.recipe:
                raise condition_failed()
            self.recipe["uploadClaimed"] = True
        else:  # set_status
            for name in kwargs["ExpressionAttributeNames"].values():
                self.recipe[name] = values[f":{name}"]


class FakeS3:
    def __init__(self, files):
        self.files = dict(files)
        self.deleted = []

    def get_object(self, Bucket, Key):
        class Body:
            def __init__(self, data):
                self.data = data

            def read(self):
                return self.data
        return {"Body": Body(self.files[Key])}

    def put_object(self, Bucket, Key, Body):
        self.files[Key] = Body

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)
        self.files.pop(Key, None)


class FakeTranscribe:
    class exceptions:
        class ConflictException(Exception):
            pass

    def __init__(self):
        self.jobs = []

    def start_transcription_job(self, **kwargs):
        self.jobs.append(kwargs)


def upload(monkeypatch, data=TONE, size=None, table=None, name=f"{ID}.m4a"):
    table = table or FakeTable()
    key = f"audio/{name}"
    s3, transcribe = FakeS3({key: data}), FakeTranscribe()
    monkeypatch.setattr(start, "_table", table)
    monkeypatch.setattr(start, "_s3", s3)
    monkeypatch.setattr(start, "_transcribe", transcribe)
    event = {"Records": [{"s3": {"bucket": {"name": "b"},
                                 "object": {"key": key, "size": len(data) if size is None else size}}}]}
    start.handler(event, None)
    return table, s3, transcribe


def test_a_good_voice_note_is_measured_copied_and_transcribed(monkeypatch):
    table, s3, transcribe = upload(monkeypatch)
    job = transcribe.jobs[0]
    # Transcribe reads the measured copy, which no upload link can overwrite.
    assert job["Media"]["MediaFileUri"] == f"s3://b/checked/{ID}.m4a"
    assert s3.files[f"checked/{ID}.m4a"] == TONE
    assert f"audio/{ID}.m4a" in s3.deleted
    # The format comes from the bytes: this ".m4a" is really Ogg Opus.
    assert job["MediaFormat"] == "ogg"
    assert table.recipe["status"] == "TRANSCRIBING"
    assert table.recipe["audioKey"] == f"checked/{ID}.m4a"
    assert table.seconds_used == 3   # 2 s, rounded up


def test_big_upload_is_refused_before_it_is_read(monkeypatch):
    table, s3, transcribe = upload(monkeypatch, size=start.MAX_AUDIO_BYTES + 1)
    assert transcribe.jobs == []
    assert s3.deleted == [f"audio/{ID}.m4a"]
    assert table.recipe["status"] == "FAILED"


def test_unreadable_file_is_refused(monkeypatch):
    table, s3, transcribe = upload(monkeypatch, data=b"not audio at all")
    assert transcribe.jobs == []
    assert table.recipe["status"] == "FAILED"
    assert "couldn't read" in table.recipe["failureReason"]


def test_voice_note_over_15_minutes_is_refused(monkeypatch):
    monkeypatch.setattr(start, "audio_length", lambda data: (15 * 60 + 1, "ogg"))
    table, _s3, transcribe = upload(monkeypatch)
    assert transcribe.jobs == []
    assert "minutes long" in table.recipe["failureReason"]
    assert table.seconds_used == 0


def test_when_the_daily_listening_time_is_used_up_nothing_is_transcribed(monkeypatch):
    table = FakeTable(seconds_used=start.DAILY_AUDIO_SECONDS - 1)
    table, s3, transcribe = upload(monkeypatch, table=table)
    assert transcribe.jobs == []
    assert table.recipe["status"] == "FAILED"
    assert "used up" in table.recipe["failureReason"]
    assert s3.deleted == [f"audio/{ID}.m4a"]


def test_daily_listening_time_fills_up_exactly():
    table = FakeTable()
    taken = [start.take_audio_seconds(59.5, table, today="2026-12-19") for _ in range(31)]
    assert taken[:30] == [True] * 30   # 30 one-minute notes fit in 30 minutes
    assert taken[30] is False


def test_a_second_upload_to_the_same_recipe_is_ignored_and_deleted(monkeypatch):
    # e.g. a longer file sent to the same 15-minute upload link after the check
    table = FakeTable()
    upload(monkeypatch, table=table)
    table, s3, transcribe = upload(monkeypatch, table=table)
    assert transcribe.jobs == []
    assert s3.deleted == [f"audio/{ID}.m4a"]
    assert table.seconds_used == 3     # counted once


def test_upload_for_an_unknown_recipe_is_ignored(monkeypatch):
    _table, s3, transcribe = upload(monkeypatch, name="00000000-0000-4000-8000-000000000000.m4a")
    assert transcribe.jobs == []
    assert s3.deleted == []
