"""Pictures of a video from the key frames stored in it.

A key frame is stored whole, so it can be drawn without the frames before it. OpenCV only
takes the packets out of the file (its raw mode, which decodes nothing). HEVC key frames are
drawn by the decoder of the computer, through heicreader, never by OpenCV. H.264 key frames
are drawn by OpenCV, each one from its own small stream in memory.
"""

from __future__ import annotations

import bisect
import io
import math
import mmap
import os
import struct
from pathlib import Path

import cv2
import heicreader
import numpy as np
from PIL import Image

from . import imaging

# pylint: disable=no-member
HEVC = {b"hvc1", b"hev1", b"hevc", b"HEVC", b"dvh1", b"dvhe", b"H265", b"h265", b"HVC1", b"HEV1"}
H264 = {b"avc1", b"avc3", b"h264", b"H264", b"X264", b"x264", b"AVC1", b"davc", b"VSSH"}
_RAW = [cv2.CAP_PROP_FORMAT, -1]
KEEP = 64 << 20         # bytes of key frames held while a file is read; a long one is read again


# ---- the packets -------------------------------------------------------

def _split(p: bytes) -> list[bytes]:
    """The units (NAL units) of a packet."""
    if p[:3] != b"\0\0\1" and p[:4] != b"\0\0\0\1":       # lengths, not marks
        return _sized(p, 0, None, 4)[0]
    marks, i = [], 0
    while (j := p.find(b"\0\0\1", i)) >= 0:
        marks.append(j)
        i = j + 3
    return [p[j + 3:marks[k + 1]].rstrip(b"\0") if k + 1 < len(marks) else p[j + 3:]
            for k, j in enumerate(marks)]


def _sized(p: bytes, i: int, count: int | None, width: int) -> tuple[list[bytes], int]:
    """``count`` units (all when None) that each follow their size, and where they end."""
    out: list[bytes] = []
    while i + width <= len(p) and (count is None or len(out) < count):
        size = int.from_bytes(p[i:i + width], "big")
        out.append(p[i + width:i + width + size])
        i += width + size
    return out, i


def _setup(p: bytes, hevc: bool) -> list[bytes]:
    """The units of the decoder settings a file holds: the boxes avcC and hvcC of an MP4,
    or plain units."""
    if p[:1] != b"\1" or len(p) < 7:
        return _split(p)
    out: list[bytes] = []
    if hevc:
        i = 23
        for _ in range(p[22] if len(p) > 22 else 0):
            got, i = _sized(p, i + 3, int.from_bytes(p[i + 1:i + 3], "big"), 2)
            out += got
        return out
    # the reserved bits before the count are not checked: some writers leave them 0
    out, i = _sized(p, 6, p[5] & 31, 2)
    if i < len(p):
        out += _sized(p, i + 1, p[i], 2)[0]
    return out


class _Bits:
    def __init__(self, b: bytes):
        self.v, self.n, self.p = int.from_bytes(b, "big"), len(b) * 8, 0

    def u(self, n: int) -> int:
        self.p += n
        if self.p > self.n:
            raise ValueError("the settings end early")
        return self.v >> (self.n - self.p) & ((1 << n) - 1)

    def ue(self) -> int:
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 32:
                raise ValueError("bad number in the settings")
        return (1 << zeros) - 1 + (self.u(zeros) if zeros else 0)


# ---- one HEVC key frame as a HEIC ---------------------------------------

def _hevc_units(units: list[bytes]) -> list[bytes]:
    # only the picture itself, not a layer for its transparency or depth
    return [x for x in units if len(x) > 2 and not x[0] & 1 and x[1] >> 3 == 0]


def _setting(x: bytes):
    """What a setting is: its kind and its number, as a file can hold several of a kind."""
    kind = x[0] >> 1 & 63
    try:
        return kind, x[2] >> 4 if kind == 32 else _sps(x)[0] if kind == 33 else _Bits(x[2:12]).ue()
    except ValueError:
        return kind, 0


