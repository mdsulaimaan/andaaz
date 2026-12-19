"""How long is a voice note? Read from the file itself, before paying Transcribe.

Amazon Transcribe charges per minute of audio, and a small file can hold hours
of audio (a quiet, low-bitrate recording). So the file size alone can't cap
the cost: we work out the real length first.

Each reader counts the audio the way a player decodes it (Opus packets,
MP3 frames, AAC frames, PCM bytes, AMR frames), not from a "length" field in
the file's header, which anyone could set to a small number.

The format is found from the file's first bytes, not its name, because
saved voice notes often have the wrong extension (a WhatsApp note named
".m4a" is really Ogg Opus).

audio_length(data) -> (seconds, media_format) or None when the file can't be read.
media_format is the name Amazon Transcribe expects: webm, ogg, mp4, mp3, wav or amr.
"""

import struct


def audio_length(data):
    """Return (seconds, Transcribe media format), or None for an unreadable file."""
    try:
        if data.startswith(b"OggS"):
            return _with_format(_ogg_seconds(data), "ogg")
        if data.startswith(b"\x1a\x45\xdf\xa3"):
            return _with_format(_webm_seconds(data), "webm")
        if data[4:8] == b"ftyp":
            return _with_format(_mp4_seconds(data), "mp4")
        if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            return _with_format(_wav_seconds(data), "wav")
        if data.startswith(b"#!AMR"):
            return _with_format(_amr_seconds(data), "amr")
        if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
            return _with_format(_mp3_seconds(data), "mp3")
    except (IndexError, ValueError, struct.error):
        return None  # a broken or hand-made file: refuse it
    return None


def _with_format(seconds, media_format):
    if seconds is None or seconds <= 0:
        return None
    return round(seconds, 2), media_format


# ---------- Opus (inside Ogg and WebM) ----------

def opus_packet_seconds(packet):
    """Length of one Opus packet, from its first byte (RFC 6716, section 3.1)."""
    if not packet:
        return 0.0
    toc = packet[0]
    config = toc >> 3
    if config < 12:                       # SILK modes
        frame_ms = (10, 20, 40, 60)[config % 4]
    elif config < 16:                     # hybrid modes
        frame_ms = (10, 20)[config % 2]
    else:                                 # CELT modes
        frame_ms = (2.5, 5, 10, 20)[config % 4]
    code = toc & 3
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        frames = packet[1] & 0x3F         # code 3: the count is in the second byte
    return frames * frame_ms / 1000


# ---------- Ogg (WhatsApp notes, Firefox recordings) ----------

def _ogg_packets(data):
    """Yield every packet of the Ogg file, joined back from its page segments."""
    pos, packet = 0, b""
    while pos + 27 <= len(data):
        if data[pos:pos + 4] != b"OggS":
            raise ValueError("lost the Ogg page sync")
        segments = data[pos + 26]
        lacing = data[pos + 27:pos + 27 + segments]
        pos += 27 + segments
        for size in lacing:
            packet += data[pos:pos + size]
            pos += size
            if size < 255:                # a packet ends on a segment shorter than 255
                yield packet
                packet = b""


def _ogg_seconds(data):
    packets = _ogg_packets(data)
    head = next(packets, b"")
    if not head.startswith(b"OpusHead"):
        return None                       # only Opus in Ogg is accepted
    next(packets, None)                   # OpusTags
    return sum(opus_packet_seconds(p) for p in packets)


# ---------- WebM (Chrome and Firefox recordings) ----------

# WebM elements we step inside instead of skipping.
_WEBM_CONTAINERS = {
    0x18538067,  # Segment
    0x1F43B675,  # Cluster
    0xA0,        # BlockGroup
    0x1654AE6B,  # Tracks
    0xAE,        # TrackEntry
}
_SIMPLE_BLOCK, _BLOCK = 0xA3, 0xA1
_TRACK_NUMBER, _CODEC_ID = 0xD7, 0x86


