"""A JPEG or PNG that is cut short or damaged is shown as far as it can be read, and its
row and the reports say so (gleapp/imaging.py). Every picture is made here."""

from __future__ import annotations

import io
import struct
import zlib

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from gleapp import imaging, report
from gleapp.case import Source, open_case
from gleapp.pipeline import ingest_sources, process

CUT = imaging.DAMAGED_PICTURE + "the file is cut short"
ZEROS = imaging.DAMAGED_PICTURE + (
    "the end of the file holds only zeros, so part of the picture may be missing.")
KINDS = {
    "plain.jpg": {"format": "JPEG"},
    "progressive.jpg": {"format": "JPEG", "progressive": True},
    "restarts.jpg": {"format": "JPEG", "restart_marker_rows": 1},
    "plain.png": {"format": "PNG"},
}


def _picture(**how) -> bytes:
    """Colors that change everywhere, so that every part of the file is picture data."""
    im = Image.effect_noise((400, 304), 90).convert("RGB")
    im.paste((200, 30, 30), (0, 0, 60, 60))
    out = io.BytesIO()
    im.save(out, **how)
    return out.getvalue()


def _note(tmp_path, name: str, data: bytes) -> str | None:
    path = tmp_path / name
    path.write_bytes(data)
    im = imaging.load_any(path)
    assert im.size == (400, 304)
    return im.info.get(imaging.CUT_NOTE)


