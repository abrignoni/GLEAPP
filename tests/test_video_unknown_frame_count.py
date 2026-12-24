"""Key frames from a video whose frame count OpenCV cannot work out.

``tests/fixtures/flash.flv`` is 40 synthetic frames, 64x48 at 10 fps, Sorenson H.263 in
FLV, written with ``cv2.VideoWriter`` (fourcc ``FLV1``). The tests cut it down to what an
interrupted recording or a partial recovery leaves: no duration, and an end that is not
the end of a frame. OpenCV then gives a negative frame count, and the key-frame sampler
took that to mean there was nothing to read.
"""

from pathlib import Path

import cv2
import pytest

from gleapp import media
from gleapp.case import Source, open_case
from gleapp.pipeline import ingest_sources, process

FLV = Path(__file__).parent / "fixtures" / "flash.flv"
HEADER = 13          # the FLV file header and the first (zero) back-pointer


@pytest.fixture(autouse=True)
def _isolate_appconfig(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("GLEAPP_CONFIG_DIR", str(tmp_path_factory.mktemp("gleapp-cfg")))


def _split():
    """The file header, the metadata tag, and every video tag joined together."""
    data = FLV.read_bytes()
    tags, pos = [], HEADER
    while pos + 11 <= len(data):
        end = pos + 15 + int.from_bytes(data[pos + 1:pos + 4], "big")
        tags.append((data[pos], data[pos:end]))
        pos = end
    meta = next(tag for kind, tag in tags if kind == 18)
    return data[:HEADER], meta, b"".join(tag for kind, tag in tags if kind == 9)


def _cut_without_metadata() -> bytes:
    header, _meta, video = _split()
    return header + video[:len(video) // 2]


def _cut_with_zero_duration() -> bytes:
    header, meta, video = _split()
    at = meta.index(b"duration") + len(b"duration") + 1      # past the type byte
    return header + meta[:at] + bytes(8) + meta[at + 8:] + video[:len(video) // 2]


def _zero_filled_end() -> bytes:
    return _cut_without_metadata() + bytes(5000)


DAMAGED = {"no metadata": _cut_without_metadata, "zero duration": _cut_with_zero_duration,
           "zero-filled end": _zero_filled_end}


@pytest.mark.parametrize("build", DAMAGED.values(), ids=DAMAGED.keys())
def test_frames_are_read_when_the_count_is_unknown(tmp_path, build):
    p = tmp_path / "clip.flv"
    p.write_bytes(build())
    cap = cv2.VideoCapture(str(p))  # pylint: disable=no-member
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) <= 0  # pylint: disable=no-member
    cap.release()

    frames = media.extract_keyframes(p, tmp_path / "kf", count=4)
    assert len(frames) == 4
    stamps = [ts for ts, _name, _pil in frames]
    assert stamps == sorted(stamps) and stamps[0] == 0
    # spread over what can be read (about half of 4 s), not bunched at the start
    assert 1.0 < stamps[-1] < 3.0
    assert len({pil.tobytes() for _ts, _name, pil in frames}) == 4


def test_a_whole_flv_is_not_counted_first(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "_count_frames", lambda _p: pytest.fail("counted"))
    assert len(media.extract_keyframes(FLV, tmp_path, count=4)) == 4


def test_an_flv_with_no_frames_still_gives_none(tmp_path):
    p = tmp_path / "empty.flv"
    p.write_bytes(_split()[0])
    assert not media.extract_keyframes(p, tmp_path / "kf", count=4)


def test_processing_a_cut_off_flv_gives_a_thumbnail_and_no_error(tmp_path):
    src = tmp_path / "ev"
    src.mkdir()
    (src / "clip.flv").write_bytes(_cut_without_metadata())
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        ingest_sources(case, [Source(name="ev", path=str(src))])
        process(case, workers=1, keyframes=3, screen=False)
        (row,) = case.db.iter_files("", ())
        assert row["kind"] == "video"
        assert row["thumb"] and not row["error"]
    finally:
        case.close()
