"""Pictures of a video from the key frames stored in it (gleapp/keyframes.py).

``fixtures/keys-h264.mp4`` and ``keys-hevc.mp4`` are made up: 8 seconds at 10 frames a
second, 128x96, a key frame each second. The color tells the second. pillow-heif answers in
the place of the decoder of the computer, so the HEVC tests run on every one."""

from __future__ import annotations

import contextlib
import io
import math
import sqlite3
import struct
import sys
from pathlib import Path

import cv2
import heicreader
import numpy as np
import pillow_heif
import pytest

from gleapp import imaging, keyframes, lava, media, pipeline, report
from gleapp.case import Source, open_case
from gleapp.pipeline import ingest_sources, process, undecoded

FIXTURES = Path(__file__).parent / "fixtures"
COLORS = [(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30),
          (200, 30, 200), (30, 200, 200), (230, 230, 230), (120, 70, 20)]
BOTH = pytest.mark.parametrize("codec", ["h264", "hevc"])


class _Decoder:
    """Answers in the place of heicreader's helpers."""

    def request(self, op, data, _timeout):
        if op == "probe":
            return {}, b""
        try:
            im = pillow_heif.open_heif(io.BytesIO(bytes(data)), convert_hdr_to_8bit=True).to_pillow()
        except Exception as exc:
            raise heicreader.HeicReaderError("cannot be decoded") from exc
        im = im.convert("RGB")
        return {"mode": "RGB", "w": im.width, "h": im.height}, im.tobytes()

    def close(self):
        pass


class _None(_Decoder):
    def request(self, *_a):
        raise heicreader.Unavailable("no decoder")


@pytest.fixture(autouse=True)
def _decoder(monkeypatch):
    monkeypatch.setattr(heicreader, "_helper", _Decoder())


def _clip(codec: str) -> bytes:
    return (FIXTURES / f"keys-{codec}.mp4").read_bytes()


