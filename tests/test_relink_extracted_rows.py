"""A relink checks the evidence, not what the case extracted from it (issue 372).

The pictures read out of a document in a source, and the members of an archive
nested in it, are rows of that source with a ``container_id`` and a path such as
``report.pdf/p0001_x.jpg``. Their bytes live under the case. A relink of a zip, a
tar or a disk image looked each of them up in the evidence and refused the move
("not in the archive"), so a source with documents opened could not be relinked.
Logical evidence already skipped them (``_verify_logical(skip_nested=True)``).
"""

from __future__ import annotations

import io
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from gleapp import archive
from gleapp.case import open_case, parse_source_spec
from gleapp.pipeline import ingest_sources, process

sys.path.insert(0, str(Path(__file__).parent))
from fatwriter import build_fat32                      # pylint: disable=import-error,wrong-import-position

pytest.importorskip("pypdf")


def _pdf_bytes() -> bytes:
    """Two pages: a JPEG and a palette image."""
    buf = io.BytesIO()
    pal = Image.new("P", (64, 48))
    pal.putpalette([i % 256 for i in range(768)])
    Image.new("RGB", (200, 120), (200, 30, 30)).save(
        buf, "PDF", save_all=True, append_images=[pal])
    return buf.getvalue()


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (40, 160, 60)).save(buf, "JPEG")
    return buf.getvalue()


def _zip(folder: Path) -> Path:
    p = folder / "extraction.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("Dump/docs/report.pdf", _pdf_bytes())
        zf.writestr("Dump/pics/photo.jpg", _jpeg())
    return p


def _tar(folder: Path) -> Path:
    p = folder / "extraction.tar"
    with tarfile.open(p, "w") as tf:
        for name, data in (("Dump/docs/report.pdf", _pdf_bytes()),
                           ("Dump/pics/photo.jpg", _jpeg())):
            info = tarfile.TarInfo(name)
            info.size, info.mtime = len(data), 1_700_000_000
            tf.addfile(info, io.BytesIO(data))
    return p


def _raw(folder: Path) -> Path:
    p = folder / "disk.img"
    p.write_bytes(build_fat32([
        ("REPORT", "PDF", _pdf_bytes(), (2023, 6, 1, 12, 30, 0)),
        ("PHOTO", "JPG", _jpeg(), (2023, 6, 1, 12, 31, 0)),
    ]))
    return p


@pytest.mark.parametrize("make", [_zip, _tar, _raw], ids=["zip", "tar", "raw"])
def test_a_source_with_documents_opened_relinks(tmp_path, make):
    ev = tmp_path / "ev"
    ev.mkdir()
    src = make(ev)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        sources, _ = parse_source_spec(src)
        ingest_sources(case, sources, expand_documents=True)
        name = sources[0].name
        process(case, workers=1, keyframes=1, screen=False)
        rows = case.db.iter_files("source = ?", (name,))
        extracted = [r for r in rows if r["container_id"] is not None]
        assert extracted, "the PDF's pictures should be rows of the source"
        before = {r["id"]: r["sha256"] for r in rows}

        archive.close_zips()
        moved = tmp_path / "moved"
        moved.mkdir()
        shutil.move(str(src), str(moved / src.name))
        assert archive.source_status(case)[0]["status"] == "missing"
        status = archive.relink_source(case, name, moved / src.name)
        assert status["status"] == "ok"

        # nothing about the rows moved, and the extracted ones still read
        after = {r["id"]: r["sha256"] for r in case.db.iter_files("source = ?", (name,))}
        assert after == before
        assert all(Path(r["path"]).is_file() for r in extracted)
    finally:
        archive.close_zips()
        case.close()


def test_a_relink_still_refuses_evidence_missing_a_member(tmp_path):
    """Skipping extracted rows must not let a zip that lacks a real member through."""
    ev = tmp_path / "ev"
    ev.mkdir()
    src = _zip(ev)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        sources, _ = parse_source_spec(src)
        ingest_sources(case, sources, expand_documents=True)
        name = sources[0].name
        other = tmp_path / "other"
        other.mkdir()
        with zipfile.ZipFile(other / src.name, "w") as zf:
            zf.writestr("Dump/docs/report.pdf", _pdf_bytes())   # photo.jpg left out
        with pytest.raises(ValueError, match="photo.jpg: not in the archive"):
            archive.relink_source(case, name, other / src.name)
    finally:
        archive.close_zips()
        case.close()
