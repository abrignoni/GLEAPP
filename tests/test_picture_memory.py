"""Pictures that need too much memory to decode (gleapp/imaging.py). The memory of the
computer is lowered, so the pictures made here are small."""

from __future__ import annotations

import io
import threading
import time

import pillow_heif
import pytest
from PIL import Image

from gleapp import imaging, lava, pipeline, report
from gleapp.case import Source, open_case
from gleapp.pipeline import ingest_sources, process

SIZE = (800, 600)
XMP = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
       b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description '
       b'xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="10,30.0N" '
       b'exif:GPSLongitude="20,15.0E"/></rdf:RDF></x:xmpmeta>')


@pytest.fixture(name="memory")
def _memory(monkeypatch):
    def use(size):
        monkeypatch.setattr(imaging, "computer_memory", lambda: size)
    return use


def _exif() -> bytes:
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0112] = "Test", "Cam", 6
    return exif.tobytes()


def _write(path, xmp=b"", **save):
    path.parent.mkdir(exist_ok=True)
    im = Image.linear_gradient("L").resize(SIZE).convert("RGB")
    if path.suffix == ".heic":
        pillow_heif.from_pillow(im).save(path, **save)
    else:
        im.save(path, **save)
    if xmp:                                       # an older Pillow does not write it
        xmp = b"http://ns.adobe.com/xap/1.0/\0" + xmp
        data = path.read_bytes()
        path.write_bytes(data[:2] + b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp + data[2:])
    return path


def _case(tmp_path, **process_kw):
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(tmp_path / "ev"), include_other=True)])
    process(case, **{"workers": 1, "screen": False, **process_kw})
    return case


def _one(case):
    return next(iter(case.db.iter_files()))


@pytest.mark.parametrize("name, save", [
    ("a.jpg", {"exif": _exif(), "xmp": XMP}), ("a.jpg", {"exif": _exif(), "progressive": True}),
    ("a.png", {"exif": _exif()}), ("a.tif", {"exif": _exif()}), ("a.webp", {"exif": _exif()}),
    ("a.heic", {"exif": _exif()})])
def test_a_picture_that_needs_too_much_is_not_decoded(tmp_path, memory, monkeypatch, name, save):
    path = _write(tmp_path / "ev" / name, **save)
    memory(1_000_000)
    for cls in (Image.Image, imaging.ImageFile.ImageFile):
        monkeypatch.setattr(cls, "load", lambda self: pytest.fail("decoded"))
    monkeypatch.setattr(imaging, "_decode_heic", lambda _data: pytest.fail("decoded"))
    case = _case(tmp_path)
    row = _one(case)
    assert row["error"] == "Not shown: needs about 1 GB of memory." and not row["thumb"]
    assert row["md5"] and row["sha1"] and row["sha256"] and row["camera"] == "Test Cam"
    # pillow-heif writes the turn beside the Exif, or leaves it out: the size is the photo's own
    assert {row["width"], row["height"]} == set(SIZE)
    if name != "a.heic":
        assert (row["width"], row["height"]) == SIZE[::-1], "turned, as a decoded one is"
    if "xmp" in save:
        assert (row["gps_lat"], row["gps_lon"]) == (10.5, 20.25)

    page = report.export_html(case, tmp_path / "r.html", full_images=True, maps=False)
    text = page.read_text(encoding="utf-8")
    assert row["error"] in text and "at most three quarters of the memory" in text
    assert [p.read_bytes() for p in page.parent.rglob(f"1_a{path.suffix}")] == [path.read_bytes()]
    lava.export_lava(case, tmp_path / "out")
    assert path.read_bytes() in {p.read_bytes() for p in (tmp_path / "out").rglob(f"*{path.suffix}")}
    case.close()

    from gleapp.web import app as appmod
    client = appmod.create_app(case.root).test_client()
    assert client.get("/api/file/1").get_json()["error_note"] == imaging.MEMORY_NOTE


def test_a_retry_on_a_larger_computer_fills_it_in(tmp_path, memory):
    _write(tmp_path / "ev" / "a.jpg")
    memory(1_000_000)
    case = _case(tmp_path)
    assert _one(case)["error"].startswith(imaging.NOT_SHOWN)
    memory(64_000_000_000)
    process(case, where="error IS NOT NULL", force=True, workers=1, screen=False)
    row = _one(case)
    assert row["error"] is None and row["thumb"] and row["phash"]


def test_a_computer_that_does_not_say_its_memory_decodes(tmp_path, memory):
    _write(tmp_path / "ev" / "a.jpg")
    memory(0)
    assert _one(_case(tmp_path))["thumb"]


