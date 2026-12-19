"""Tests for audio_length.py: how long a voice note really is.

The tone files in tests/fixtures/audio are 2-second sine waves made with
ffmpeg (no real voices). The other files are built byte by byte here,
including hand-made files that lie about their length.
"""

import struct
from pathlib import Path

import pytest

from helpers import add_to_path

add_to_path("transcribe_start")
from audio_length import audio_length, opus_packet_seconds  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "audio"


@pytest.mark.parametrize("name, media_format", [
    ("tone.webm", "webm"),   # Chrome / Firefox recordings
    ("tone.ogg", "ogg"),     # WhatsApp voice notes
    ("tone.m4a", "mp4"),     # iPhone voice memos, Safari recordings
    ("tone.mp3", "mp3"),
])
def test_real_files_measure_about_two_seconds(name, media_format):
    seconds, found = audio_length((FIXTURES / name).read_bytes())
    assert found == media_format
    assert 1.9 <= seconds <= 2.2   # encoders add a few milliseconds


def test_format_comes_from_the_bytes_not_the_name():
    # A WhatsApp note saved as ".m4a" is really Ogg Opus.
    assert audio_length((FIXTURES / "tone.ogg").read_bytes())[1] == "ogg"


def wav(seconds, rate=8000, claimed_bytes=None):
    """A mono 16-bit PCM WAV file of silence."""
    audio = b"\0\0" * int(rate * seconds)
    size = len(audio) if claimed_bytes is None else claimed_bytes
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    return (b"RIFF" + struct.pack("<I", 36 + len(audio)) + b"WAVE"
            + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", size) + audio)


def test_wav_length():
    assert audio_length(wav(3)) == (3.0, "wav")


def test_wav_that_claims_more_audio_than_it_has_is_measured_by_its_bytes():
    assert audio_length(wav(3, claimed_bytes=0xFFFFFFF0)) == (3.0, "wav")


def test_compressed_wav_is_refused():
    data = bytearray(wav(1))
    data[20:22] = struct.pack("<H", 2)  # format 2 = ADPCM, not plain PCM
    assert audio_length(bytes(data)) is None


def amr(frames, wide=False):
    if wide:
        return b"#!AMR-WB\n" + (bytes([8 << 3]) + b"\0" * 60) * frames  # 23.85 kbps frames
    return b"#!AMR\n" + (bytes([7 << 3]) + b"\0" * 31) * frames          # 12.2 kbps frames


def test_amr_counts_20_ms_frames():
    assert audio_length(amr(150)) == (3.0, "amr")
    assert audio_length(amr(50, wide=True)) == (1.0, "amr")


def test_amr_with_a_reserved_frame_type_is_refused():
    assert audio_length(b"#!AMR\n" + bytes([10 << 3]) + b"\0" * 20) is None


def test_opus_packet_lengths():
    assert opus_packet_seconds(bytes([16 << 3 | 3])[:1] + b"\x00") == 0       # code 3, 0 frames
    assert opus_packet_seconds(bytes([31 << 3])) == 0.02                      # one 20 ms CELT frame
    assert opus_packet_seconds(bytes([1 << 3 | 1])) == 0.04                   # two 20 ms SILK frames
    assert opus_packet_seconds(bytes([3 << 3 | 3, 2])) == 0.12                # two 60 ms frames


def ogg_page(packets, granule, sequence):
    """One Ogg page holding whole packets (each under 255 bytes)."""
    lacing = bytes(len(p) for p in packets)
    header = (b"OggS" + b"\0\0" + struct.pack("<qII", granule, 1, sequence)
              + b"\0\0\0\0" + bytes([len(lacing)]))
    return header + lacing + b"".join(packets)


def test_ogg_that_claims_a_short_length_is_measured_by_its_packets():
    head = b"OpusHead" + b"\x01\x01" + b"\0" * 9
    tags = b"OpusTags" + b"\0" * 8
    sixty_ms = bytes([3 << 3]) + b"\0" * 3             # one 60 ms SILK packet
    data = ogg_page([head], 0, 0) + ogg_page([tags], 0, 1)
    for n in range(10):  # 10 pages x 50 packets x 60 ms = 30 s of audio
        data += ogg_page([sixty_ms] * 50, granule=48, sequence=2 + n)  # header says 1 ms
    assert audio_length(data) == (30.0, "ogg")


def test_mp4_length_comes_from_its_frames_not_its_header():
    data = bytearray((FIXTURES / "tone.m4a").read_bytes())
    at = data.find(b"mdhd") + 4
    assert data[at] == 0                                # a version-0 header
    duration_at = at + 4 + 8 + 4                        # after flags, times, timescale
    data[duration_at:duration_at + 4] = b"\0\0\0\1"     # header now claims ~0 s
    assert 1.9 <= audio_length(bytes(data))[0] <= 2.2


@pytest.mark.parametrize("data", [
    b"",
    b"hello, not audio",
    b"fLaC" + b"\0" * 100,                 # FLAC isn't accepted
    b"OggS" + b"\0" * 23,                  # a broken Ogg page
    b"\x1a\x45\xdf\xa3\x01",               # a broken WebM header
    b"\0\0\0\x08ftyp" + b"\xff" * 20,      # a broken MP4
])
def test_unreadable_files_are_refused(data):
    assert audio_length(data) is None