def _is_setting(x: bytes) -> bool:
    return 32 <= (x[0] >> 1 & 63) <= 34


def _sps(x: bytes):
    b = _Bits(x.replace(b"\0\0\3", b"\0\0")[2:])
    raw = x.replace(b"\0\0\3", b"\0\0")
    b.u(4)
    layers = b.u(3)
    b.u(1)
    profile = raw[3:15]
    b.u(96)
    subs = [(b.u(1), b.u(1)) for _ in range(layers)]
    if layers:
        b.u(2 * (8 - layers))
    for a, c in subs:
        b.u(88 * a + 8 * c)
    number, chroma = b.ue(), b.ue()
    if chroma == 3:
        b.u(1)
    w, h = b.ue(), b.ue()
    crop = [b.ue() for _ in range(4)] if b.u(1) else [0] * 4
    luma, colour = b.ue(), b.ue()
    sx, sy = {1: (2, 2), 2: (2, 1)}.get(chroma, (1, 1))
    return number, profile, chroma, luma, colour, w - sx * (crop[0] + crop[1]), h - sy * (crop[2] + crop[3])


def _sps_of(settings: dict, picture: bytes) -> bytes:
    """The sequence settings a key picture uses: it names its picture settings (PPS), and
    those name them."""
    b = _Bits(picture[2:12])
    b.u(2)
    b = _Bits(settings[34, b.ue()][2:12])
    b.ue()
    return settings[33, b.ue()]


def _box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def _full(kind: bytes, body: bytes, version: int = 0) -> bytes:
    return _box(kind, bytes([version, 0, 0, 0]) + body)


def _heic(settings: dict, units: list[bytes]) -> bytes:
    _, profile, chroma, luma, colour, w, h = _sps(_sps_of(settings, units[0]))
    data = b"".join(struct.pack(">I", len(x)) + x for x in units)
    hvcc = (b"\1" + profile + bytes([0xF0, 0, 0xFC, 0xFC | chroma, 0xF8 | luma, 0xF8 | colour,
                                     0, 0, 0x0F, 3]))
    for kind in (32, 33, 34):
        group = [x for k, x in settings.items() if k[0] == kind]
        hvcc += bytes([0x80 | kind]) + struct.pack(">H", len(group))
        hvcc += b"".join(struct.pack(">H", len(x)) + x for x in group)
    # the size after the picture's own cropping: decoders apply that themselves
    props = _box(b"iprp", _box(b"ipco", _box(b"hvcC", hvcc)
                               + _full(b"ispe", struct.pack(">II", w, h)))
                 + _full(b"ipma", struct.pack(">IHBBB", 1, 1, 2, 0x81, 2)))

    def meta(at: int) -> bytes:
        return _full(b"meta", _full(b"hdlr", b"\0" * 4 + b"pict" + b"\0" * 13)
                     + _full(b"pitm", struct.pack(">H", 1))
                     + _full(b"iloc", struct.pack(">BBHHHHII", 0x44, 0, 1, 1, 0, 1, at, len(data)))
                     + _full(b"iinf", struct.pack(">H", 1)
                             + _full(b"infe", struct.pack(">HH", 1, 0) + b"hvc1\0", 2)) + props)

    head = _box(b"ftyp", b"heic\0\0\0\0mif1heic")
    return head + meta(len(head) + len(meta(0)) + 8) + _box(b"mdat", data)


# ---- the boxes of an MP4 or MOV --------------------------------------------

_FIRST = {b"ftyp", b"styp", b"moov", b"moof", b"mdat", b"sidx", b"wide", b"free", b"skip",
          b"uuid", b"pnot"}


def _boxes(b: bytes) -> list[tuple[bytes, bytes]]:
    """The boxes in ``b``, in order: (kind, content)."""
    out, i = [], 0
    while i + 8 <= len(b):
        size, kind = struct.unpack(">I4s", b[i:i + 8])
        if size < 8:
            break
        out.append((kind, b[i + 8:i + size]))
        i += size
    return out


