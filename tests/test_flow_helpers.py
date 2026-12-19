"""Unit tests for the upload/transcribe helpers (no AWS calls)."""

import base64
import json

from helpers import load_lambda

api = load_lambda("api")
start = load_lambda("transcribe_start")
process = load_lambda("process")


def test_all_requested_file_types_are_accepted():
    for ext in ["webm", "ogg", "opus", "m4a", "mp3", "mp4", "wav", "amr"]:
        assert ext in api.AUDIO_TYPES


def test_flac_is_not_accepted():
    # Its length can't be checked safely before paying Transcribe.
    assert "flac" not in api.AUDIO_TYPES


def test_opus_is_sent_to_transcribe_as_ogg():
    media_format, _content_type = api.AUDIO_TYPES["opus"]
    assert media_format == "ogg"


def test_extension_from_ext_or_file_name():
    assert api.get_extension({"ext": "M4A"}) == "m4a"
    assert api.get_extension({"ext": ".opus"}) == "opus"
    assert api.get_extension({"fileName": "WhatsApp Audio.opus"}) == "opus"
    assert api.get_extension({}) == ""


def test_unsupported_type_is_rejected_before_any_aws_call():
    reply = api.create_recipe({"body": json.dumps({"ext": "exe"})}, None)
    assert reply["statusCode"] == 400


def test_base64_encoded_body_is_decoded():
    encoded = base64.b64encode(b'{"ext": "exe"}').decode()
    assert api.parse_body({"body": encoded, "isBase64Encoded": True}) == {"ext": "exe"}


def test_bad_json_body_becomes_empty_dict():
    assert api.parse_body({"body": "not json"}) == {}


def test_recipe_id_from_s3_key():
    assert start.recipe_id_from_key("audio/1234-abcd.m4a") == "1234-abcd"


def test_transcript_text_from_transcribe_output():
    sample = {"results": {"transcripts": [{"transcript": "  ஒரு கப் அரிசி  "}]}}
    assert process.transcript_text(sample) == "ஒரு கப் அரிசி"
    assert process.transcript_text({}) == ""
