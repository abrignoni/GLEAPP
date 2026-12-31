"""HEIC photos through the decoder of the computer (gleapp/imaging.py, heicreader).

Most tests answer for the decoder themselves, so they run on every computer. The photos
are made here with pillow-heif, whose Pillow opener is never registered: it would answer
in the place of GLEAPP's own."""

from __future__ import annotations

import contextlib
import io
import sqlite3
import threading

import heicreader
import piexif
import pillow_heif
import pytest
from PIL import Image, UnidentifiedImageError

from gleapp import imaging, lava, report
from gleapp.case import Source, open_case
from gleapp.metadata import extract_image
from gleapp.pipeline import heic_decoders, heic_waiting, ingest_sources, process, undecoded

RED = (200, 30, 30)


def _exif() -> bytes:
    return piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"Test", piexif.ImageIFD.Model: b"Cam",
                piexif.ImageIFD.Orientation: 6},
        "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2024:05:06 07:08:09"},
        "GPS": {piexif.GPSIFD.GPSLatitudeRef: b"N",
                piexif.GPSIFD.GPSLatitude: ((10, 1), (30, 1), (0, 1)),
                piexif.GPSIFD.GPSLongitudeRef: b"E",
                piexif.GPSIFD.GPSLongitude: ((20, 1), (15, 1), (0, 1))}})


def _heic(path, color=RED, **kw):
    pillow_heif.from_pillow(Image.new("RGB", (64, 48), color)).save(path, **kw)
    return path


class _Decoder:
    """Answers in the place of heicreader's helpers."""

    def __init__(self, fault=None, part=None):
        self.fault, self.part = fault, part

    def request(self, op, _data, _timeout):
        if isinstance(self.fault, heicreader.Unavailable):
            raise self.fault
        if op == "probe":
            return {}, b""
        if op == "readable" and self.part:
            read, tiles = self.part
            # the left half was read, the right half is missing unless all was read
            row = bytes((*RED, 255)) * 32 + bytes((*RED, 255) if read == tiles else 4) * 32
            return {"mode": "RGBA", "w": 64, "h": 48, "tiles": tiles, "read": read}, row * 48
        if self.fault:
            raise self.fault
        return {"mode": "RGB", "w": 64, "h": 48}, bytes(RED) * 64 * 48

    def close(self):
        pass


@pytest.fixture(name="decoder")
def _decoder(monkeypatch):
    def use(fault=None, part=None):
        monkeypatch.setattr(heicreader, "_helper", _Decoder(fault, part))
    return use


def _case(tmp_path, *files):
    ev = tmp_path / "ev"
    ev.mkdir()
    for i, name in enumerate(files):
        _heic(ev / name, (200, 30, 30 + i), exif=_exif())
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    return case


def _html(case, tmp_path, full_images=True):
    page = report.export_html(case, tmp_path / "r.html", full_images=full_images, maps=False)
    return page.read_text(encoding="utf-8")


NONE = heicreader.Unavailable("no decoder")
CUT = heicreader.CutShort("the file ends early")


def test_the_heif_opener_is_gleapps_own():
    assert Image.OPEN["HEIF"][0] is imaging.HeicImageFile


def test_a_heic_opens_with_its_exif_upright(tmp_path, decoder):
    decoder()
    path = _heic(tmp_path / "a.heic", exif=_exif())
    with Image.open(path) as im:
        assert (im.format, im.size, im.info["heic"]) == ("HEIF", (64, 48), "")
        assert im.getexif()[0x0112] == 1, "the decoder has already turned the photo"
        im.load()
        assert im.getpixel((5, 5)) == RED
        meta = extract_image(path, im)
    assert meta["created_dt"] == "2024-05-06T07:08:09" and meta["camera"] == "Test Cam"
    assert (meta["gps_lat"], meta["gps_lon"]) == (10.5, 20.25)
    path.unlink()               # Windows refuses this while the file is open


def test_an_avif_is_left_to_pillow(decoder):
    def head(major, *others):
        body = b"ftyp" + major + bytes(4) + b"".join(others)
        return (len(body) + 4).to_bytes(4, "big") + body
    ok = imaging._is_heic_head  # pylint: disable=protected-access
    assert ok(head(b"heic", b"mif1")) and ok(head(b"mif1", b"mif1", b"heic"))
    assert ok(head(b"mif1", b"mif1"))
    assert not ok(head(b"avif", b"mif1")) and not ok(head(b"mif1", b"mif1", b"avif"))
    assert not ok(head(b"isom")) and not ok(b"")
    # Pillow asks with 16 bytes, which end before the other brands
    decoder()
    with pytest.raises(UnidentifiedImageError):
        Image.open(io.BytesIO(head(b"mif1", b"mif1", b"avif") + bytes(64)))


