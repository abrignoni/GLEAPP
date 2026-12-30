"""A picture whose Exif or color profile is damaged keeps its thumbnail, its hashes and
its XMP (gleapp/imaging.py, gleapp/metadata.py). Every picture is made here."""

from __future__ import annotations

import io
import zlib

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from gleapp import imaging, report
from gleapp.case import Source, open_case
from gleapp.metadata import extract_image
from gleapp.pipeline import ingest_sources, process

SIZE = (64, 48)
XMP = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
       'exif:GPSLatitude="10,30.0N" exif:GPSLongitude="20,15.0E" '
       'exif:DateTimeOriginal="2024-05-06T07:08:09"/></rdf:RDF></x:xmpmeta>')


def _picture() -> Image.Image:
    im = Image.new("RGB", SIZE, (200, 30, 30))
    im.paste((30, 30, 200), (0, 0, 32, 24))
    return im


def _exif() -> bytes:
    exif = Image.Exif()
    exif[0x0110] = "Test Cam"
    exif[0x0112] = 6
    exif[0x0131] = "a program with a name long enough to be read as numbers"
    return exif.tobytes()


def _bad_header(raw: bytes) -> bytes:
    return raw[:6] + b"XX" + raw[8:]


def _bad_type(raw: bytes) -> bytes:
    """The model says it holds decimals: it reads, and cannot be written back."""
    at = raw.index(bytes.fromhex("01100002"))
    return raw[:at] + bytes.fromhex("0110000b") + raw[at + 4:]


def _png_text(path):
    info = PngInfo()
    info.add_text("Raw profile type exif", "\nexif\n      4\nzzzz\n", zip=True)
    info.add_itxt("XML:com.adobe.xmp", XMP)
    _picture().save(path, pnginfo=info)


def _png(path):
    info = PngInfo()
    info.add_itxt("XML:com.adobe.xmp", XMP)
    _picture().save(path, exif=_bad_header(_exif()), pnginfo=info)


def _jpeg(path):
    _picture().save(path, "JPEG", quality=95, exif=_bad_header(_exif()))
    raw, xmp = path.read_bytes(), b"http://ns.adobe.com/xap/1.0/\0" + XMP.encode()
    path.write_bytes(raw[:2] + b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp + raw[2:])


def _webp(path):
    _picture().save(path, "WEBP", lossless=True, exif=_bad_header(_exif()), xmp=XMP.encode())


DAMAGED = {"text.png": _png_text, "chunk.png": _png, "a.jpg": _jpeg, "a.webp": _webp}


@pytest.mark.parametrize("name", DAMAGED)
def test_the_picture_is_processed_and_the_xmp_read(tmp_path, name):
    ev = tmp_path / "ev"
    ev.mkdir()
    DAMAGED[name](ev / name)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    process(case, workers=1, screen=True)
    [row] = case.db.iter_files()
    assert row["thumb"] and row["phash"] and row["skin_ratio"] is not None
    assert (row["width"], row["height"]) == SIZE
    assert (row["gps_lat"], row["gps_lon"]) == (10.5, 20.25)
    assert row["created_dt"] == "2024-05-06T07:08:09"
    assert row["error"] == imaging.DAMAGED_EXIF
    page = report.export_html(case, tmp_path / "r.html", full_images=False, maps=False)
    assert imaging.DAMAGED_EXIF in page.read_text(encoding="utf-8")
    case.close()

    from gleapp.web import app as appmod
    ctx = appmod.create_app(case.root).test_client().get("/api/context").get_json()
    assert ctx["retryable"] == 0 and ctx["errors"] == 1, "noted, not a failed file"


@pytest.mark.parametrize("name", DAMAGED)
def test_the_details_are_read_without_a_decoded_picture(tmp_path, name):
    DAMAGED[name](tmp_path / name)
    meta = extract_image(tmp_path / name)
    assert (meta["width"], meta["height"]) == SIZE and meta["gps_lat"] == 10.5


@pytest.mark.parametrize("suffix", [".png", ".jpg", ".webp"])
def test_a_readable_orientation_is_used(tmp_path, suffix):
    """Only writing the Exif back fails, which nobody asked for."""
    path = tmp_path / f"a{suffix}"
    _picture().save(path, exif=_bad_type(_exif()))
    im = imaging.load_any(path)
    assert im.size == (48, 64) and imaging.EXIF_NOTE not in im.info
    assert imaging.to_web_jpeg(path, tmp_path / "view.jpg")
    with Image.open(tmp_path / "view.jpg") as shown:
        assert shown.size == (48, 64) and not shown.getexif()

    from gleapp.media import make_image_thumb
    with Image.open(tmp_path / make_image_thumb(path, tmp_path, im)) as thumb:
        assert thumb.size == (48, 64), "turned once"


def test_a_sound_exif_leaves_no_note(tmp_path):
    _picture().save(tmp_path / "a.jpg", exif=_exif())
    im = imaging.load_any(tmp_path / "a.jpg")
    assert im.size == (48, 64) and imaging.EXIF_NOTE not in im.info
    assert extract_image(tmp_path / "a.jpg", im)["camera"] == "Test Cam"


@pytest.mark.parametrize("body", [b"profile\0\x07no profile", b"profile\0", b""],
                         ids=["unknown method", "cut short", "empty"])
@pytest.mark.parametrize("at", [33, -12], ids=["before the pixels", "after them"])
def test_a_damaged_color_profile_does_not_cost_the_picture(tmp_path, at, body):
    buf = io.BytesIO()
    _picture().save(buf, "PNG")
    raw, chunk = buf.getvalue(), b"iCCP" + body
    chunk = len(body).to_bytes(4, "big") + chunk + zlib.crc32(chunk).to_bytes(4, "big")
    path = tmp_path / "a.png"
    path.write_bytes(raw[:at] + chunk + raw[at:])
    im = imaging.load_any(path)
    assert im.tobytes() == _picture().tobytes() and imaging.EXIF_NOTE not in im.info


def test_a_sound_color_profile_is_kept(tmp_path):
    """Pillow writes it into a PNG made from the picture."""
    _picture().save(tmp_path / "a.png", icc_profile=b"a wide color profile")
    assert imaging.to_web_png(tmp_path / "a.png", tmp_path / "b.png")
    with Image.open(tmp_path / "b.png") as im:
        assert im.info["icc_profile"] == b"a wide color profile"