def _index(path: str) -> tuple[bytes, bool]:
    """The index (moov) of an MP4/MOV, and whether the file ends before a box does.
    (b"", False) for other kinds."""
    moov, _place, cut = _find_index(path)
    return moov, cut


def _find_index(path: str) -> tuple[bytes, int, bool]:
    """``_index``, with the place in the file where the index starts."""
    moov, place, cut = b"", 0, False
    try:
        with open(path, "rb") as fh:
            end, at = os.path.getsize(path), 0
            while at + 8 <= end:
                fh.seek(at)
                head = fh.read(16)
                size, kind = struct.unpack(">I4s", head[:8])
                skip = 8
                if at == 0 and kind not in _FIRST:
                    return b"", 0, False
                if size == 1:
                    size, skip = struct.unpack(">Q", head[8:16])[0], 16
                if size == 0:
                    size = end - at
                if size < skip:
                    break
                if kind == b"moov":
                    place = at + skip
                    fh.seek(place)
                    moov = fh.read(min(size - skip, 64 << 20))
                at += size
                cut = at > end and kind.isalnum()
    except (OSError, struct.error):
        pass
    return moov, place, cut


def _position(moov: bytes) -> tuple[int, Image.Transpose | None]:
    """How many degrees to turn the pictures, and the mirroring after that, from the header
    of the first video track (tkhd). The raw mode does not say the turn for every file, and
    OpenCV leaves the mirroring out."""
    try:
        for kind, track in _boxes(moov):
            parts = dict(_boxes(track)) if kind == b"trak" else {}
            if dict(_boxes(parts.get(b"mdia", b""))).get(b"hdlr", b"")[8:12] != b"vide":
                continue
            head = parts[b"tkhd"]
            q = 52 if head[0] else 40
            a, b, _, c, d = struct.unpack(">5i", head[q:q + 20])
            turn = round(math.degrees(math.atan2(b, a))) % 360
            flip = None
            if a * d < b * c:
                flip = (Image.Transpose.FLIP_TOP_BOTTOM if turn in (0, 180) else
                        Image.Transpose.FLIP_LEFT_RIGHT)
            # a slanted picture is left as it is stored, as OpenCV does
            return (turn, flip) if turn % 90 == 0 else (0, None)
    except (struct.error, IndexError, KeyError):
        pass
    return 0, None