def test_this_computer_says_its_memory():
    assert imaging.computer_memory() > 1_000_000_000


def test_a_reduced_jpeg_in_several_scans_is_asked_too(tmp_path, memory, monkeypatch):
    """An eighth of the picture is not an eighth of the memory."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50_000)
    _write(tmp_path / "ev" / "a.jpg")
    _write(tmp_path / "ev" / "b.jpg", progressive=True)
    memory(1_500_000)
    case = _case(tmp_path)
    rows = {r["orig_name"] or r["path"][-5:]: r for r in case.db.iter_files()}
    assert rows["a.jpg"]["thumb"] and not rows["a.jpg"]["error"]
    assert rows["b.jpg"]["error"].startswith(imaging.NOT_SHOWN) and not rows["b.jpg"]["thumb"]
    assert (rows["b.jpg"]["width"], rows["b.jpg"]["height"]) == SIZE


def test_the_viewer_and_the_report_ask_on_their_own_computer(tmp_path, memory, monkeypatch):
    """The case was processed on a computer with more memory."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50_000)
    path = _write(tmp_path / "ev" / "a.jpg", progressive=True)
    memory(64_000_000_000)
    case = _case(tmp_path)
    assert _one(case)["thumb"]
    memory(1_500_000)
    page = report.export_html(case, tmp_path / "r.html", full_images=True, maps=False)
    assert [p.read_bytes() for p in page.parent.rglob("1_a*")] == [path.read_bytes()]
    case.close()
    from gleapp.web import app as appmod
    got = appmod.create_app(case.root).test_client().get("/view/1")
    assert got.status_code == 415 and b"needs about 1 GB of memory" in got.data


def test_lava_does_not_convert_a_heic_that_needs_too_much(tmp_path, memory, monkeypatch):
    path = _write(tmp_path / "a.heic")
    monkeypatch.setattr(imaging, "_decode_heic", lambda _data: pytest.fail("decoded"))
    memory(1_000_000)
    assert lava._heif_to_jpeg(path) is None      # pylint: disable=protected-access


def test_an_iphone_png_is_asked_too(tmp_path, memory):
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    packer = zlib.compressobj(wbits=-15)
    path = tmp_path / "a.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"CgBI", bytes(4))
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", 80, 60, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", packer.compress(bytes(321 * 60)) + packer.flush())
                     + chunk(b"IEND", b""))
    assert imaging.load_any(path).size == (80, 60)
    memory(100_000)
    with pytest.raises(imaging.TooMuchMemory):
        imaging.load_any(path)


def _needed(data: bytes) -> float:
    with imaging.open_header(io.BytesIO(data)) as im:
        back = im.fp.tell()
        need = imaging.memory_needed(im)
        assert im.fp.tell() == back
        return need


@pytest.mark.parametrize("sampling, a_pixel, whole", [("4:2:0", 3, 8), ("4:2:2", 4, 8), ("4:4:4", 6, 10)])
def test_what_a_jpeg_needs(monkeypatch, sampling, a_pixel, whole):
    """In several scans it is held whole, at two bytes for each sample, beside the picture."""
    def jpeg(**kw):
        out = io.BytesIO()
        Image.new("RGB", SIZE).save(out, "JPEG", subsampling=sampling, **kw)
        return out.getvalue()
    pixels, reduced = SIZE[0] * SIZE[1], 100 * 75
    baseline, progressive = jpeg(), jpeg(progressive=True)
    # one that stores its colors one by one: its first scan names one of the three
    by_color = bytearray(baseline)
    by_color[by_color.index(b"\xff\xda") + 4] = 1

    assert _needed(baseline) == pixels * 8
    assert _needed(progressive) == _needed(by_color) == pixels * whole
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50_000)
    assert _needed(baseline) == reduced * 8
    assert _needed(progressive) == _needed(by_color) == pixels * a_pixel + reduced * 4


def test_the_size_a_heic_states(tmp_path):
    data = _write(tmp_path / "a.heic").read_bytes()
    assert imaging.heic_size(data) == SIZE
    for cut in range(0, len(data), 7):           # damaged ones must not raise
        imaging.heic_size(data[:cut])
    assert imaging.heic_size(data[:40]) is None


def _box(kind, *parts):
    body = b"".join(parts)
    return (8 + len(body)).to_bytes(4, "big") + kind + body