@pytest.mark.parametrize("fault", [NONE, CUT])
def test_without_a_decoder_only_the_picture_is_missing(tmp_path, monkeypatch, decoder, fault):
    decoder(fault)
    # a file cut short is found without a decoder, and there is none here either
    monkeypatch.setattr(heicreader, "available", lambda *a: False)
    case = _case(tmp_path, "a_partial.heic", "no_extension")
    try:
        assert heic_waiting(case) == 1, "counted by name"
        assert process(case, workers=2, screen=False).errors == 2
        for row in case.db.iter_files():
            assert row["error"] == imaging.NOT_DECODED and not row["thumb"]
            assert row["md5"] and row["camera"] == "Test Cam"
            assert row["created_dt"] == "2024-05-06T07:08:09"
            assert (row["gps_lat"], row["gps_lon"]) == (10.5, 20.25)
        assert undecoded(case) == (2, 0) and not heic_decoders(case)
        assert [k for k, _ in report.heic_rows(case, False)] == ["HEIC photos not decoded in processing"]

        page = _html(case, tmp_path)
        assert page.count("open the original") == 2 and "open the picture" not in page
        assert page.count(imaging.NOT_DECODED) == 2
        assert len(list((tmp_path / "r_media").iterdir())) == 2

        decoder()                                   # installed since
        assert _html(case, tmp_path).count("open the picture") == 2
        here = "HEIC photos converted for this report by</td><td>" + imaging.heic_decoder()
        assert here in _html(case, tmp_path), "the case has no decoder on record"
        assert process(case, workers=2, screen=False).processed == 2
        for row in case.db.iter_files():
            assert row["thumb"] and row["phash"] and row["error"] is None
        assert undecoded(case) == (0, 0) and heic_waiting(case) == 0
        assert report.heic_rows(case, False) == [
            ("HEIC photos decoded in processing by", imaging.heic_decoder())]
        assert here in _html(case, tmp_path)
        assert here not in _html(case, tmp_path, full_images=False)
        decoder(NONE)                               # the report made on another computer
        assert here not in _html(case, tmp_path)
        assert len(list((tmp_path / "r_media").iterdir())) == 2, "the originals are there"
    finally:
        case.close()


def test_an_older_case_does_not_credit_the_new_decoder(tmp_path, decoder):
    decoder()
    case = _case(tmp_path, "a.heic")
    old, now = "an earlier version of GLEAPP", imaging.heic_decoder()
    try:
        process(case, workers=1, screen=False)
        case.db.conn.execute("DELETE FROM meta WHERE key='heic_decoders'")
        assert heic_decoders(case) == [old]
        process(case, workers=1, screen=False)      # nothing new to draw
        assert heic_decoders(case) == [old]
        later = tmp_path / "later"
        later.mkdir()
        _heic(later / "b.heic", (10, 20, 30))
        ingest_sources(case, [Source(name="later", path=str(later), include_other=True)])
        process(case, workers=1, screen=False)
        assert heic_decoders(case) == [old, now]
        process(case, force=True, workers=1, screen=False)
        assert heic_decoders(case) == [now], "every picture was drawn again"
    finally:
        case.close()


def test_a_jpeg_named_heic_credits_no_decoder(tmp_path):
    case = _case(tmp_path)
    try:
        Image.new("RGB", (64, 48), RED).save(tmp_path / "ev" / "a.heic", "JPEG")
        ingest_sources(case, [Source(name="ev", path=str(tmp_path / "ev"), include_other=True)])
        process(case, workers=1, screen=False)
        assert [bool(r["thumb"]) for r in case.db.iter_files()] == [True]
        assert not heic_decoders(case)
    finally:
        case.close()


def test_a_stopped_run_leaves_the_decoder_on_record(tmp_path, decoder):
    decoder()
    case = _case(tmp_path, *[f"{i}.heic" for i in range(25)])

    def stop(*_a):
        raise KeyboardInterrupt
    try:
        with pytest.raises(KeyboardInterrupt):
            process(case, workers=1, screen=False, progress=stop)
        assert heic_decoders(case) == [imaging.heic_decoder()]
    finally:
        case.close()