@pytest.mark.parametrize("name", KINDS)
def test_a_picture_that_ends_early_has_a_note(tmp_path, name):
    data = _picture(**KINDS[name])
    note = _note(tmp_path, name, data[:len(data) // 2])
    assert note.startswith(CUT)
    if name != "progressive.jpg":            # its scans each cover the whole picture
        assert 40 <= int(note.split("about ")[1].split("%")[0]) <= 50, note
    assert _note(tmp_path, name, data[:len(data) * 98 // 100]).startswith(CUT)


@pytest.mark.parametrize("name", KINDS)
def test_a_whole_picture_has_no_note(tmp_path, name):
    data = _picture(**KINDS[name])
    end = 12 if name.endswith(".png") else 2
    assert data[-end:] in (b"\xff\xd9", b"\0\0\0\0IEND\xaeB`\x82")
    for what, whole in {"as saved": data, "zeros behind it": data + bytes(5000),
                        "more behind it": data + bytes(500) + b"more",
                        "more and zeros behind it": data + b"more" + bytes(5000)}.items():
        assert _note(tmp_path, name, whole) is None, what
    for what, whole in {"no end mark": data[:-end],
                        "zeros for an end mark": data[:-end] + bytes(5000),
                        "a few zeros for it": data[:-end] + bytes(9)}.items():
        assert _note(tmp_path, name, whole) == (
            None if name.endswith(".png") else imaging.NO_END_MARK), what


def test_a_jpeg_that_lacks_its_last_bytes_has_a_note(tmp_path):
    """Too few for the comparison to always show it."""
    data = _picture(format="JPEG")
    for less in range(3, 40):
        note = _note(tmp_path, "a.jpg", data[:-less])
        assert note == imaging.NO_END_MARK or note.startswith(CUT), less


def test_a_jpeg_cut_exactly_between_two_scans_has_a_note(tmp_path):
    data = _picture(format="JPEG", progressive=True)
    scans = [at for at in range(len(data)) if data[at:at + 2] == b"\xff\xda"]
    assert len(scans) > 4
    for at in scans[1:]:
        cut = data.rindex(b"\xff\xc4", 0, at)          # the table in front of the scan
        assert _note(tmp_path, "a.jpg", data[:cut]).startswith(CUT)


@pytest.mark.parametrize("how", [{"restart_marker_rows": 1}, {"restart_marker_blocks": 1},
                                 {"restart_marker_blocks": 60},      # few: the last is number 6
                                 {"restart_marker_rows": 1, "progressive": True}])
def test_a_jpeg_cut_exactly_before_a_restart_marker_has_a_note(tmp_path, how):
    data = _picture(format="JPEG", **how)
    marks = [at for at in range(data.index(b"\xff\xda"), len(data))
             if data[at] == 0xFF and 0xD0 <= data[at + 1] <= 0xD7]
    assert len(marks) > 6
    for at in marks[::len(marks) // 15 + 1] + marks[-8:]:
        assert _note(tmp_path, "a.jpg", data[:at]).startswith(CUT), at


def test_a_scan_header_that_names_no_values(tmp_path):
    """Some programs write zeros where a JPEG that is not progressive has 0 to 63."""
    data = _picture(format="JPEG", restart_marker_blocks=4)
    at = data.index(b"\xff\xda")
    at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
    assert data[at - 3:at] == b"\0\x3f\0"
    data = data[:at - 3] + bytes(3) + data[at:]
    assert _note(tmp_path, "a.jpg", data) is None
    assert _note(tmp_path, "a.jpg", data[:-2]) == imaging.NO_END_MARK


@pytest.mark.parametrize("size", [(4000, 16), (4000, 8), (900, 60)])
def test_a_low_picture_is_measured_along_its_lines(tmp_path, size):
    out = io.BytesIO()
    Image.effect_noise(size, 90).convert("RGB").save(out, "JPEG")
    path = tmp_path / "a.jpg"
    path.write_bytes(out.getvalue()[:len(out.getvalue()) * 3 // 4])
    note = imaging.load_any(path).info[imaging.CUT_NOTE]
    assert 65 <= int(note.split("about ")[1].split("%")[0]) <= 78, note


def test_an_even_area_stored_as_zeros_is_no_damage(tmp_path):
    for _ in range(500):                 # until the last byte needs no filling up with ones
        im = Image.new("L", (800, 800), 128)
        im.paste(Image.effect_noise((64, 64), 90), (0, 0))
        out = io.BytesIO()
        im.save(out, "JPEG", optimize=True)
        whole = out.getvalue()[:-2]
        if whole.endswith(bytes(64)):
            break
    assert whole.endswith(bytes(64))
    path = tmp_path / "a.jpg"
    path.write_bytes(whole)
    assert imaging.load_any(path).info[imaging.CUT_NOTE] == imaging.NO_END_MARK
    # filled up with zeros, which cannot be told from those of the area
    path.write_bytes(whole + bytes(4096))
    assert imaging.load_any(path).info[imaging.CUT_NOTE] == ZEROS
    path.write_bytes(whole[:-200])
    assert imaging.load_any(path).info[imaging.CUT_NOTE].startswith(imaging.DAMAGED_PICTURE)


def test_a_picture_whose_end_is_empty_says_that(tmp_path):
    data = _picture(format="JPEG")
    half = len(data) // 2
    note = _note(tmp_path, "a.jpg", data[:half] + bytes(len(data) - half))
    assert note == ZEROS


def test_a_png_with_an_error_in_its_data(tmp_path):
    data = bytearray(_picture(format="PNG"))
    half = len(data) // 2
    data[half:half + 60] = bytes(b ^ 0x5A for b in data[half:half + 60])
    note = _note(tmp_path, "a.png", bytes(data))
    assert note == imaging.DAMAGED_PICTURE + "its data has an error, so part of it can be wrong."


def test_a_png_line_its_decoder_refuses(tmp_path):
    """Every line is there and the checksums are right, and one names no known filter."""
    im = Image.effect_noise((400, 304), 90)
    raw = b"".join(bytes([9 * (y == 150)]) + im.crop((0, y, 400, y + 1)).tobytes()
                   for y in range(304))
    data = b"\x89PNG\r\n\x1a\n"
    for kind, body in ((b"IHDR", struct.pack(">IIBBBBB", 400, 304, 8, 0, 0, 0, 0)),
                       (b"IDAT", zlib.compress(raw)), (b"IEND", b"")):
        data += len(body).to_bytes(4, "big") + kind + body
        data += zlib.crc32(kind + body).to_bytes(4, "big")
    assert _note(tmp_path, "a.png", data) == (
        imaging.DAMAGED_PICTURE + "only part of it could be read.")


def test_the_text_of_a_png_is_not_taken_for_a_note(tmp_path):
    info = PngInfo()
    info.add_text("gleapp cut", "Damaged picture: no")
    assert _note(tmp_path, "a.png", _picture(format="PNG", pnginfo=info)) is None


@pytest.mark.parametrize("failing", ["_ends_in_its_mark", "_jpeg_cut"])
def test_a_file_that_can_no_longer_be_read_is_not_called_damaged(
        tmp_path, monkeypatch, failing):
    def gone(*_args):
        raise PermissionError("the drive is gone")
    monkeypatch.setattr(imaging, failing, gone)
    data = _picture(format="JPEG")
    if failing == "_jpeg_cut":
        data = data[:-2] + bytes(100)
    assert _note(tmp_path, "a.jpg", data) == imaging.NOT_CHECKED + "PermissionError."


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGBA", "I;16"])
def test_the_lines_of_every_kind_of_png_are_counted(tmp_path, mode):
    im = Image.new(mode, (61, 40))
    path = tmp_path / "a.png"
    im.save(path)
    assert imaging._png_cut(path) == ""  # pylint: disable=protected-access


@pytest.mark.parametrize("keep, much", [(1.0, None), (0.5, "about 50%"), (0.0, "less than 1%")])
def test_a_cut_png_made_for_the_iphone(tmp_path, keep, much):
    lines = zlib.compressobj(0, wbits=-15)
    raw = b"".join(b"\0" + bytes((10, 20, 200)) * 40 for _ in range(40))
    packed = lines.compress(raw[:int(len(raw) * keep)]) + lines.flush()
    path = tmp_path / "a.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(
        len(body).to_bytes(4, "big") + kind + body + bytes(4) for kind, body in (
            (b"CgBI", bytes(4)), (b"IHDR", struct.pack(">IIBBBBB", 40, 40, 8, 2, 0, 0, 0)),
            (b"IDAT", packed), (b"IEND", b""))))
    im = imaging.load_any(path)
    assert im.info.get(imaging.CUT_NOTE) == (much and f"{CUT}, {much} of the picture is in it.")
    assert im.getpixel((5, 5)) == ((200, 20, 10) if keep else (0, 0, 0))


def test_a_large_picture_is_compared_at_an_eighth(tmp_path, monkeypatch):
    monkeypatch.setattr(imaging, "_WHOLE_TWICE", 1000)
    data = _picture(format="JPEG")
    assert _note(tmp_path, "a.jpg", data[:len(data) // 2]).startswith(CUT)
    assert _note(tmp_path, "a.jpg", data[:-2]) == imaging.NO_END_MARK


def test_a_jpeg_without_an_end_mark_says_so_and_is_no_failed_file(tmp_path, monkeypatch):
    """A large progressive one: an eighth of its size does not show that detail is missing."""
    monkeypatch.setattr(imaging, "_WHOLE_TWICE", 1000)
    ev = tmp_path / "ev"
    ev.mkdir()
    data = _picture(format="JPEG", progressive=True)
    (ev / "a.jpg").write_bytes(data[:-200])              # inside the last scan
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    process(case, workers=1)
    [row] = case.db.iter_files()
    assert row["error"] == imaging.NO_END_MARK and row["thumb"]
    page = report.export_html(case, tmp_path / "r.html", full_images=False, maps=False)
    assert imaging.NO_END_MARK in page.read_text(encoding="utf-8")
    case.close()

    from gleapp.web import app as appmod
    ctx = appmod.create_app(case.root).test_client().get("/api/context").get_json()
    assert ctx["retryable"] == 0, "a second look finds the same"


def test_the_case_and_the_reports_say_it(tmp_path):
    ev = tmp_path / "ev"
    ev.mkdir()
    data = _picture(format="JPEG")
    (ev / "a.jpg").write_bytes(data[:len(data) // 2])
    case = open_case(tmp_path / "case", create=True, examiner="t")
    ingest_sources(case, [Source(name="ev", path=str(ev), include_other=True)])
    process(case, workers=1)
    [row] = case.db.iter_files()
    assert row["error"].startswith(CUT) and row["thumb"] and row["phash"] and row["md5"]
    assert (ev / "a.jpg").read_bytes() == data[:len(data) // 2]
    page = report.export_html(case, tmp_path / "r.html", full_images=False, maps=False)
    assert row["error"] in page.read_text(encoding="utf-8")
    case.close()

    from gleapp.web import app as appmod
    ctx = appmod.create_app(case.root).test_client().get("/api/context").get_json()
    assert ctx["retryable"] == 0 and ctx["errors"] == 1, "noted, not a failed file"