@pytest.mark.parametrize("wide", [False, True])
def test_the_size_is_of_the_picture_that_is_shown(wide):
    """A larger one beside it, turned another way, does not count."""
    n = 4 if wide else 2
    held = [_box(b"ispe", bytes(4), (9000).to_bytes(4, "big"), (7000).to_bytes(4, "big")),
            _box(b"ispe", bytes(4), (800).to_bytes(4, "big"), (600).to_bytes(4, "big")),
            _box(b"irot", b"\1"), _box(b"irot", b"\0")]
    # the version says how long the number of an item is, the flags that of a property
    def entry(item, *its):
        return (item.to_bytes(n, "big") + bytes([len(its)])
                + b"".join((i | 0x8000).to_bytes(2, "big") if wide else bytes([i | 0x80])
                           for i in its))
    whose = _box(b"ipma", bytes([wide, 0, 0, wide]), (2).to_bytes(4, "big"),
                 entry(1, 1, 4), entry(2, 2, 3))
    data = _box(b"ftyp", b"heic") + _box(
        b"meta", bytes(4), _box(b"pitm", bytes([wide, 0, 0, 0]), (2).to_bytes(n, "big")),
        _box(b"iprp", _box(b"ipco", *held), whose))
    assert imaging.heic_size(data) == (600, 800)


def test_a_picture_in_a_snapchat_bundle_says_so_too(tmp_path, memory, monkeypatch):
    from gleapp import lzc
    data = _write(tmp_path / "a.jpg").read_bytes()
    small = _write(tmp_path / "b.jpg", quality=20).read_bytes()
    with Image.open(io.BytesIO(small)) as im:
        im.resize((100, 100)).save(tmp_path / "b.jpg")
    small = (tmp_path / "b.jpg").read_bytes()
    monkeypatch.setattr(lzc, "_embedded_media",
                        lambda _p: iter([("image", "jpg", small), ("image", "jpg", data)]))
    (tmp_path / "ev").mkdir()
    (tmp_path / "ev" / "c.jpg").write_bytes(lzc.LZC_MAGIC + bytes(64))
    memory(1_000_000)
    assert _one(_case(tmp_path))["error"] == "Not shown: needs about 1 GB of memory."


def test_a_heic_above_the_limit_is_refused_before_its_decode(tmp_path, monkeypatch):
    path = _write(tmp_path / "a.heic")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 50_000)
    monkeypatch.setattr(imaging, "_decode_heic", lambda _data: pytest.fail("decoded"))
    with pytest.raises(Image.DecompressionBombError) as got:
        imaging.load_any(path)
    assert imaging.describe_failure(path, got.value) == "Too large to show: 480,000 pixels."


def test_very_large_pictures_are_processed_one_at_a_time(tmp_path, monkeypatch):
    for i in range(6):
        _write(tmp_path / "ev" / f"{i}.jpg", quality=50 + i)
    monkeypatch.setattr(imaging, "_ALONE_PIXELS", 1000)
    lock, now, most = threading.Lock(), [0], [0]
    real = pipeline.perceptual_hashes

    def hashes(im):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.05)
        with lock:
            now[0] -= 1
        return real(im)
    monkeypatch.setattr(pipeline, "perceptual_hashes", hashes)
    case = _case(tmp_path, workers=4)
    assert most[0] == 1 and all(r["thumb"] for r in case.db.iter_files())


def test_screening_in_strips_is_the_same_as_whole(monkeypatch):
    """A very large picture is converted some rows at a time: no row may be lost or judged
    twice, also when the last strip has one."""
    # pylint: disable=no-member
    import cv2
    import numpy as np
    from gleapp import detect
    monkeypatch.setattr(detect, "_ROWS", 16)
    rng = np.random.default_rng(1)
    for height in (1, 2, 15, 16, 17, 31, 32, 33, 100):
        for mode in ("RGB", "RGBA", "L", "P", "CMYK"):
            im = Image.fromarray(rng.integers(0, 255, (height, 23, 3), dtype=np.uint8)).convert(mode)
            whole = cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2BGR)
            assert np.array_equal(detect._to_cv(im), whole)      # pylint: disable=protected-access
            masks = [cv2.inRange(cv2.cvtColor(whole, to), low, high) for to, low, high in (
                (cv2.COLOR_BGR2HSV, (0, 30, 60), (25, 170, 255)),
                (cv2.COLOR_BGR2YCrCb, (0, 135, 85), (255, 180, 135)))]
            assert detect.skin_ratio(im) == round(float((masks[0] & masks[1] > 0).mean()), 4)


def test_three_quarters_of_the_memory(tmp_path, memory):
    path = _write(tmp_path / "a.png")                 # 480,000 pixels at 8 bytes
    memory(5_200_000)
    assert imaging.load_any(path).size == SIZE and not imaging.refusal(path)
    memory(5_100_000)
    assert imaging.refusal(path).startswith(imaging.NOT_SHOWN)