def _write(tmp_path, data: bytes, name="v.mp4") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _second(im) -> int:
    """Which second of the clip a picture shows."""
    got = np.asarray(im.convert("RGB"))[im.height // 2, im.width // 2].astype(int)
    off = [int(np.abs(got - c).sum()) for c in COLORS]
    assert min(off) < 60, got
    return off.index(min(off))


def _keys_first(data: bytes) -> bytes:
    """The clip with its index in front of the media, as an app writes it for streaming."""
    boxes, at = {}, 0
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        boxes[kind] = data[at:at + size]
        at += size
    moov, start = bytearray(boxes[b"moov"]), data.index(b"mdat") - 4
    move = len(boxes[b"ftyp"]) + len(moov) - start
    i = moov.index(b"stco") + 8
    for j in range(struct.unpack(">I", moov[i:i + 4])[0]):
        k = i + 4 + 4 * j
        moov[k:k + 4] = struct.pack(">I", struct.unpack(">I", moov[k:k + 4])[0] + move)
    return boxes[b"ftyp"] + bytes(moov) + boxes[b"mdat"]


@BOTH
def test_each_picture_is_a_key_frame_with_its_own_time(tmp_path, codec):
    got = media.extract_video(_write(tmp_path, _clip(codec)), tmp_path / "t", count=6)
    times = [ts for ts, _n, _im in got["frames"]]
    # places 0, 1.58, 3.16, 4.74, 6.32 and 7.9 s of 8
    assert times == pytest.approx([0, 2, 3, 5, 6, 7])
    assert [_second(im) for _t, _n, im in got["frames"]] == [round(t) for t in times]
    assert all(im.size == (128, 96) for _t, _n, im in got["frames"])
    assert got["error"] == "" and got["info"] == {"duration": 8.0, "width": 128, "height": 96}


@BOTH
def test_fewer_key_frames_than_asked_for_gives_what_there_is(tmp_path, codec):
    got = media.extract_video(_write(tmp_path, _clip(codec)), tmp_path / "t", count=20)
    assert [round(ts) for ts, _n, _im in got["frames"]] == list(range(8))


@BOTH
def test_a_long_video_is_read_again_instead_of_held(tmp_path, monkeypatch, codec):
    path = _write(tmp_path, _clip(codec))
    monkeypatch.setattr(keyframes, "KEEP", 1)
    got = keyframes.pictures(path, 6)
    assert [_second(im) for _ts, im in got["frames"]] == [0, 2, 3, 5, 6, 7]


@BOTH
@pytest.mark.parametrize("turn, matrix, top", [
    (90, (0, 1, -1, 0), "left"), (180, (-1, 0, 0, -1), "bottom"), (270, (0, -1, 1, 0), "right")])
def test_a_turned_video_is_upright(tmp_path, codec, turn, matrix, top):
    data = bytearray(_clip(codec))
    at = data.index(b"tkhd") + 44
    a, b, c, d = (v << 16 for v in matrix)
    data[at:at + 20] = struct.pack(">5i", a, b, 0, c, d)
    got = media.extract_video(_write(tmp_path, bytes(data)), tmp_path / "t", count=1)
    im = got["frames"][0][2]
    assert im.size == ((96, 128) if turn != 180 else (128, 96))
    assert (got["info"]["width"], got["info"]["height"]) == im.size
    # the clip has a black square in its lower left corner
    dark = np.argwhere(np.asarray(im.convert("L")) < 40).mean(axis=0)
    y, x = dark[0] / im.height, dark[1] / im.width
    assert {90: x < .3 and y < .3, 180: x > .7 and y < .3, 270: x > .7 and y > .7}[turn], top


@BOTH
@pytest.mark.parametrize("degrees, size", [(45, (128, 96)), (30, (128, 96)), (89.8, (96, 128))])
def test_a_slanted_video_keeps_its_pictures(tmp_path, codec, degrees, size):
    """An editor can store any angle. Only the quarter turns are applied, as OpenCV does."""
    data = bytearray(_clip(codec))
    at = data.index(b"tkhd") + 44
    c, s = (round(f(math.radians(degrees)) * 65536) for f in (math.cos, math.sin))
    data[at:at + 20] = struct.pack(">5i", c, s, 0, -s, c)
    path = _write(tmp_path, bytes(data))
    got = media.extract_video(path, tmp_path / "t", count=3)
    assert got["error"] == "" and [im.size for _t, _n, im in got["frames"]] == [size] * 3
    for ts, _n, im in got["frames"]:
        assert _second(im) == round(ts)
        # the black square of the clip: lower left, and upper left after the quarter turn
        y, x = np.argwhere(np.asarray(im.convert("L")) < 40).mean(axis=0)
        assert x < im.width / 2 and (y < im.height / 2) == (size == (96, 128))
    if codec == "h264":              # OpenCV need not have an HEVC decoder
        assert media.extract_keyframes(path, tmp_path / "t", count=1)[0][2].size == size


@BOTH
@pytest.mark.parametrize("matrix, corner", [
    ((-1, 0, 0, 1), "lower right"), ((1, 0, 0, -1), "upper left"),
    ((0, 1, 1, 0), "upper right"), ((0, -1, -1, 0), "lower left")])
def test_a_mirrored_video_is_mirrored(tmp_path, codec, matrix, corner):
    """As a front camera app can store it: the picture as recorded and the mirroring apart."""
    data = bytearray(_clip(codec))
    at = data.index(b"tkhd") + 44
    a, b, c, d = (v << 16 for v in matrix)
    data[at:at + 20] = struct.pack(">5i", a, b, 0, c, d)
    path = _write(tmp_path, bytes(data))
    ways = [media.extract_video(path, tmp_path / "t", count=1)["frames"]]
    if codec == "h264":           # OpenCV is not asked to decode HEVC, and need not be able to
        ways.append(media.extract_keyframes(path, tmp_path / "t", count=1))
    for frames in ways:
        im = frames[0][2]
        # the clip has a black square in its lower left corner
        y, x = np.argwhere(np.asarray(im.convert("L")) < 40).mean(axis=0)
        got = f"{'upper' if y < im.height / 2 else 'lower'} {'left' if x < im.width / 2 else 'right'}"
        assert got == corner


def test_a_joined_video_is_drawn_with_the_settings_of_each_part(tmp_path):
    """``joined-hevc.mp4``: seconds 0 to 3 and 4 to 7 encoded with different settings, in one
    track with two descriptions, as an app joins videos without encoding them again."""
    got = media.extract_video(FIXTURES / "joined-hevc.mp4", tmp_path / "t", count=8)
    assert got["error"] == "" and [_second(im) for _t, _n, im in got["frames"]] == list(range(8))
    # the second part is not drawn right with the settings of the first
    off = [np.abs(np.asarray(im)[48, 64].astype(int) - COLORS[i]).sum()
           for i, (_t, _n, im) in enumerate(got["frames"])]
    assert max(off) < 60


def test_a_picture_is_drawn_with_the_settings_it_names():
    found = keyframes._split(  # pylint: disable=protected-access
        keyframes._packets(str(FIXTURES / "keys-hevc.mp4"), {0})[0])  # pylint: disable=protected-access
    units = keyframes._hevc_units(found)  # pylint: disable=protected-access
    settings = {keyframes._setting(x): x for x in units  # pylint: disable=protected-access
                if keyframes._is_setting(x)}             # pylint: disable=protected-access
    assert set(settings) == {(32, 0), (33, 0), (34, 0)}
    picture = next(x for x in units if x[0] >> 1 & 63 < 32)
    # another one, with the number 1, is there as well and is read last
    settings[33, 1] = b"other"
    assert keyframes._sps_of(settings, picture) == settings[33, 0]  # pylint: disable=protected-access


@BOTH
def test_a_file_without_frames_is_left_to_the_text_for_its_kind(tmp_path, monkeypatch, codec):
    """The first segment of a streamed video holds the settings and no frame, by design."""
    _here(monkeypatch)
    case = _case(tmp_path, init=_init_segment(_clip(codec)))
    try:
        process(case, workers=1, screen=False)
        row = next(iter(case.db.iter_files()))
        assert row["error"].startswith("Fragmented-MP4 init segment"), row["error"]
    finally:
        case.close()


@BOTH
def test_a_cut_video_is_named_as_cut(tmp_path, codec):
    data = _keys_first(_clip(codec))
    whole = media.extract_video(_write(tmp_path, data), tmp_path / "t", count=6)
    assert whole["error"] == "" and len(whole["frames"]) == 6
    got = media.extract_video(_write(tmp_path, data[:len(data) * 3 // 4]), tmp_path / "t", count=6)
    assert got["error"].startswith(f"{imaging.DAMAGED_VIDEO}the file is cut short, about ")
    assert got["error"].endswith(" of 80 frames are in it.")
    assert [_second(im) for _t, _n, im in got["frames"]] == [
        round(t) for t, _n, _im in got["frames"]], "no picture under a time that is not in the file"


def test_a_cut_video_opencv_has_to_decode_is_named_too(tmp_path, monkeypatch):
    monkeypatch.setattr(keyframes, "pictures", lambda *_a: None)
    data = _keys_first(_clip("h264"))
    got = media.extract_video(_write(tmp_path, data[:len(data) * 3 // 4]), tmp_path / "t", count=6)
    assert got["frames"] and got["error"] == f"{imaging.DAMAGED_VIDEO}the file is cut short."


def test_bytes_after_the_last_box_are_not_a_cut(tmp_path):
    for tail in (bytes(100), b"\x7f" * 100):
        got = media.extract_video(_write(tmp_path, _clip("h264") + tail), tmp_path / "t", count=2)
        assert got["error"] == ""


def test_a_damaged_key_frame_is_counted(tmp_path, monkeypatch):
    draw, seen = heicreader.to_pil, []

    def some(data):
        seen.append(data)
        if len(seen) == 2:
            raise heicreader.HeicReaderError("damaged")
        return draw(data)
    monkeypatch.setattr(heicreader, "to_pil", some)
    got = media.extract_video(_write(tmp_path, _clip("hevc")), tmp_path / "t", count=6)
    assert [round(ts) for ts, _n, _im in got["frames"]] == [0, 3, 5, 6, 7]
    assert got["error"].startswith(f"{imaging.NOT_DRAWN}1 of 6. ")


@pytest.mark.parametrize("name", ["keys.h264", "keys.h265"])
def test_a_stream_without_times_counts_its_frames(tmp_path, name):
    """The clips as plain streams. They hold no frame rate either: FFmpeg takes 25."""
    path = FIXTURES / name
    got = media.extract_video(path, tmp_path / "t", count=8)
    assert [ts for ts, _n, _im in got["frames"]] == pytest.approx([i * 10 / 25 for i in range(8)])
    assert [_second(im) for _t, _n, im in got["frames"]] == list(range(8)) and got["error"] == ""
    # the same times as when OpenCV decodes it
    old = media.extract_keyframes(path, tmp_path / "t", count=8)
    assert all(_second(im) == int(ts * 2.5 + .001) for ts, _n, im in old)


@BOTH
def test_only_the_video_track_turns_the_pictures(tmp_path, codec):
    """A track of titles with a size of its own can come before the video."""
    data = _clip(codec)
    at = data.index(b"moov") - 4
    size = struct.unpack(">I", data[at:at + 4])[0]
    first = data.index(b"trak") - 4
    video = data[first:first + struct.unpack(">I", data[first:first + 4])[0]]
    titles = bytearray(video.replace(b"vide", b"text"))
    m = titles.index(b"tkhd") + 44
    titles[m:m + 20] = struct.pack(">5i", 0, 1 << 16, 0, -1 << 16, 0)
    moov = struct.pack(">I", size + len(titles)) + data[at + 4:first] + titles + data[first:at + size]
    index = keyframes._index(str(_write(tmp_path, data[:at] + moov)))  # pylint: disable=protected-access
    assert keyframes._position(index[0]) == (0, None)  # pylint: disable=protected-access
    assert index[1] is False


@pytest.mark.parametrize("first", [b"uuid", b"styp"])
def test_a_cut_is_seen_behind_any_first_box(tmp_path, first):
    data = struct.pack(">I4s", 24, first) + bytes(16) + _clip("hevc")
    assert not keyframes.cut_short(_write(tmp_path, data))
    assert keyframes.cut_short(_write(tmp_path, data[:-100]))


def test_other_videos_are_decoded_by_opencv(tmp_path):
    assert keyframes.pictures(FIXTURES / "flash.flv", 4) is None
    got = media.extract_video(FIXTURES / "flash.flv", tmp_path / "t", count=4)
    assert len(got["frames"]) == 4 and got["error"] == ""


# Two video tracks, HEVC first and the other marked as the default one, which is what the raw
# mode of OpenCV reads: 4 seconds of FFmpeg's test picture (testsrc2, 160x120, 10 a second, a
# key frame each second for HEVC), each track encoded alone and joined with
#   ffmpeg -i hevc.mp4 -i av1.mp4 -map 0:v -map 1:v -c copy -disposition:v:0 0 -disposition:v:1 default
TWO = pytest.mark.parametrize("name", ["two-hevc-first-av1.mp4", "two-hevc-first-av1.mkv",
                                       "two-hevc-first-h264-onekey.mp4"])


@TWO
@pytest.mark.parametrize("keep", [64 << 20, 1])
def test_a_first_hevc_track_is_drawn_when_the_default_one_is_not(tmp_path, monkeypatch, name, keep):
    def opencv(*_a, **_k):
        raise AssertionError("OpenCV was asked to decode it")
    monkeypatch.setattr(media, "extract_keyframes", opencv)
    monkeypatch.setattr(keyframes, "KEEP", keep)
    before = (FIXTURES / name).read_bytes()
    got = media.extract_video(FIXTURES / name, tmp_path / "t", count=6)
    assert [round(ts) for ts, _n, _im in got["frames"]] == [0, 1, 2, 3]
    assert all(im.size == (160, 120) for _t, _n, im in got["frames"])
    assert len({im.tobytes() for _t, _n, im in got["frames"]}) == 4
    assert got["error"] == "" and got["info"]["width"] == 160
    assert (FIXTURES / name).read_bytes() == before


@TWO
def test_a_first_hevc_track_without_a_decoder_says_so(tmp_path, monkeypatch, name):
    monkeypatch.setattr(heicreader, "_helper", _None())
    got = media.extract_video(FIXTURES / name, tmp_path / "t", count=6)
    assert got["frames"] == [] and got["error"] == imaging.NOT_DECODED


def test_only_a_first_hevc_track_hides_the_others(tmp_path):
    hide = keyframes._other_tracks              # pylint: disable=protected-access
    mp4 = (FIXTURES / "two-hevc-first-av1.mp4").read_bytes()
    # the same file with the names of its tracks changed over
    other = mp4.replace(b"hev1", b"xxxx").replace(b"av01", b"hev1").replace(b"xxxx", b"av01")
    assert other != mp4 and hide(str(_write(tmp_path, other))) == {}
    for name in ("keys-hevc.mp4", "keys-h264.mp4", "flash.flv"):
        assert hide(str(FIXTURES / name)) == {}
    for name in ("two-hevc-first-av1.mp4", "two-hevc-first-av1.mkv"):
        whole = (FIXTURES / name).read_bytes()
        assert len(hide(str(FIXTURES / name))) == 1
        for end in (0, 3, 5, 40, 300, 700, len(whole) // 2):          # cut anywhere, it is no error
            hide(str(_write(tmp_path, whole[:end])))
    nested = b"\x1a\x45\xdf\xa3\x80" + b"\x18\x53\x80\x67\xff" * 5000
    assert hide(str(_write(tmp_path, nested))) == {}


def test_the_index_is_given_without_the_hidden_tracks():
    # pylint: disable=protected-access
    path = str(FIXTURES / "two-hevc-first-av1.mp4")
    whole = keyframes._index(path)[0]
    with keyframes._Hiding(path, keyframes._other_tracks(path)) as f:
        left = f.index()
    assert [k for k, _b in keyframes._boxes(whole)].count(b"trak") == 2
    assert [k for k, _b in keyframes._boxes(left)] == [
        k for i, (k, _b) in enumerate(keyframes._boxes(whole))
        if k != b"trak" or i == [n for n, _b in keyframes._boxes(whole)].index(b"trak")]
    assert b"hev1" in left and b"av01" not in left


@pytest.mark.parametrize("size", [0, 1, 7, 8, 9, 200, 0x7FFFFFFF, 0xFFFFFFFF])
@pytest.mark.parametrize("track", [0, 1])
def test_a_track_with_a_wrong_size_ends_nothing(tmp_path, track, size):
    # pylint: disable=protected-access
    data = bytearray((FIXTURES / "two-hevc-first-av1.mp4").read_bytes())
    at = [i for i in range(len(data)) if data[i:i + 4] == b"trak"][track] - 4
    data[at:at + 4] = struct.pack(">I", size)
    path = _write(tmp_path, bytes(data))
    hide = keyframes._other_tracks(str(path))
    with keyframes._Hiding(str(path), hide) as f:
        assert len(f.index()) <= len(keyframes._index(str(path))[0])
    keyframes.pictures(path, 6)


def test_a_cut_index_ends_nothing(tmp_path):
    # pylint: disable=protected-access
    data = (FIXTURES / "two-hevc-first-av1.mp4").read_bytes()
    start = data.index(b"moov") - 4
    for end in range(start, len(data), 7):
        # cut short, and cut with the box saying so, which is read as whole
        said = struct.pack(">I", max(end - start, 8)) + data[start + 4:max(end, start + 8)]
        for cut in (data[:end], data[:start] + said):
            path = str(_write(tmp_path, cut))
            with keyframes._Hiding(path, keyframes._other_tracks(path)) as f:
                f.index()


def test_a_file_read_with_bytes_hidden_is_otherwise_the_same(tmp_path):
    path = _write(tmp_path, bytes(range(100)))
    want = bytes(range(10)) + b"free" + bytes(range(14, 99)) + b"\x11"
    f = keyframes._Hiding(str(path), {10: b"free", 99: b"\x11"})     # pylint: disable=protected-access
    with f:
        for size in (-1, 1, 3, 7, 11, 100):
            f.seek(0)
            assert b"".join(iter(lambda n=size: f.read(n), b"")) == want


def test_a_slow_drive_gets_time_for_a_large_video(tmp_path, monkeypatch):
    path = _write(tmp_path, b"")
    monkeypatch.setattr(media.os.path, "getsize", lambda _p: 8_000_000_000)
    assert media._reading_time([path, path]) == 1600  # pylint: disable=protected-access


# ---- in a case --------------------------------------------------------------

def _init_segment(data: bytes) -> bytes:
    """The boxes in front of the media, with the tables of the frames empty."""
    data = _keys_first(data)
    data = bytearray(data[:data.index(b"mdat") - 4])
    for kind in (b"stts", b"ctts", b"stss", b"stsc", b"stco", b"stsz"):
        at = data.index(kind) + 8 + 4 * (kind == b"stsz")
        data[at:at + 4] = bytes(4)
    return bytes(data)


def _here(monkeypatch):
    """The video pass without its child process, so that the decoder of the test answers."""
    from gleapp._vidworker import run
    monkeypatch.setattr(media, "extract_videos_batch", lambda paths, thumbs, *, count, screen: {
        p: run(p, str(thumbs), count, screen) for p in paths})


def _case(tmp_path, **files):
    ev = tmp_path / "ev"
    ev.mkdir()
    for name, data in files.items():
        (ev / f"{name}.mp4").write_bytes(data)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    return case


def _reports(case, tmp_path):
    page = report.export_html(case, tmp_path / "r.html", full_videos=True, maps=False)
    lava.export_lava(case, tmp_path / "lava", maps=False)
    with contextlib.closing(sqlite3.connect(tmp_path / "lava" / lava.LAVA_DB_NAME)) as db:
        errors = {n: e for n, e in db.execute("SELECT file_name, error FROM media_files")}
    return page.read_text(encoding="utf-8"), errors


def test_a_video_nothing_could_decode_never_looks_examined(tmp_path, monkeypatch):
    monkeypatch.setattr(heicreader, "_helper", _None())
    monkeypatch.setattr(heicreader, "available", lambda *a: False)
    _here(monkeypatch)
    case = _case(tmp_path, seen=_clip("h264"), unseen=_clip("hevc"))
    try:
        assert process(case, workers=1, screen=False).errors == 1
        rows = {Path(r["path"]).stem: r for r in case.db.iter_files()}
        assert rows["seen"]["thumb"] and rows["seen"]["error"] is None
        assert not rows["unseen"]["thumb"] and rows["unseen"]["error"] == imaging.NOT_DECODED
        assert (rows["unseen"]["width"], rows["unseen"]["duration"]) == (128, 8.0)
        assert undecoded(case) == (0, 1)
        page, errors = _reports(case, tmp_path)
        assert "Videos not decoded in processing" in page and "HEIC photos" not in page
        assert page.count(imaging.NOT_DECODED) == 1 and "open the original" in page
        assert errors["unseen.mp4"] == imaging.NOT_DECODED
        # once there is a decoder, the next run fills it in
        monkeypatch.setattr(heicreader, "_helper", _Decoder())
        assert process(case, workers=1, screen=False).errors == 0
        assert undecoded(case) == (0, 0)
        assert all(r["thumb"] and r["error"] is None for r in case.db.iter_files())
    finally:
        case.close()


def test_a_video_the_decoder_refuses_is_not_called_damaged(tmp_path, monkeypatch):
    """It can be whole and of a kind the decoder does not support."""
    def refuse(_data):
        raise heicreader.HeicReaderError("not supported")
    monkeypatch.setattr(heicreader, "to_pil", refuse)
    _here(monkeypatch)
    case = _case(tmp_path, v=_clip("hevc"))
    try:
        assert process(case, workers=1, screen=False).errors == 1
        error = next(iter(case.db.iter_files()))["error"]
        assert error.startswith(f"{imaging.NOT_DRAWN}6 of 6. ") and "Damaged" not in error
        page, errors = _reports(case, tmp_path)
        assert page.count(error) == 1 and errors["v.mp4"] == error
    finally:
        case.close()


def test_a_cut_video_without_a_decoder_says_both(tmp_path, monkeypatch):
    monkeypatch.setattr(heicreader, "_helper", _None())
    _here(monkeypatch)
    data = _keys_first(_clip("hevc"))
    case = _case(tmp_path, cut=data[:len(data) * 3 // 4])
    try:
        assert process(case, workers=1, screen=False).errors == 1
        error = next(iter(case.db.iter_files()))["error"]
        assert error.startswith(f"{imaging.NOT_DECODED} The file is cut short, about ")
        assert undecoded(case) == (0, 1)
        page, errors = _reports(case, tmp_path)
        assert page.count(error) == 1 and errors["cut.mp4"] == error
        assert "Videos not decoded in processing" in page
    finally:
        case.close()


def test_a_damaged_video_says_so_in_both_reports(tmp_path, monkeypatch):
    _here(monkeypatch)
    data = _keys_first(_clip("hevc"))
    case = _case(tmp_path, cut=data[:len(data) * 3 // 4])
    try:
        assert process(case, workers=1, screen=False).errors == 0
        row = next(iter(case.db.iter_files()))
        assert row["thumb"] and row["error"].startswith(imaging.DAMAGED_VIDEO)
        assert [round(k["ts"]) for k in case.db.keyframes_for(row["id"])][0] == 0
        page, errors = _reports(case, tmp_path)
        assert page.count(row["error"]) == 1 and errors["cut.mp4"] == row["error"]
    finally:
        case.close()


@pytest.mark.parametrize("error", [imaging.NOT_DECODED, ""])
def test_an_embedded_video_without_pictures_is_an_error(tmp_path, monkeypatch, error):
    """The video of a Snapchat bundle is decoded outside the batches."""
    monkeypatch.setattr(pipeline, "extract_video_isolated", lambda *a, **k: {
        "info": {"width": 128}, "frames": [], "faces": 0, "skin_ratio": 0, "error": error})
    case = _case(tmp_path, a=_clip("hevc"))
    try:
        row = next(iter(case.db.iter_files()))
        got = pipeline._process_one(  # pylint: disable=protected-access
            case.root, case.thumb_dir, row, force=True, keyframes=6, screen=False)
        assert got["status"] == "error" and got["fields"]["error"]
        assert not error or got["fields"]["error"] == error
    finally:
        case.close()


# opening any IMM5 file ends the program with the FFmpeg inside PyPI's macOS package of OpenCV,
# which no download uses
IMM5 = pytest.mark.skipif(
    sys.platform == "darwin" and (Path(cv2.__file__).parent / ".dylibs").exists(),
    reason="OpenCV's macOS package from PyPI stops at an IMM5 file")


def _imm5(codec: str, path: Path, mark: int = 0x10) -> Path:
    """The packets of ``keys-<codec>.mp4`` as an IMM5 recording in an AVI, each with the 24
    bytes in front that libavcodec/imm5.c reads: the kind at 1, the size at 4. ``mark``
    is 0x10 when every packet is marked as a key frame."""
    # pylint: disable=no-member
    cap, packets = cv2.VideoCapture(str(FIXTURES / f"keys-{codec}.mp4"), cv2.CAP_FFMPEG,
                                    [cv2.CAP_PROP_FORMAT, -1]), []
    while cap.grab():
        one = cap.retrieve()[1].tobytes()
        packets.append(struct.pack("<BBHIB15x", 0, 10 if codec == "hevc" else 2, 0,
                                   len(one), 1) + one)
    cap.release()

    def chunk(name: bytes, body: bytes) -> bytes:
        return name + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2)

    most, count = max(map(len, packets)), len(packets)
    avih = struct.pack("<14I", 100000, 0, 0, 0x10, count, 0, 1, most, 128, 96, 0, 0, 0, 0)
    strh = b"vidsIMM5" + struct.pack("<IHHIIIIIIII4H", 0, 0, 0, 0, 1, 10, 0, count, most,
                                     0xFFFFFFFF, 0, 0, 0, 128, 96)
    strf = struct.pack("<IiiHH4sIiiII", 40, 128, 96, 1, 24, b"IMM5", 128 * 96 * 3, 0, 0, 0, 0)
    movi, index = b"", b""
    for one in packets:
        index += b"00dc" + struct.pack("<III", mark, 4 + len(movi), len(one))
        movi += chunk(b"00dc", one)
    track = chunk(b"LIST", b"strl" + chunk(b"strh", strh) + chunk(b"strf", strf))
    path.write_bytes(chunk(b"RIFF", b"AVI " + chunk(b"LIST", b"hdrl" + chunk(b"avih", avih) + track)
                           + chunk(b"LIST", b"movi" + movi) + chunk(b"idx1", index)))
    return path


@IMM5
@pytest.mark.parametrize("mark", [0x10, 0])
def test_an_imm5_recording_with_hevc_is_drawn_by_the_computers_decoder(tmp_path, monkeypatch, mark):
    clip = _imm5("hevc", tmp_path / "a.avi", mark)
    got = media.extract_video(clip, tmp_path / "t", count=8)
    assert got["error"] == ""
    assert [(round(t), _second(im)) for t, _n, im in got["frames"]] == [(i, i) for i in range(8)]
    # key frames read in a second pass lose the 24 bytes too
    monkeypatch.setattr(keyframes, "KEEP", 1)
    assert [_second(im) for _t, im in keyframes.pictures(clip, 8)["frames"]] == list(range(8))
    monkeypatch.setattr(heicreader, "_helper", _None())
    got = media.extract_video(clip, tmp_path / "t", count=8)
    assert got["frames"] == [] and got["error"] == imaging.NOT_DECODED


@IMM5
def test_an_imm5_recording_with_h264_stays_with_opencv(tmp_path):
    clip = _imm5("h264", tmp_path / "a.avi")
    assert keyframes.pictures(clip, 8) is None
    got = media.extract_video(clip, tmp_path / "t", count=8)
    assert got["frames"] and got["error"] == ""


def test_an_imm5_packet_is_read_as_ffmpeg_reads_it():
    def packet(kind, size, body, eight=1, ten=0):
        return struct.pack("<BBHIBBB13x", 0, kind, 0, size, eight, 0, ten) + body

    read = keyframes._imm5                       # pylint: disable=protected-access
    assert read(packet(10, 4, b"abcd")) == (10, b"abcd")
    assert read(packet(2, 4, b"abcd")) == (2, b"abcd")
    # what follows the stated size goes along, and is left off when settings are asked for
    assert read(packet(10, 4, b"abcdef")) == (10, b"abcdef")
    assert read(packet(10, 4, b"abcdef", ten=3)) == (10, b"abcd")
    # without the 24 bytes: too short, another byte 8, a size that does not fit
    for other in (packet(10, 0, b""), packet(10, 4, b"abcd", eight=2), packet(10, 5, b"abcd"), b""):
        assert read(other) == (0, b"")


@IMM5
def test_imm5_packets_without_the_header_are_passed_over(tmp_path):
    """The same recording with the first packet and one key frame made to look like that."""
    clip = _imm5("hevc", tmp_path / "a.avi")
    b, at, starts = bytearray(clip.read_bytes()), 0, []
    while (at := b.find(b"00dc", at)) >= 0 and len(starts) < 80:
        starts.append(at + 8)
        at += 4
    for i in (0, 30):
        b[starts[i] + 8] = 2                     # byte 8 of the header
    clip.write_bytes(b)
    got = media.extract_video(clip, tmp_path / "t", count=8)
    assert [_second(im) for _t, _n, im in got["frames"]] == [1, 2, 4, 5, 6, 7]
