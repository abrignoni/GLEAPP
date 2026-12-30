"""Pictures above the limit of gleapp/imaging.py. The limit is lowered, so the pictures
made here are small."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from gleapp import imaging, lava, report
from gleapp.case import Source, open_case
from gleapp.hashing import hamming
from gleapp.pipeline import ingest_sources, process

FULL, SHOWN = (800, 600), (100, 75)


@pytest.fixture(name="lowered")
def _lowered(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50_000)


def _picture() -> Image.Image:
    im = Image.new("RGB", FULL, (200, 30, 30))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 399, 199), fill=(30, 30, 200))
    draw.ellipse((420, 220, 780, 580), fill=(240, 240, 90))
    return im


def _case(tmp_path, **files):
    """A case over files made by ``files``: a name ("a_jpg" is a.jpg) and how to save it."""
    ev = tmp_path / "ev"
    ev.mkdir()
    for name, save in files.items():
        _picture().save(ev / name.replace("_", "."), **save)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    process(case, workers=1, screen=True)
    return case, next(iter(case.db.iter_files()))


def _turned() -> bytes:
    exif = Image.Exif()
    exif[0x0112] = 6
    return exif.tobytes()


@pytest.mark.usefixtures("lowered")
def test_a_jpeg_above_the_limit_is_shown_reduced(tmp_path):
    case, row = _case(tmp_path, a_jpg={"exif": _turned()})
    assert row["error"] is None and row["thumb"] and row["skin_ratio"] is not None
    assert (row["width"], row["height"]) == FULL[::-1], "its own size, turned"

    text = "Shown at 75 x 100 of 600 x 800 pixels"
    page = report.export_html(case, tmp_path / "r.html", full_images=True, maps=False)
    assert text in page.read_text(encoding="utf-8")
    sizes = {}
    for p in page.parent.rglob("1_a*.jpg"):
        with Image.open(p) if p.name.endswith("view.jpg") else imaging.open_image(p) as im:
            sizes[p.name] = im.info.get(imaging.FULL_SIZE, im.size)
    assert sizes == {"1_a.jpg": FULL, "1_a.view.jpg": SHOWN[::-1]}, "the original is there too"
    for name in sizes:
        assert name in page.read_text(encoding="utf-8")
    case.close()

    from gleapp.web import app as appmod
    client = appmod.create_app(case.root).test_client()
    got = client.get("/api/file/1").get_json()
    assert got["shown"] == text and got["shown_note"] == imaging.REDUCED_NOTE
    with Image.open(io.BytesIO(client.get("/view/1").data)) as im:
        assert im.size == SHOWN[::-1]


@pytest.mark.usefixtures("lowered")
def test_the_reduced_picture_groups_with_the_whole(tmp_path):
    row = _case(tmp_path, a_jpg={})[1]
    from gleapp.hashing import perceptual_hashes
    whole = perceptual_hashes(_picture())
    assert hamming(row["phash"], whole["phash"]) <= 6 and hamming(row["dhash"], whole["dhash"]) <= 8


@pytest.mark.usefixtures("lowered")
@pytest.mark.parametrize("size", [(800, 600), (801, 600), (800, 601), (799, 607), (807, 599)])
def test_the_reduced_size_is_the_one_stated(tmp_path, size):
    _picture().resize(size).save(tmp_path / "a.jpg")
    with imaging.load_any(tmp_path / "a.jpg") as im:
        assert im.size == imaging.shown_size(*size) and im.info[imaging.FULL_SIZE] == size


def test_a_jpeg_below_the_limit_is_decoded_whole(tmp_path):
    case, row = _case(tmp_path, a_jpg={})
    assert (row["width"], row["height"]) == FULL
    with imaging.load_any(row["path"]) as im:
        assert im.size == FULL and imaging.FULL_SIZE not in im.info
    case.close()
    from gleapp.web import app as appmod
    client = appmod.create_app(case.root).test_client()
    assert "shown" not in client.get("/api/file/1").get_json()
    assert client.get("/view/1").data == (tmp_path / "ev" / "a.jpg").read_bytes()


@pytest.mark.usefixtures("lowered")
@pytest.mark.parametrize("name", ["a_png", "a_tif", "a_gif", "a_bmp", "a_webp"])
def test_another_format_above_the_limit_says_so(tmp_path, name):
    row = _case(tmp_path, **{name: {}})[1]
    assert row["error"] == "Too large to show: 480,000 pixels."
    assert row["md5"] and row["sha256"] and not row["thumb"]


@pytest.mark.usefixtures("lowered")
@pytest.mark.parametrize("fmt, suffix", [("JPEG", ".jpg"), ("PNG", "")])
def test_the_report_takes_a_large_picture_without_an_extension(tmp_path, fmt, suffix):
    case, _row = _case(tmp_path, a={"format": fmt})
    page = report.export_html(case, tmp_path / "r.html", full_images=True, maps=False)
    assert list(page.parent.rglob(f"1_a{suffix}")), "the original is in the report"


@pytest.mark.usefixtures("lowered")
def test_the_lava_export_takes_a_large_heic(tmp_path, monkeypatch):
    """What it cannot convert is placed as it is."""
    monkeypatch.setattr(imaging, "_decode_heic", lambda _data: (_picture(), ""))
    monkeypatch.setattr(imaging, "heic_exif", lambda _source: None)
    ev = tmp_path / "ev"
    ev.mkdir()
    (ev / "a.heic").write_bytes(b"\0\0\0\x18ftypheic\0\0\0\0heicmif1" + bytes(200))
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    process(case, workers=1, screen=False)
    lava.export_lava(case, tmp_path / "out")
    placed = {p.read_bytes() for p in (tmp_path / "out").rglob("*.heic")}
    assert placed == {(ev / "a.heic").read_bytes()}