def _vint(data, pos, keep_marker):
    """Read an EBML variable-length number. Returns (value, length, all_ones)."""
    first = data[pos]
    length = 1
    while length <= 8 and not first & (0x80 >> (length - 1)):
        length += 1
    if length > 8:
        raise ValueError("bad EBML number")
    value = first if keep_marker else first & (0xFF >> length)
    for byte in data[pos + 1:pos + length]:
        value = (value << 8) | byte
    all_ones = value == (1 << (7 * length)) - 1 and not keep_marker
    return value, length, all_ones


def _webm_seconds(data):
    pos, opus_track, entry = 0, None, {}
    total = 0.0
    while pos < len(data):
        element, id_len, _ = _vint(data, pos, keep_marker=True)
        size, size_len, unknown_size = _vint(data, pos + id_len, keep_marker=False)
        start = pos + id_len + size_len
        if element in _WEBM_CONTAINERS:
            if element == 0xAE:
                entry = {}
            pos = start                   # step inside (works for "unknown size" too)
            continue
        if unknown_size:
            return None                   # can't skip an element with no size
        end = min(start + size, len(data))
        body = data[start:end]
        if element == _TRACK_NUMBER:
            entry["number"] = int.from_bytes(body, "big")
        elif element == _CODEC_ID:
            entry["codec"] = body.rstrip(b"\0")
        if entry.get("codec") == b"A_OPUS" and "number" in entry:
            opus_track = entry["number"]
        if element in (_SIMPLE_BLOCK, _BLOCK):
            track, track_len, _ = _vint(body, 0, keep_marker=False)
            if track == opus_track:
                flags = body[track_len + 2]
                frames = body[track_len + 3:]
                if flags & 0x06:
                    # Several packets laced into one block (browsers don't do
                    # this): count each as the longest an Opus packet can be.
                    total += (frames[0] + 1) * 0.12
                else:
                    total += opus_packet_seconds(frames)
        pos = end
    return total if opus_track is not None else None


# ---------- MP4 / M4A (iPhone voice memos, Safari recordings) ----------

_MP4_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}
_AAC_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050,
              16000, 12000, 11025, 8000, 7350)


def _mp4_boxes(data, start, end):
    """Yield (type, body_start, body_end) for the boxes between start and end."""
    pos = start
    while pos + 8 <= end:
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            raise ValueError("bad MP4 box")
        yield kind, pos + header, min(pos + size, end)
        pos += size


def _descriptor(data, pos):
    """Read one MPEG-4 descriptor header: (tag, body_start, body_length)."""
    tag = data[pos]
    pos += 1
    length = 0
    for _ in range(4):
        byte = data[pos]
        pos += 1
        length = (length << 7) | (byte & 0x7F)
        if not byte & 0x80:
            break
    return tag, pos, length


def _aac_core_rate(entry):
    """The AAC sample rate the decoder really uses (from the esds box)."""
    at = entry.find(b"esds")
    if at < 4:
        return None
    pos = at + 4 + 4                       # skip "esds" and its version/flags
    tag, pos, _ = _descriptor(entry, pos)  # ES_Descriptor
    if tag != 0x03:
        return None
    flags = entry[pos + 2]
    pos += 3
    if flags & 0x80:
        pos += 2                           # dependsOn_ES_ID
    if flags & 0x40:
        pos += 1 + entry[pos]              # URL
    if flags & 0x20:
        pos += 2                           # OCR_ES_ID
    tag, pos, _ = _descriptor(entry, pos)  # DecoderConfigDescriptor
    if tag != 0x04:
        return None
    pos += 13
    tag, pos, _ = _descriptor(entry, pos)  # DecoderSpecificInfo = AudioSpecificConfig
    if tag != 0x05:
        return None
    bits = int.from_bytes(entry[pos:pos + 5], "big")
    index = (bits >> 31) & 0x0F            # after the 5-bit object type
    if index == 0x0F:
        return (bits >> 7) & 0xFFFFFF      # an explicit 24-bit rate
    return _AAC_RATES[index] if index < len(_AAC_RATES) else None