def test_a_report_says_what_it_found_damaged_itself(tmp_path, monkeypatch, decoder):
    decoder(NONE)
    monkeypatch.setattr(heicreader, "available", lambda *a: False)
    case = _case(tmp_path, "a.heic")
    damage = f"{imaging.PARTLY_READ}1 of 2 parts could be read. {imaging.STRIPED}"
    try:
        process(case, workers=1, screen=False)
        decoder(CUT, part=(1, 2))                   # the report is written where there is one
        page = _html(case, tmp_path)
        assert imaging.NOT_DECODED in page and page.count(damage) == 1
        lava.export_lava(case, tmp_path / "lava", maps=False)
        with contextlib.closing(sqlite3.connect(tmp_path / "lava" / lava.LAVA_DB_NAME)) as db:
            errors = [e for (e,) in db.execute("SELECT error FROM media_files")]
        assert errors == [f"{imaging.NOT_DECODED} In this report: {damage}"]
    finally:
        case.close()


def test_a_partly_read_photo_is_striped_and_kept_out_of_the_stacks(tmp_path, decoder):
    decoder(CUT, part=(1, 2))
    case = _case(tmp_path, "a.heic", "b.heic")
    try:
        process(case, workers=1, screen=False)
        for row in case.db.iter_files():
            assert row["error"] == ("Damaged photo: 1 of 2 parts could be read. "
                                    "The missing parts are striped.")
            assert row["thumb"] and row["phash"] is None and row["vstack_id"] is None
            with Image.open(case.thumb_dir / row["thumb"]) as im:
                right = im.convert("L").crop((40, 4, 60, 44))
                assert len(set(right.tobytes())) > 10, "stripes, not a plain area"
    finally:
        case.close()


def test_a_photo_whose_parts_were_all_read_counts_as_whole(tmp_path, decoder):
    decoder(CUT, part=(2, 2))
    case = _case(tmp_path, "a.heic")
    try:
        process(case, workers=1, screen=False)
        row = case.db.iter_files()[0]
        assert row["phash"] and row["error"].startswith(imaging.PARTLY_READ)
        assert "each of its 2 parts could be read" in row["error"]
    finally:
        case.close()


def test_a_photo_nothing_can_be_read_of_says_so(tmp_path, decoder):
    decoder(heicreader.HeicReaderError("no picture"))
    path = _heic(tmp_path / "a.heic")
    with pytest.raises(imaging.HeicError) as got:
        imaging.load_any(path)
    assert imaging.describe_failure(path, got.value) == \
        "HEIC photo could not be decoded: no picture"


def test_the_window_says_what_is_missing_and_retries_with_faces(tmp_path, monkeypatch, decoder):
    from gleapp.web import app as appmod
    decoder(NONE)
    monkeypatch.setattr(heicreader, "what_to_install", lambda *a: ["the extension"])
    case = _case(tmp_path, "a.heic")
    process(case, workers=1, screen=True)
    case.close()
    client = appmod.create_app(case.root).test_client()
    assert client.get("/api/heic").get_json()["install"].endswith("install what is not there yet:\nthe extension")
    ctx = client.get("/api/context").get_json()
    assert "1 HEIC photo(s) or HEVC video(s) were not decoded" in ctx["region_warning"] and ctx["retryable"] == 1

    decoder()
    client.post("/api/reprocess-errors")
    for _ in range(100):
        if not client.get("/api/job").get_json()["running"]:
            break
        threading.Event().wait(0.1)
    row = client.get("/api/file/1").get_json()
    assert row["thumb"] and row["skin_ratio"] is not None, "screened, as the case was"
    ctx = client.get("/api/context").get_json()
    assert ctx["retryable"] == 0 and "HEIC" not in (ctx["region_warning"] or "")


def test_a_partly_read_photo_is_not_a_failed_file(tmp_path, decoder):
    from gleapp.web import app as appmod
    decoder(CUT, part=(1, 2))
    case = _case(tmp_path, "a.heic")
    process(case, workers=1, screen=False)
    case.close()
    ctx = appmod.create_app(case.root).test_client().get("/api/context").get_json()
    assert ctx["retryable"] == 0 and ctx["errors"] == 1


@pytest.mark.skipif(not heicreader.available(), reason="this computer has no HEVC decoder")
def test_a_real_decode(tmp_path):
    path = _heic(tmp_path / "a.heic", quality=95)
    for source in (path, io.BytesIO(path.read_bytes())):
        with Image.open(source) as im:
            assert im.size == (64, 48) and im.info["heic"] == ""
            assert all(abs(a - b) < 12 for a, b in zip(im.convert("RGB").getpixel((30, 20)), RED))
