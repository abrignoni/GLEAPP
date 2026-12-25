"""What is left over from issue 365 (issue 386): a first ingest that was stopped does not
take in a different archive of its name, and an examiner is told to relink a moved image
that carries no hash, which would otherwise be listed twice."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from gleapp import archive, cli
from gleapp.case import image_set_source, open_case
from gleapp.pipeline import ingest_sources, process
from test_same_name_sources import (  # pylint: disable=import-error
    _by_source, _ingest, _pictures, _raw, _release, _sha, _tar, _zip)

KINDS = pytest.mark.parametrize("make", [_zip, _tar, _raw], ids=["zip", "tar", "raw"])
MODES = pytest.mark.parametrize("stage", [False, True], ids=["reference", "staged"])


@pytest.fixture(name="case")
def _case(tmp_path):
    case = open_case(tmp_path / "case", create=True, examiner="t")
    yield case
    archive.close_zips()
    case.close()


def _stopped(monkeypatch, case, run) -> None:
    """Run an ingest that is stopped with its rows written and its record not."""
    def stop(*_a, **_k):
        case.db.commit()
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(archive, "_finish", stop)
        with pytest.raises(KeyboardInterrupt):
            run()
    _release()


@MODES
@KINDS
def test_a_different_archive_does_not_join_a_stopped_ingest(
        tmp_path, monkeypatch, case, make, stage):
    one, two = make(tmp_path / "e1", 1), make(tmp_path / "e2", 2)
    _stopped(monkeypatch, case, lambda: _ingest(case, one, stage))
    assert archive.source_records(case) == {}
    second = _ingest(case, two, stage)
    assert second == f"Export (2){two.suffix}"
    # the first one, given again, finishes under its own name
    assert _ingest(case, one, stage) == one.name
    process(case, workers=1, keyframes=1, screen=False)
    assert _by_source(case) == {one.name: _pictures(1), second: _pictures(2)}
    if stage:
        for r in case.db.iter_files():
            assert _sha(Path(r["path"]).read_bytes()) == r["sha256"]


@KINDS
def test_a_different_archive_at_the_same_path_does_not_join_a_stopped_ingest(
        tmp_path, monkeypatch, case, make):
    one = make(tmp_path / "mnt", 1)
    _stopped(monkeypatch, case, lambda: _ingest(case, one, True))
    (tmp_path / "mnt").rename(tmp_path / "drive 1")
    two = make(tmp_path / "mnt", 2)
    os.utime(two, (1_600_000_000, 1_600_000_000))
    assert _ingest(case, two, True) == f"Export (2){two.suffix}"


def test_a_stopped_ingest_that_wrote_no_row_holds_no_name(tmp_path, monkeypatch, case):
    one, two = _zip(tmp_path / "e1", 1), _zip(tmp_path / "e2", 2)

    def stop(*_a, **_k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(archive, "_register", stop)
        with pytest.raises(KeyboardInterrupt):
            _ingest(case, one, True)
    _release()
    assert _ingest(case, two, True) == "Export.zip"
    process(case, workers=1, keyframes=1, screen=False)
    assert _by_source(case) == {"Export.zip": _pictures(2)}


def test_a_stopped_set_is_resumed_only_by_the_same_disks(tmp_path, monkeypatch, case):
    import gzip
    raid = Path(__file__).parent / "fixtures" / "raid"
    files = []
    for i in range(4):
        files.append(tmp_path / f"disk-{i}.img")
        files[-1].write_bytes(gzip.decompress((raid / f"md-r5-ls-{i}.img.gz").read_bytes()))

    def ingest(paths) -> str:
        src = image_set_source(paths)
        src.include_other = True
        ingest_sources(case, [src])
        return src.name

    _stopped(monkeypatch, case, lambda: ingest(files))
    assert ingest(files[:3]) == "disk-0 (2).img"
    assert ingest(files) == "disk-0.img"


def test_a_moved_raw_image_says_it_has_to_be_relinked(tmp_path, case):
    raw, zipped = _raw(tmp_path / "a", 1), _zip(tmp_path / "a", 2)
    _ingest(case, raw)
    _ingest(case, zipped)
    _release()
    (tmp_path / "a").rename(tmp_path / "moved")
    got = {s["name"]: (s["status"], s["relink_if_moved"]) for s in archive.source_status(case)}
    assert got == {"Export.img": ("missing", True), "Export.zip": ("missing", False)}
    # what the banner says is what happens
    assert _ingest(case, tmp_path / "moved" / "Export.img") == "Export (2).img"
    assert _ingest(case, tmp_path / "moved" / "Export.zip") == "Export.zip"


def test_a_zip_of_an_older_case_has_to_be_relinked_too(tmp_path, case):
    one = _zip(tmp_path / "a", 1)
    _ingest(case, one)
    case.db.set_meta("archive:Export.zip:identity", "")
    _release()
    (tmp_path / "a").rename(tmp_path / "moved")
    assert archive.source_status(case)[0]["relink_if_moved"]
    assert _ingest(case, tmp_path / "moved" / one.name) == "Export (2).zip"


def test_the_command_line_warns_about_a_raw_image_that_may_be_a_moved_one(tmp_path, capsys):
    raw = _raw(tmp_path / "a", 1)
    argv = ["--case", str(tmp_path / "case"), "ingest", "--no-process"]

    def ingest(p: Path) -> str:
        assert cli.main([*argv, str(p)]) in (0, None)
        _release()
        return capsys.readouterr().out
    assert "Relink" not in ingest(raw)
    # a different image while the first is where it was: nothing to say
    assert "Relink" not in ingest(_raw(tmp_path / "b", 2))
    shutil.move(str(tmp_path / "a"), str(tmp_path / "moved"))
    out = ingest(tmp_path / "moved" / raw.name)
    assert "Export (3).img was added as a new source" in out
    assert "Relink Export.img instead" in out


def test_the_banner_the_help_and_the_manual_say_to_relink():
    root = Path(__file__).resolve().parents[1]
    js = (root / "gleapp/web/static/app.js").read_text(encoding="utf-8")
    assert "s.relink_if_moved" in js and js.count("${note}${again}") == 2
    for f in ("gleapp/web/static/help.html", "docs/MANUAL.md"):
        assert "A raw image that was moved" in (root / f).read_text(encoding="utf-8"), f