def _mp4_seconds(data):
    total = None

    def walk(start, end, track):
        nonlocal total
        for kind, body, stop in _mp4_boxes(data, start, end):
            if kind == b"trak":
                track = {}
            if kind in _MP4_CONTAINERS:
                walk(body, stop, track)
                if kind == b"trak" and track.get("sound"):
                    if "frames" not in track or not track.get("rate"):
                        raise ValueError("sound track without AAC frames")
                    # Every AAC frame decodes to 1024 samples at the core rate.
                    seconds = track["frames"] * 1024 / track["rate"]
                    total = (total or 0) + seconds
            elif kind == b"hdlr":
                track["sound"] = data[body + 8:body + 12] == b"soun"
            elif kind == b"stsd" and track.get("sound"):  # hdlr comes before stbl
                entry = data[body + 8:stop]
                if entry[4:8] != b"mp4a":
                    raise ValueError("only AAC audio in MP4 is accepted")
                track["rate"] = _aac_core_rate(entry)
            elif kind == b"stsz":
                track["frames"] = struct.unpack(">I", data[body + 8:body + 12])[0]

    walk(0, len(data), {})
    return total


# ---------- MP3 ----------

_MP3_BITRATES = {  # kbps, by (MPEG-1?, layer)
    (True, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 3): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def _mp3_seconds(data):
    pos = 0
    if data.startswith(b"ID3"):            # skip the ID3v2 tag (its size is "syncsafe")
        size = 0
        for byte in data[6:10]:
            size = (size << 7) | (byte & 0x7F)
        pos = 10 + size
    total, frames = 0.0, 0
    while pos + 4 <= len(data):
        b1, b2, b3 = data[pos + 1], data[pos + 2], data[pos + 3]
        version, layer_bits = (b1 >> 3) & 3, (b1 >> 1) & 3
        bitrate_index, rate_index = b2 >> 4, (b2 >> 2) & 3
        if (data[pos] != 0xFF or b1 & 0xE0 != 0xE0 or version == 1 or layer_bits == 0
                or bitrate_index in (0, 15) or rate_index == 3):
            pos += 1                       # not a frame start: look further on
            continue
        layer = 4 - layer_bits
        mpeg1 = version == 3
        bitrate = _MP3_BITRATES[(mpeg1, layer)][bitrate_index] * 1000
        rate = _MP3_RATES[version][rate_index]
        padding = (b2 >> 1) & 1
        if layer == 1:
            samples, length = 384, (12 * bitrate // rate + padding) * 4
        else:
            samples = 1152 if (layer == 2 or mpeg1) else 576
            length = samples // 8 * bitrate // rate + padding
        total += samples / rate
        frames += 1
        pos += length
    return total if frames else None


# ---------- WAV ----------

def _wav_seconds(data):
    pos, rate, block_align = 12, None, None
    while pos + 8 <= len(data):
        kind, size = struct.unpack("<4sI", data[pos:pos + 8])
        body = pos + 8
        if kind == b"fmt ":
            fmt, _channels, rate = struct.unpack("<HHI", data[body:body + 8])
            block_align = struct.unpack("<H", data[body + 12:body + 14])[0]
            if fmt not in (1, 3, 0xFFFE) or not rate or not block_align:
                return None                # only plain PCM audio is accepted
        elif kind == b"data":
            if rate is None:
                return None
            # Trust the bytes really there, not the size the header claims.
            audio_bytes = min(size, len(data) - body)
            return audio_bytes / block_align / rate
        pos = body + size + (size & 1)
    return None


# ---------- AMR (older phone recorders) ----------

# Bytes after the 1-byte header, by frame type. None = not allowed.
_AMR_NB = (12, 13, 15, 17, 19, 20, 26, 31, 5, None, None, None, None, None, None, 0)
_AMR_WB = (17, 23, 32, 36, 40, 46, 50, 58, 60, 5, None, None, None, None, 0, 0)


def _amr_seconds(data):
    if data.startswith(b"#!AMR-WB\n"):
        pos, sizes = 9, _AMR_WB
    elif data.startswith(b"#!AMR\n"):
        pos, sizes = 6, _AMR_NB
    else:
        return None
    frames = 0
    while pos < len(data):
        size = sizes[(data[pos] >> 3) & 0x0F]
        if size is None:
            return None
        pos += 1 + size
        frames += 1
    return frames * 0.02                   # every AMR frame is 20 ms
