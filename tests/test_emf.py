"""EMF (Windows Enhanced Metafile): Pillow draws it through Windows GDI, so it
renders on Windows and gets a plain error elsewhere."""
import shutil
import sys
from pathlib import Path

from gleapp.case import open_case, parse_source_spec
from gleapp.pipeline import ingest_sources, process

FIXTURE = Path(__file__).parent / "fixtures" / "drawing.emf"
OFF_WINDOWS = "EMF metafile - can only be rendered on Windows"


def _check(c, r):
    assert r["kind"] == "image"
    if sys.platform == "win32":
        assert not r["error"]
        assert r["thumb"] and (c.thumb_dir / r["thumb"]).exists()
    else:
        assert r["error"] == OFF_WINDOWS


def test_an_emf_is_processed_as_an_image(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(FIXTURE, src / "drawing.emf")
    c = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        sources, _ = parse_source_spec(str(src))
        ingest_sources(c, sources)
        process(c, workers=1, screen=False)
        _check(c, c.db.iter_files("1=1")[0])
    finally:
        c.close()


def test_an_emf_an_older_build_filed_as_other_becomes_an_image(tmp_path):
    src = tmp_path / "drawing.emf"
    shutil.copy(FIXTURE, src)
    c = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        c.db.upsert_file(str(src), kind="other", rel_path=src.name, ext=".emf")
        c.db.commit()
        process(c, workers=1, screen=False)
        _check(c, c.db.iter_files("1=1")[0])
    finally:
        c.close()
