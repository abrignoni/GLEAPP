"""EMF (Windows Enhanced Metafile): Pillow draws it through Windows GDI, so it
renders on Windows and gets a plain error elsewhere."""
import shutil
import sys
from pathlib import Path

import pytest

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


def test_a_valid_emf_with_no_renderer_says_so():
    """What Pillow raises once it has read a metafile header and has nothing to
    draw it with. Exercised for real by the ingest test off Windows; built here so
    the message is checked on Windows too, where Pillow has a renderer."""
    from gleapp import imaging

    no_loader = OSError("cannot find loader for this WMF file")
    assert imaging.describe_failure(FIXTURE, no_loader) == OFF_WINDOWS
    assert imaging.describe_failure(FIXTURE, OSError("read error")) != OFF_WINDOWS


def test_a_broken_emf_keeps_its_own_error(tmp_path):
    from gleapp import imaging

    bad = tmp_path / "broken.emf"
    bad.write_bytes(FIXTURE.read_bytes()[:20])               # cut inside the header
    with pytest.raises((OSError, SyntaxError, ValueError)) as err:
        imaging.load_any(bad)
    assert imaging.describe_failure(bad, err.value) != OFF_WINDOWS


def test_an_archive_an_older_build_found_empty_is_opened_for_its_emf(tmp_path, monkeypatch):
    import zipfile

    from gleapp import ingest, nested

    src = tmp_path / "src"
    src.mkdir()
    with zipfile.ZipFile(src / "only_emf.zip", "w") as z:
        z.write(FIXTURE, "drawing.emf")
    c = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        # the build before EMF: .emf not an image, marks of generation 2
        ingest.IMAGE_EXTS.discard(".emf")
        try:
            with monkeypatch.context() as m:
                m.setattr(nested, "MARK_GENERATION", 2)
                sources, _ = parse_source_spec(str(src))
                ingest_sources(c, sources)
        finally:
            ingest.IMAGE_EXTS.add(".emf")
        assert not c.db.iter_files("container_id IS NOT NULL")
        assert nested.expand_containers(c) == 1
        (row,) = c.db.iter_files("container_id IS NOT NULL")
        assert row["kind"] == "image"
    finally:
        c.close()