def _joined(moov: bytes) -> tuple[list[bytes], list[int], list[int]] | None:
    """For a track joined from videos with different decoder settings, as an app does without
    encoding them again: the settings (hvcC), where each chunk of the track starts in the
    file, and which settings it uses. None for a track with one description."""
    i = 0
    while (i := moov.find(b"stsd", i)) >= 0:
        entries = _boxes(moov[i + 12:i - 4 + int.from_bytes(moov[max(i - 4, 0):i], "big")])
        if len(entries) > 1 and entries[0][0] in HEVC | H264:
            break
        i += 4
    else:
        return None
    settings = [dict(_boxes(body[78:])).get(b"hvcC", b"") for _kind, body in entries]
    table = dict(_boxes(moov[moov.rfind(b"stbl", 0, i) + 4:]))
    wide = b"co64" in table
    offsets = table.get(b"co64" if wide else b"stco", b"")[8:]
    width = 8 if wide else 4
    offsets = [int.from_bytes(offsets[k:k + width], "big") for k in range(0, len(offsets), width)]
    runs = table.get(b"stsc", b"")[8:]
    runs = list(struct.iter_unpack(">III", runs[:len(runs) // 12 * 12]))
    uses = [0] * len(offsets)
    for first, _samples, number in runs:
        uses[first - 1:] = [number - 1] * len(uses[first - 1:])
    return settings, offsets, uses


def _own_settings(path: str, joined: tuple, packets: dict[int, bytes]) -> dict[int, bytes]:
    """The settings of each of these key frames. The packets do not say which chunk they are
    of, so the picture is looked up in the file."""
    settings, offsets, uses = joined
    order = sorted(range(len(offsets)), key=offsets.__getitem__)
    starts = [offsets[k] for k in order]
    out, at = {}, 0
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for i, packet in packets.items():
            unit = next((x for x in _hevc_units(_split(packet)) if x[0] >> 1 & 63 < 32), b"")
            found = data.find(unit, at) if unit else -1
            if found < 0:
                continue
            at = found
            k = bisect.bisect_right(starts, at) - 1
            if k >= 0 and uses[order[k]] < len(settings):
                out[i] = settings[uses[order[k]]]
    return out


# ---- a first HEVC track that OpenCV passes over ------------------------------

class _Hiding(io.BufferedIOBase):
    """The file with a few bytes read differently, ``{place: bytes}``. Nothing is written."""

    def __init__(self, path: str, shown: dict[int, bytes]):
        super().__init__()
        self.path, self.places = path, sorted(shown)
        self._fh, self._shown = open(path, "rb"), shown    # pylint: disable=consider-using-with

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        return self._fh.seek(offset, whence)

    def tell(self):
        return self._fh.tell()

    def read(self, size=-1):
        at, data = self._fh.tell(), self._fh.read(size)
        for place, new in self._shown.items():
            a, b = max(place, at), min(place + len(new), at + len(data))
            if a < b:
                data = data[:a - at] + new[a - place:b - place] + data[b - at:]
        return data

    def close(self):
        self._fh.close()
        super().close()

    def index(self) -> bytes:
        """The index of an MP4/MOV (see ``_index``) without the tracks that are hidden."""
        moov, start, _cut = _find_index(self.path)
        for place in reversed(self.places if moov else []):
            i = place - 4 - start
            moov = moov[:i] + moov[i + int.from_bytes(moov[i:i + 4], "big"):]
        return moov


def _other_tracks_mp4(path: str) -> dict[int, bytes]:
    """See ``_other_tracks``. The box of each other video track is read as an empty one."""
    moov, start, _cut = _find_index(path)
    tracks, i = [], 0
    while i + 8 <= len(moov):
        size, kind = struct.unpack(">I4s", moov[i:i + 8])
        if size < 8:
            break
        media = dict(_boxes(dict(_boxes(moov[i + 8:i + size])).get(b"mdia", b""))) \
            if kind == b"trak" else {}
        if media.get(b"hdlr", b"")[8:12] == b"vide":
            entry = moov.find(b"stsd", i, i + size)
            tracks.append((i, moov[entry + 16:entry + 20] if entry >= 0 else b""))
        i += size
    if len(tracks) < 2 or tracks[0][1] not in HEVC:
        return {}
    return {start + i + 4: b"free" for i, _code in tracks[1:]}


def _ebml(b: bytes, i: int, *, ident: bool = False) -> tuple[int, int, bool]:
    """A number of a Matroska file at ``i``: its value, where it ends, and whether it says
    "size not known". An element's name (``ident``) keeps its length mark."""
    n = 9 - b[i].bit_length()
    if n > 8 or i + n > len(b):
        raise ValueError("not a Matroska number")
    v, most = int.from_bytes(b[i:i + n], "big"), (1 << 7 * n) - 1
    return v if ident else v & most, i + n, v & most == most


def _other_tracks_mkv(path: str) -> dict[int, bytes]:
    """See ``_other_tracks``. Each other video track is read as subtitles: with the track
    gone altogether FFmpeg gives fewer packets of the first one."""
    with open(path, "rb") as fh:
        b = fh.read(4 << 20)                      # the tracks come before the pictures
    tracks: list[tuple[int, bytes]] = []

    def walk(i: int, end: int) -> None:
        while i + 2 <= end:
            kind, i, _ = _ebml(b, i, ident=True)
            size, i, open_end = _ebml(b, i)
            stop = end if open_end else min(i + size, end)
            if kind in (0x18538067, 0x1654AE6B):           # Segment, Tracks
                walk(i, stop)
                if kind == 0x1654AE6B or tracks:
                    return
            elif kind == 0xAE:                             # TrackEntry
                j, video, codec = i, 0, b""
                while j < stop:
                    part, j, _ = _ebml(b, j, ident=True)
                    size, j, _ = _ebml(b, j)
                    if part == 0x83 and size == 1 and b[j] == 1:    # TrackType, video
                        video = j
                    elif part == 0x86:                              # CodecID
                        codec = b[j:j + size]
                    j += size
                if video:
                    tracks.append((video, codec))
            i = stop

    if b[:4] == b"\x1a\x45\xdf\xa3":
        try:
            walk(0, len(b))
        except (ValueError, IndexError, RecursionError):
            return {}
    if len(tracks) < 2 or not tracks[0][1].startswith(b"V_MPEGH/ISO/HEVC"):
        return {}
    return {place: b"\x11" for place, _codec in tracks[1:]}


def _other_tracks(path: str) -> dict[int, bytes]:
    """What to read differently so that OpenCV sees only the first video track of an
    MP4/MOV or MKV, when that one is HEVC and there are others. {} for any other file."""
    try:
        return _other_tracks_mp4(path) or _other_tracks_mkv(path)
    except (OSError, struct.error, ValueError, IndexError):
        return {}


def mirror(path: str | Path) -> Image.Transpose | None:
    """The mirroring an MP4/MOV asks for, which OpenCV leaves out when it decodes one."""
    return _position(_index(str(path))[0])[1]


def cut_short(path: str | Path) -> bool:
    """Whether an MP4/MOV ends before its own boxes do."""
    return _index(str(path))[1]


def _draw_hevc(settings: dict, packet: bytes, added: list[bytes] = ()) -> Image.Image:
    """``added``: settings FFmpeg put into the packet that are not the picture's own."""
    own, units = dict(settings), []
    for x in _hevc_units(_split(packet)):
        if _is_setting(x):
            if x not in added:
                own[_setting(x)] = x
        elif x[0] >> 1 & 63 < 32:
            units.append(x)
    return heicreader.to_pil(_heic(own, units)).convert("RGB")


# ---- one H.264 key frame -------------------------------------------------

def _draw_h264(setup: list[bytes], packet: bytes) -> Image.Image | None:
    data = b"".join(b"\0\0\0\1" + x for x in setup + _split(packet))
    # OpenCV holds no reference to the stream: without the name it is freed and crashes
    stream = io.BytesIO(data)
    cap = cv2.VideoCapture(stream, cv2.CAP_FFMPEG, [])
    try:
        ok, frame = cap.read()
    finally:
        cap.release()
    return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)) if ok else None


# ---- which ones ------------------------------------------------------------

def nearest(keys: list[float], want: list[float]) -> list[int]:
    """As many different key frames as wanted, or all there are, each near its place."""
    if len(keys) <= len(want):
        return list(range(len(keys)))
    out, last = [], -1
    for j, w in enumerate(want):
        end = len(keys) - (len(want) - j)
        last = min(range(last + 1, end + 1), key=lambda i, w=w: abs(keys[i] - w))
        out.append(last)
    return out


def _imm5(p: bytes) -> tuple[int, bytes]:
    """A packet of IMM5, a recorder's format that holds H.264 or HEVC: 10 for HEVC, and the
    packet without the 24 bytes in front. (0, b"") for one without them, which FFmpeg takes
    for H.264. Read as libavcodec/imm5.c does."""
    size = int.from_bytes(p[4:8], "little")
    if len(p) <= 24 or p[8] > 1 or size + 24 > len(p):
        return 0, b""
    return p[1], p[24:24 + size] if 1 <= p[10] <= 12 else p[24:]


def _packet(cap, imm5: bool) -> bytes:
    """The packet ``cap`` is at. For IMM5 its HEVC, b"" when it holds none."""
    p = cap.retrieve()[1].tobytes()
    if not imm5:
        return p
    kind, p = _imm5(p)
    return p if kind == 10 else b""


def _is_key(cap, imm5: bool) -> bool:
    """Whether the packet is a key frame. For IMM5 the packet itself is asked: every packet
    of such a file can be marked as one."""
    if not cap.get(cv2.CAP_PROP_LRF_HAS_KEY_FRAME):
        return False
    return not imm5 or any(16 <= x[0] >> 1 & 63 <= 23
                           for x in _hevc_units(_split(_packet(cap, True))))


def _packets(file: str | _Hiding, wanted: set[int], imm5: bool = False) -> dict[int, bytes]:
    """The key frames with these numbers, from another pass over the file."""
    out, n = {}, 0
    if isinstance(file, _Hiding):
        file.seek(0)
    cap = cv2.VideoCapture(file, cv2.CAP_FFMPEG, _RAW)
    try:
        while len(out) < len(wanted) and cap.grab():
            if _is_key(cap, imm5):
                if n in wanted:
                    out[n] = _packet(cap, imm5)
                n += 1
    finally:
        cap.release()
    return out


def pictures(path: str | Path, count: int) -> dict | None:
    """The key frames of a video, see ``_pictures``.

    With several video tracks, the raw mode reads the one FFmpeg takes for the best and a
    plain open reads the first. A first track that is HEVC is one OpenCV may have no decoder
    for, so when the best one cannot be drawn here the first is read, the others hidden.
    """
    path = str(path)
    got = _pictures(path, path, count)
    if got is None and (hide := _other_tracks(path)):
        # held here until OpenCV let go of it: it crashes when it holds the last reference
        file = _Hiding(path, hide)
        try:
            got = _pictures(path, file, count)
        finally:
            file.close()
    return got


def _pictures(path: str, file: str | _Hiding, count: int) -> dict | None:
    """Up to ``count`` key frames of a video, those nearest to evenly spaced places, each
    with its own time. None when OpenCV has to decode the video itself (see
    ``media.extract_keyframes``): the file does not open here, it is neither HEVC nor H.264,
    or it is H.264 with fewer than two key frames or one that cannot be drawn. HEVC is never
    handed back.
    """
    cap = cv2.VideoCapture(file, cv2.CAP_FFMPEG, _RAW)
    try:
        if not cap.isOpened():
            return None
        code = struct.pack("<I", int(cap.get(cv2.CAP_PROP_FOURCC)) & 0xFFFFFFFF)
        imm5 = code.upper() == b"IMM5"
        if code not in HEVC and code not in H264 and not imm5:
            return None
        hevc, kind = code in HEVC or imm5, 0
        fps, total = cap.get(cv2.CAP_PROP_FPS) or 0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w, h = (int(cap.get(p)) or None for p in (cv2.CAP_PROP_FRAME_WIDTH,
                                                  cv2.CAP_PROP_FRAME_HEIGHT))
        turn = 0 if hevc else int(cap.get(cv2.CAP_PROP_ORIENTATION_META)) % 360
        extra = cap.retrieve(None, int(cap.get(cv2.CAP_PROP_CODEC_EXTRADATA_INDEX)))[1]
        setup = _setup(extra.tobytes(), hevc) if extra is not None else []
        times, places, packets, n, end, held = [], [], {}, 0, 0.0, 0
        while cap.grab():
            n += 1
            if imm5 and not kind:                # the first packet that says it decides
                kind = _imm5(cap.retrieve()[1].tobytes())[0]
                if kind not in (0, 10):
                    return None
            end = max(end, cap.get(cv2.CAP_PROP_POS_MSEC) / 1000)
            if _is_key(cap, imm5):
                if held < KEEP:
                    packets[len(times)] = _packet(cap, imm5)
                    held += len(packets[len(times)])
                times.append(cap.get(cv2.CAP_PROP_POS_MSEC) / 1000)
                places.append(n - 1)
    finally:
        cap.release()
    if imm5 and not kind:
        return None
    if n > 1 and end <= 0 < fps:
        # a plain H.264 or HEVC stream, as a recorder can export it, holds no times
        times, end = [x / fps for x in places], (n - 1) / fps
    moov, cut = _index(path)
    if isinstance(file, _Hiding):
        moov = file.index()
    joined = _joined(moov)
    if not hevc and (len(times) < 2 or joined):
        return None
    known, flip = _position(moov)
    turn = known or (turn if turn % 90 == 0 else 0)
    if turn in (90, 270):
        w, h = h, w
    declared = total / fps if fps > 0 and total > 0 else None
    out = {"codec": "hevc" if hevc else "h264", "frames": [], "asked": 0,
           "info": {"duration": declared, "width": w, "height": h}, "no_decoder": False,
           "cut": cut, "packets": n, "declared": total}
    if not times:
        return out
    length = end if n < total * 0.98 or not declared else (total - 1) / fps
    want = np.linspace(0, length, num=min(count, max(total, n)) or 1).tolist()
    chosen = nearest([t - times[0] for t in times], want)
    settings = {}
    if hevc:
        for source in (setup, _split(packets[0])):
            if len({k[0] for k in settings}) < 3:
                for x in _hevc_units(source):
                    if _is_setting(x):
                        settings[_setting(x)] = x
    out["asked"] = len(chosen)
    if missing := set(chosen) - set(packets):
        packets.update(_packets(file, missing, imm5))
    own = _own_settings(path, joined, {i: packets[i] for i in chosen}) if joined else {}
    for i in chosen:
        try:
            if i in own:
                im = _draw_hevc({_setting(x): x for x in _hevc_units(_setup(own[i], True))
                                 if _is_setting(x)}, packets[i], setup)
            else:
                im = _draw_hevc(settings, packets[i]) if hevc else _draw_h264(setup, packets[i])
        except heicreader.Unavailable:
            out["no_decoder"] = True
            return out
        except (heicreader.HeicReaderError, ValueError, KeyError, StopIteration, IndexError,
                cv2.error):
            im = None
        if im is None:
            continue
        if not hevc:
            # an odd size is stored one larger, and only the file says so
            flat = (h, w) if turn in (90, 270) else (w, h)
            if None not in flat and 0 <= im.width - flat[0] <= 1 and 0 <= im.height - flat[1] <= 1:
                im = im.crop((0, 0, *flat))
        if turn:
            im = im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                               270: Image.Transpose.ROTATE_90}[turn])
        if flip is not None:
            im = im.transpose(flip)
        out["frames"].append((times[i], im))
    # OpenCV can also read an H.264 video from its start, so nothing is given up here
    return out if hevc or len(out["frames"]) == len(chosen) else None


def trouble(got: dict) -> str:
    """What goes in the error column: why a video was not, or not wholly, looked at. Empty
    for a complete file without frames: the caller says which kind that is."""
    drawn, asked = len(got["frames"]), got["asked"]
    cut = left = ""
    if got["cut"]:
        cut = ("the file is cut short" + (
            f", about {got['packets']} of {got['declared']} frames are in it."
            if got["packets"] < got["declared"] else "."))
    if got["no_decoder"]:
        return f"{imaging.NOT_DECODED} {cut[:1].upper()}{cut[1:]}".strip()
    if drawn < asked:
        left = (f"{imaging.NOT_DRAWN}{asked - drawn} of {asked}. The decoder of the computer that "
                "processed it could not read them: they are damaged, or of a kind it does not support.")
    return f"{imaging.DAMAGED_VIDEO}{cut} {left}".strip() if cut else left
