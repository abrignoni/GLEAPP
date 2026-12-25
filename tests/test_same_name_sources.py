"""Two archives of one file name are two sources (issue 365).

Sources are keyed by name, and the name is the file name. Two exports from two
folders, both ``Export.zip``, used to be taken in as one source: the case kept the
second's path, a member at the same path in both became one row reading the
second's bytes, and in staged mode the second's copy overwrote the first's. The
second is now ``Export (2).zip``, with a staging folder of its own; the same archive
given again, or moved, keeps its name.
"""

from __future__ import annotations

import gc
import hashlib
import io
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from gleapp import archive
from gleapp.case import open_case, parse_source_spec
from gleapp.pipeline import ingest_sources, process


def _jpeg(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(buf, "JPEG")
    return buf.getvalue()


SHARED = "DCIM/100APPLE/IMG_0001.JPG"
PICS = {1: _jpeg((200, 30, 30)), 2: _jpeg((30, 30, 200))}
OWN = {1: _jpeg((30, 200, 30)), 2: _jpeg((200, 200, 30))}


def _members(n: int) -> dict[str, bytes]:
    return {SHARED: PICS[n], f"DCIM/100APPLE/OWN_{n}.JPG": OWN[n]}


def _zip(folder: Path, n: int, name: str = "Export.zip") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    with zipfile.ZipFile(p, "w") as zf:
        for k, v in _members(n).items():
            zf.writestr(k, v)
    return p


def _tar(folder: Path, n: int, name: str = "Export.tar") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    with tarfile.open(p, "w") as tf:
        for k, v in _members(n).items():
            info = tarfile.TarInfo(k)
            info.size, info.mtime = len(v), 1_700_000_000
            tf.addfile(info, io.BytesIO(v))
    return p


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _ingest(case, path: Path, stage: bool = False) -> str:
    sources, _ = parse_source_spec(path)
    sources[0].stage = stage
    ingest_sources(case, sources)
    return sources[0].name


def _hashes(case, name: str) -> dict[str, str]:
    return {r["orig_path"]: r["sha256"] for r in case.db.iter_files("source = ?", (name,))}


@pytest.mark.parametrize("stage", [False, True], ids=["reference", "staged"])
@pytest.mark.parametrize("make", [_zip, _tar], ids=["zip", "tar"])
def test_two_archives_of_one_name_are_two_sources(tmp_path, make, stage):
    one = make(tmp_path / "export 1", 1)
    two = make(tmp_path / "export 2", 2)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        first = _ingest(case, one, stage)
        second = _ingest(case, two, stage)
        assert first == one.name
        assert second == f"Export (2){one.suffix}"
        recs = archive.source_records(case)
        assert Path(recs[first]["path"]) == one.resolve()
        assert Path(recs[second]["path"]) == two.resolve()

        process(case, workers=1, keyframes=1, screen=False)
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 4
        assert _hashes(case, first) == {k: _sha(v) for k, v in _members(1).items()}
        assert _hashes(case, second) == {k: _sha(v) for k, v in _members(2).items()}
        assert all(s["status"] == "ok" for s in archive.source_status(case))

        # the two copies of the shared path do not share a place under the case
        paths = [r["path"] for r in case.db.iter_files("orig_path = ?", (SHARED,))]
        assert len(set(paths)) == 2
        if stage:
            assert all(Path(p).is_file() for p in paths)
    finally:
        archive.close_zips()
        case.close()


def test_the_same_archive_given_again_keeps_its_name(tmp_path):
    one = _zip(tmp_path / "export 1", 1)
    two = _zip(tmp_path / "export 2", 2)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        _ingest(case, two)
        assert _ingest(case, one) == "Export.zip"
        assert _ingest(case, two) == "Export (2).zip"
        assert sorted(archive.source_records(case)) == ["Export (2).zip", "Export.zip"]
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 4
    finally:
        archive.close_zips()
        case.close()


def test_a_moved_archive_keeps_its_name_and_a_different_one_does_not(tmp_path):
    one = _zip(tmp_path / "export 1", 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        archive.close_zips()
        moved = tmp_path / "moved" / one.name
        moved.parent.mkdir()
        shutil.move(str(one), str(moved))
        # the recorded file is gone and this one holds every registered member
        assert _ingest(case, moved) == "Export.zip"
        # gone again, and this one is a different export of that name
        archive.close_zips()
        moved.unlink()
        other = _zip(tmp_path / "export 2", 2)
        assert _ingest(case, other) == "Export (2).zip"
    finally:
        archive.close_zips()
        case.close()


def test_the_rename_is_in_the_audit_log_by_name_only(tmp_path):
    one = _zip(tmp_path / "export 1", 1)
    two = _zip(tmp_path / "export 2", 2)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        _ingest(case, two)
        rows = case.db.conn.execute(
            "SELECT detail FROM audit WHERE action = 'source-renamed'").fetchall()
        assert len(rows) == 1
        assert "Export (2).zip" in rows[0][0]
        assert str(tmp_path) not in rows[0][0].replace("\\\\", "\\")
    finally:
        archive.close_zips()
        case.close()


def test_two_disk_images_of_one_name_are_two_sources(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from fatwriter import build_fat32        # pylint: disable=import-error,import-outside-toplevel

    def raw(folder: Path, n: int) -> Path:
        folder.mkdir(parents=True)
        p = folder / "disk.img"
        p.write_bytes(build_fat32([("IMG_0001", "JPG", PICS[n], (2023, 6, 1, 12, 30, 0))]))
        return p

    one, two = raw(tmp_path / "a", 1), raw(tmp_path / "b", 2)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        assert _ingest(case, one, stage=True) == "disk.img"
        assert _ingest(case, two, stage=True) == "disk (2).img"
        process(case, workers=1, keyframes=1, screen=False)
        got = {r["source"]: (r["sha256"], r["path"]) for r in case.db.iter_files()}
        assert got["disk.img"][0] == _sha(PICS[1])
        assert got["disk (2).img"][0] == _sha(PICS[2])
        assert got["disk.img"][1] != got["disk (2).img"][1]
    finally:
        archive.close_zips()
        case.close()


def _raw_disk(folder: Path, payload: bytes) -> Path:
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from fatwriter import build_fat32        # pylint: disable=import-error,import-outside-toplevel
    folder.mkdir(parents=True)
    p = folder / "disk.img"
    p.write_bytes(build_fat32([("IMG_0001", "JPG", payload, (2023, 6, 1, 12, 30, 0))]))
    return p


@pytest.mark.parametrize("processed", [False, True], ids=["unhashed", "hashed"])
def test_a_different_image_is_its_own_source_when_the_first_is_offline(tmp_path, processed):
    one = _raw_disk(tmp_path / "a", PICS[1])
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        if processed:
            process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        (tmp_path / "a").rename(tmp_path / "unplugged")
        two = _raw_disk(tmp_path / "b", PICS[2])
        assert _ingest(case, two) == "disk (2).img"
        assert Path(archive.source_record(case, "disk.img")["path"]) == one.resolve()
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    finally:
        archive.close_zips()
        case.close()


def test_a_moved_raw_image_is_its_own_source_until_it_is_relinked(tmp_path):
    """Nothing the case records says a raw image is the same one throughout."""
    one = _raw_disk(tmp_path / "a", PICS[1])
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        (tmp_path / "a").rename(tmp_path / "moved")
        moved = tmp_path / "moved" / "disk.img"
        archive.relink_source(case, "disk.img", moved)
        assert _ingest(case, moved) == "disk.img"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
        archive.close_zips()
        (tmp_path / "moved").rename(tmp_path / "again")
        assert _ingest(case, tmp_path / "again" / "disk.img") == "disk (2).img"
    finally:
        archive.close_zips()
        case.close()


@pytest.mark.parametrize("processed", [False, True], ids=["unhashed", "hashed"])
def test_a_moved_acquisition_with_its_own_hash_keeps_its_name(tmp_path, processed):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from ewfwriter import write_ewf          # pylint: disable=import-error,import-outside-toplevel
    raw = _raw_disk(tmp_path / "raw", PICS[1]).read_bytes()
    (tmp_path / "a").mkdir()
    one = Path(write_ewf(tmp_path / "a", "disk", raw)[0])
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        if processed:
            process(case, workers=1, keyframes=1, screen=False)
        _release()
        (tmp_path / "a").rename(tmp_path / "moved")
        assert _ingest(case, tmp_path / "moved" / one.name) == one.name
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    finally:
        _release()
        case.close()


def test_a_relinked_image_set_keeps_its_name_and_another_does_not(tmp_path):
    import gzip
    from gleapp.case import image_set_source
    raid = Path(__file__).parent / "fixtures" / "raid"

    def members(folder: Path, stem: str) -> list[Path]:
        folder.mkdir()
        out = []
        for i in range(4):
            out.append(folder / f"disk-{i}.img")
            out[-1].write_bytes(gzip.decompress((raid / f"{stem}-{i}.img.gz").read_bytes()))
        return out

    def ingest(case, files) -> str:
        src = image_set_source(files)
        src.include_other = True
        ingest_sources(case, [src])
        archive.close_zips()
        return src.name

    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        files = members(tmp_path / "a", "md-r5-ls")
        assert ingest(case, files) == "disk-0.img"
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        rows = case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        assert rows
        (tmp_path / "a").rename(tmp_path / "moved")
        there = [tmp_path / "moved" / f.name for f in files]
        archive.relink_source(case, "disk-0.img", there)
        archive.close_zips()
        assert ingest(case, there) == "disk-0.img"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == rows
        (tmp_path / "moved").rename(tmp_path / "unplugged")
        other = members(tmp_path / "b", "md-r5ls-090")
        assert ingest(case, other) == "disk-0 (2).img"
    finally:
        archive.close_zips()
        case.close()


def test_two_logical_evidence_files_of_one_name_are_two_sources(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    # pylint: disable-next=import-error,import-outside-toplevel
    from test_logical_evidence import L01_SIGNATURE, _Entry, _Image
    images = {}
    for n in (1, 2):
        p = tmp_path / str(n) / "evidence.L01"
        p.parent.mkdir()
        p.write_bytes(L01_SIGNATURE + bytes(4096))
        images[str(p)] = _Image([_Entry("a|one.jpg", PICS[n])],
                                archive.ewfprobe.FORMAT_L01, [str(p)])
    monkeypatch.setattr(archive.ewfprobe, "open_ewf", lambda path, *a, **k: images[str(path)])
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        one, two = (Path(p) for p in images)
        assert _ingest(case, one) == "evidence.L01"
        assert _ingest(case, two) == "evidence (2).L01"
        assert _ingest(case, one) == "evidence.L01"
        process(case, workers=1, keyframes=1, screen=False)
        assert {r["source"]: r["sha256"] for r in case.db.iter_files()} == {
            "evidence.L01": _sha(PICS[1]), "evidence (2).L01": _sha(PICS[2])}
    finally:
        archive.close_zips()
        case.close()


def test_names_that_give_one_staging_folder_keep_their_copies_apart(tmp_path):
    """Export.zip, Export.tar and export-2.zip: three names, each with its own folder,
    the last against the number the second was given."""
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, _zip(tmp_path / "1", 1), stage=True)
        _ingest(case, _tar(tmp_path / "2", 2), stage=True)
        _ingest(case, _zip(tmp_path / "3", 1, "export-2.zip"), stage=True)
        process(case, workers=1, keyframes=1, screen=False)
        for name, n in (("Export.zip", 1), ("Export.tar", 2), ("export-2.zip", 1)):
            assert _hashes(case, name) == {k: _sha(v) for k, v in _members(n).items()}
        paths = [r["path"].lower() for r in case.db.iter_files()]
        assert len(set(paths)) == 6
    finally:
        archive.close_zips()
        case.close()


def test_a_case_made_before_folders_were_recorded_keeps_its_copies(tmp_path):
    one = _zip(tmp_path / "1", 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one, stage=True)
        case.db.conn.execute("DELETE FROM meta WHERE key LIKE '%:slug'")
        case.db.commit()
        before = sorted(r["path"] for r in case.db.iter_files())
        assert _ingest(case, one, stage=True) == "Export.zip"
        _ingest(case, _tar(tmp_path / "2", 2), stage=True)
        assert sorted(r["path"] for r in case.db.iter_files(
            "source = ?", ("Export.zip",))) == before
        assert len({r["path"] for r in case.db.iter_files()}) == 4
        assert all(Path(p).read_bytes() in _members(1).values() for p in before)
    finally:
        archive.close_zips()
        case.close()


@pytest.mark.parametrize("name, file, want", [
    ("Export.zip", "Export.zip", "Export (2).zip"),
    ("dump.tar.gz", "dump.tar.gz", "dump (2).tar.gz"),
    ("iPhone 15.2", "Export.zip", "iPhone 15.2 (2)"),
])
def test_the_number_goes_before_the_files_own_extension(name, file, want):
    assert archive._numbered(name, Path(file), 2) == want     # pylint: disable=protected-access


def test_a_numbered_archive_given_again_is_not_taken_for_an_offline_first_one(tmp_path):
    """The second export holds all of the first and more, so it also passes for the
    first one moved; where it was recorded is looked at before that."""
    one = _zip(tmp_path / "1", 1)
    two = tmp_path / "2" / "Export.zip"
    two.parent.mkdir()
    with zipfile.ZipFile(two, "w") as zf:
        for k, v in {**_members(1), "DCIM/100APPLE/LATER.JPG": OWN[2]}.items():
            zf.writestr(k, v)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        assert _ingest(case, one) == "Export.zip"
        assert _ingest(case, two) == "Export (2).zip"
        archive.close_zips()
        (tmp_path / "1").rename(tmp_path / "unplugged")
        assert _ingest(case, two) == "Export (2).zip"
        assert Path(archive.source_record(case, "Export.zip")["path"]) == one.resolve()
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 5
    finally:
        archive.close_zips()
        case.close()


@pytest.mark.parametrize("processed", [False, True], ids=["unhashed", "hashed"])
@pytest.mark.parametrize("stage", [False, True], ids=["reference", "staged"])
def test_a_tar_with_the_same_headers_and_other_bytes_is_its_own_source(
        tmp_path, stage, processed):
    """Same paths, sizes and times; a tar records no checksum of a member."""
    one = _tar(tmp_path / "1", 1)
    data = one.read_bytes()
    pic = PICS[1]
    changed = pic[:-3] + bytes([pic[-3] ^ 0xFF]) + pic[-2:]
    assert data.count(pic) == 1
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one, stage)
        if processed:
            process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        (tmp_path / "1").rename(tmp_path / "unplugged")
        two = tmp_path / "2" / "Export.tar"
        two.parent.mkdir()
        two.write_bytes(data.replace(pic, changed))
        assert _ingest(case, two, stage) == "Export (2).tar"
        assert Path(archive.source_record(case, "Export.tar")["path"]) == one.resolve()
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 4
        if stage:
            held = {r["source"]: Path(r["path"]).read_bytes()
                    for r in case.db.iter_files("orig_path = ?", (SHARED,))}
            assert held == {"Export.tar": pic, "Export (2).tar": changed}
    finally:
        archive.close_zips()
        case.close()


def test_a_moved_tar_the_case_has_hashed_keeps_its_name(tmp_path):
    one = _tar(tmp_path / "1", 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        (tmp_path / "1").rename(tmp_path / "moved")
        assert _ingest(case, tmp_path / "moved" / "Export.tar") == "Export.tar"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    finally:
        archive.close_zips()
        case.close()


def test_an_image_set_is_the_same_source_only_with_all_the_same_disks(tmp_path):
    import gzip
    from gleapp.case import image_set_source
    raid = Path(__file__).parent / "fixtures" / "raid"
    files = []
    for i in range(4):
        files.append(tmp_path / f"disk-{i}.img")
        files[-1].write_bytes(gzip.decompress((raid / f"md-r5-ls-{i}.img.gz").read_bytes()))

    def ingest(case, paths) -> str:
        src = image_set_source(paths)
        src.include_other = True
        ingest_sources(case, [src])
        return src.name

    def paths(case, name):
        return [Path(m["path"]).name for m in archive.source_record(case, name)["members"]]

    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        assert ingest(case, files) == "disk-0.img"
        rows = [dict(r) for r in case.db.iter_files("source = ?", ("disk-0.img",))]
        # the first disk alone, then a set that shares only some of the disks
        assert ingest(case, files[:1]) == "disk-0 (2).img"
        assert ingest(case, files[:3]) == "disk-0 (3).img"
        # the same disks, the others in another order: the same set, in its own order
        assert ingest(case, [files[0], files[3], files[1], files[2]]) == "disk-0.img"
        assert paths(case, "disk-0.img") == [f.name for f in files]
        assert paths(case, "disk-0 (3).img") == [f.name for f in files[:3]]
        after = [dict(r) for r in case.db.iter_files("source = ?", ("disk-0.img",))]
        assert [(r["id"], r["path"], r["volume_base"]) for r in after] \
            == [(r["id"], r["path"], r["volume_base"]) for r in rows]
    finally:
        archive.close_zips()
        case.close()


def _tar_of(folder: Path, members: dict[str, bytes], mode: str = "w") -> Path:
    folder.mkdir()
    p = folder / ("Export.tar" if mode == "w" else "Export.tar.gz")
    with tarfile.open(p, mode) as tf:
        for k, v in members.items():
            info = tarfile.TarInfo(k)
            info.size, info.mtime = len(v), 1_700_000_000
            tf.addfile(info, io.BytesIO(v))
    return p


@pytest.mark.parametrize("extra", ["DCIM/100APPLE/EXTRA.JPG", "notes.txt"])
def test_a_tar_with_one_more_member_in_its_padding_is_its_own_source(tmp_path, extra):
    """A tar is padded to 10,240 bytes, so one more small member, media or not, can
    leave its size as it was."""
    one = _tar_of(tmp_path / "1", _members(1))
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        size = one.stat().st_size
        (tmp_path / "1").rename(tmp_path / "unplugged")
        two = _tar_of(tmp_path / "2", {**_members(1), extra: OWN[2]})
        assert two.stat().st_size == size
        assert _ingest(case, two) == "Export (2).tar"
        assert Path(archive.source_record(case, "Export.tar")["path"]) == one.resolve()
    finally:
        archive.close_zips()
        case.close()


def test_a_tar_relinked_to_a_repacked_one_is_known_again_when_that_one_moves(tmp_path):
    one = _tar_of(tmp_path / "1", _members(1))
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        (tmp_path / "1").rename(tmp_path / "unplugged")
        repacked = _tar_of(tmp_path / "2", {"notes.txt": b"x" * 20_000, **_members(1)})
        archive.relink_source(case, "Export.tar", repacked)
        archive.close_zips()
        (tmp_path / "2").rename(tmp_path / "3")
        assert _ingest(case, tmp_path / "3" / "Export.tar") == "Export.tar"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    finally:
        archive.close_zips()
        case.close()


def test_a_moved_compressed_tar_keeps_its_name(tmp_path):
    one = _tar_of(tmp_path / "1", _members(1), "w:gz")
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        (tmp_path / "1").rename(tmp_path / "moved")
        assert _ingest(case, tmp_path / "moved" / "Export.tar.gz") == "Export.tar.gz"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    finally:
        archive.close_zips()
        case.close()


@pytest.mark.parametrize("moved", [False, True], ids=["raw in place", "E01 moved"])
def test_a_set_given_with_another_disk_first_is_the_same_source(tmp_path, moved):
    """A set takes its name from the first disk picked."""
    import gzip
    from gleapp.case import image_set_source
    raid = Path(__file__).parent / "fixtures" / "raid"
    folder = tmp_path / "a"
    folder.mkdir()
    disks = [gzip.decompress((raid / f"md-r5-ls-{i}.img.gz").read_bytes()) for i in range(4)]
    if moved:                       # a moved raw disk has no hash to be known by
        import sys
        sys.path.insert(0, str(Path(__file__).parent))
        # pylint: disable-next=import-error,import-outside-toplevel
        from ewfwriter import write_ewf
        names = [Path(write_ewf(folder, f"disk-{i}", d)[0]).name for i, d in enumerate(disks)]
    else:
        names = [f"disk-{i}.img" for i in range(4)]
        for name, disk in zip(names, disks):
            (folder / name).write_bytes(disk)
    first = names[0]

    def ingest(case, paths, name=None) -> str:
        src = image_set_source(paths, name=name)
        src.include_other = True
        ingest_sources(case, [src])
        archive.close_zips()
        return src.name

    def rows(case):
        return [(r["id"], r["path"], r["volume_base"], r["sha256"])
                for r in case.db.iter_files("source = ?", (first,))]

    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        assert ingest(case, [folder / n for n in names]) == first
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        before = rows(case)
        if moved:
            gc.collect()
            folder = folder.rename(tmp_path / "moved")
        turned = [folder / n for n in names[2:] + names[:2]]
        assert ingest(case, turned) == first
        assert rows(case) == before
        assert case.db.conn.execute(
            "SELECT COUNT(*) FROM files").fetchone()[0] == len(before)
        members = archive.source_record(case, first)["members"]
        assert [Path(m["path"]).name for m in members] == names
        # only some of its disks, or a name the examiner gave, is still another source
        assert ingest(case, turned[:3]) == names[2]
        assert ingest(case, turned, name="Server") == "Server"
    finally:
        archive.close_zips()
        case.close()


def _raw(folder: Path, n: int, name: str = "Export.img") -> Path:
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from fatwriter import build_fat32        # pylint: disable=import-error,import-outside-toplevel
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(build_fat32([("IMG_0001", "JPG", PICS[n], (2023, 6, 1, 12, 30, 0)),
                               (f"OWN_{n}", "JPG", OWN[n], (2023, 6, 1, 12, 30, 0))]))
    return p


def _touch(p: Path, seconds: int = 3600) -> None:
    st = p.stat()
    os.utime(p, (st.st_atime + seconds, st.st_mtime + seconds))


def _release() -> None:
    """Let go of every handle, so that Windows lets the folder be renamed. A staged image
    ingest leaves its reader to the garbage collector."""
    archive.close_zips()
    gc.collect()


def _by_source(case) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for r in case.db.iter_files():
        out.setdefault(r["source"], []).append(r["sha256"] or r["orig_path"])
    return {k: sorted(v) for k, v in out.items()}


def _pictures(n: int) -> list[str]:
    return sorted(_sha(v) for v in _members(n).values())


KINDS = pytest.mark.parametrize("make", [_zip, _tar, _raw], ids=["zip", "tar", "raw"])
MODES = pytest.mark.parametrize("stage", [False, True], ids=["reference", "staged"])


@MODES
@KINDS
def test_a_different_archive_at_the_same_path_is_its_own_source(tmp_path, make, stage):
    """A second evidence drive that mounts where the first one did."""
    mnt = tmp_path / "mnt"
    first = make(mnt, 1).name
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        assert _ingest(case, mnt / first, stage) == first
        process(case, workers=1, keyframes=1, screen=False)
        _release()
        mnt.rename(tmp_path / "drive 1")
        make(mnt, 2)
        second = _ingest(case, mnt / first, stage)
        assert second == f"Export (2){Path(first).suffix}"
        process(case, workers=1, keyframes=1, screen=False)
        assert _by_source(case) == {first: _pictures(1), second: _pictures(2)}
        if stage:
            for r in case.db.iter_files():
                assert _sha(Path(r["path"]).read_bytes()) == r["sha256"]

        # the first drive is back where it was: each is still known by its own name
        _release()
        mnt.rename(tmp_path / "drive 2")
        (tmp_path / "drive 1").rename(mnt)
        assert _ingest(case, mnt / first, stage) == first
        _release()
        if make is _raw:            # moved, and with no hash to be known by
            archive.relink_source(case, second, tmp_path / "drive 2" / first)
        assert _ingest(case, tmp_path / "drive 2" / first, stage) == second
        assert _by_source(case) == {first: _pictures(1), second: _pictures(2)}
    finally:
        archive.close_zips()
        case.close()


@MODES
@KINDS
def test_an_archive_with_only_a_new_modified_time_keeps_its_name(tmp_path, make, stage):
    p = make(tmp_path / "mnt", 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, p, stage)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        _touch(p)
        assert archive.source_status(case)[0]["status"] == "changed"
        if make is _raw:            # it has no hash to say that only the time is new
            archive.relink_source(case, p.name, p)
        assert _ingest(case, p, stage) == p.name
        assert [s["status"] for s in archive.source_status(case)] == ["ok"]
        assert _by_source(case) == {p.name: _pictures(1)}
    finally:
        archive.close_zips()
        case.close()


def test_an_archive_moved_while_another_took_its_place_is_known_again(tmp_path):
    mnt = tmp_path / "mnt"
    _zip(mnt, 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, mnt / "Export.zip")
        archive.close_zips()
        mnt.rename(tmp_path / "drive 1")
        _zip(mnt, 2)
        assert _ingest(case, tmp_path / "drive 1" / "Export.zip") == "Export.zip"
        assert _ingest(case, mnt / "Export.zip") == "Export (2).zip"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 4
    finally:
        archive.close_zips()
        case.close()


def test_the_new_archive_is_not_read_through_a_handle_kept_on_the_old_one(tmp_path):
    """The app keeps an archive open between reads, and a drive can change under it."""
    mnt = tmp_path / "mnt"
    p = _zip(mnt, 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, p)
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        mnt.rename(tmp_path / "drive 1")
        _zip(mnt, 2)
        key = archive.source_record(case, "Export.zip")["path"]
        # pylint: disable-next=protected-access,consider-using-with
        archive._ZIPS[key] = zipfile.ZipFile(tmp_path / "drive 1" / "Export.zip")
        assert _ingest(case, p) == "Export (2).zip"
        process(case, workers=1, keyframes=1, screen=False)
        assert _by_source(case)["Export (2).zip"] == _pictures(2)
    finally:
        archive.close_zips()
        case.close()


def test_a_set_at_the_same_paths_is_checked_disk_by_disk(tmp_path):
    import gzip
    from gleapp.case import image_set_source
    raid = Path(__file__).parent / "fixtures" / "raid"
    mnt = tmp_path / "mnt"
    files = [mnt / f"disk-{i}.img" for i in range(4)]

    def write(stem: str) -> None:
        mnt.mkdir()
        for i, f in enumerate(files):
            f.write_bytes(gzip.decompress((raid / f"{stem}-{i}.img.gz").read_bytes()))

    def ingest(case) -> str:
        src = image_set_source(files)
        src.include_other = True
        ingest_sources(case, [src])
        archive.close_zips()
        return src.name

    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        write("md-r5-ls")
        assert ingest(case) == "disk-0.img"
        process(case, workers=1, keyframes=1, screen=False)
        archive.close_zips()
        rows = _by_source(case)
        _touch(files[2])
        archive.relink_source(case, "disk-0.img", files)
        archive.close_zips()
        assert ingest(case) == "disk-0.img"
        assert _by_source(case) == rows
        mnt.rename(tmp_path / "drive 1")
        write("md-r5ls-090")
        # only the third disk's time says so: the first is as the case recorded it
        m = archive.source_record(case, "disk-0.img")["members"][0]
        os.utime(files[0], (m["mtime"], m["mtime"]))
        assert ingest(case) == "disk-0 (2).img"
        assert _by_source(case)["disk-0.img"] == rows["disk-0.img"]
    finally:
        archive.close_zips()
        case.close()


def _zip_of(folder: Path, members: dict[str, bytes]) -> Path:
    folder.mkdir()
    p = folder / "Export.zip"
    with zipfile.ZipFile(p, "w") as zf:
        for k, v in members.items():
            zf.writestr(zipfile.ZipInfo(k, (2023, 6, 1, 12, 30, 0)), v)
    return p


@pytest.mark.parametrize("processed", [False, True], ids=["unhashed", "hashed"])
@pytest.mark.parametrize("make, before, after", [
    (_zip_of, "notes12.txt", "photo12.jpg"),        # a zip lists each member's CRC
    (_zip_of, "blob", "blob"),
    (_tar_of, "blob", "blob"),                      # a tar says nothing of its bytes
], ids=["zip renamed", "zip", "tar"])
def test_a_file_the_case_did_not_register_can_tell_two_archives_apart(
        tmp_path, make, before, after, processed):
    """The first archive is offline and the second is the same size and holds every file
    registered from it, and a picture where the first had a file that was not one."""
    one = make(tmp_path / "1", {**_members(1), before: bytes(len(OWN[2]))})
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        if processed:
            process(case, workers=1, keyframes=1, screen=False)
        _release()
        size = one.stat().st_size
        (tmp_path / "1").rename(tmp_path / "unplugged")
        two = make(tmp_path / "2", {**_members(1), after: OWN[2]})
        assert two.stat().st_size == size
        assert _ingest(case, two) == f"Export (2){one.suffix}"
        assert {k: len(v) for k, v in _by_source(case).items()} == {
            one.name: 2, f"Export (2){one.suffix}": 3}
        # and the first one is still known where it went
        assert _ingest(case, tmp_path / "unplugged" / one.name) == one.name
    finally:
        _release()
        case.close()


def test_a_zip_relinked_to_a_repacked_one_is_known_again_when_that_one_moves(tmp_path):
    one = _zip_of(tmp_path / "1", _members(1))
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        _release()
        (tmp_path / "1").rename(tmp_path / "unplugged")
        repacked = _zip_of(tmp_path / "2", {"notes.txt": b"x", **_members(1)})
        archive.relink_source(case, "Export.zip", repacked)
        _release()
        (tmp_path / "2").rename(tmp_path / "3")
        assert _ingest(case, tmp_path / "3" / "Export.zip") == "Export.zip"
        assert case.db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    finally:
        _release()
        case.close()


@KINDS
def test_an_older_case_relinked_to_another_file_name_keeps_its_copies(tmp_path, make):
    """A case made before staging folders were recorded has its copies in the folder the
    first file name gave, whatever the file is called now."""
    one = make(tmp_path / "1", 1)
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one, stage=True)
        process(case, workers=1, keyframes=1, screen=False)
        _release()
        case.db.conn.execute("DELETE FROM meta WHERE key LIKE '%:slug'")
        case.db.commit()
        renamed = one.rename(one.with_name(f"Renamed{one.suffix}"))
        archive.relink_source(case, one.name, renamed)
        _release()
        paths = sorted(r["path"] for r in case.db.iter_files())

        second = _ingest(case, make(tmp_path / "2", 2), stage=True)
        assert second == f"Export (2){one.suffix}"
        process(case, workers=1, keyframes=1, screen=False)
        assert _by_source(case) == {one.name: _pictures(1), second: _pictures(2)}
        for r in case.db.iter_files():
            assert _sha(Path(r["path"]).read_bytes()) == r["sha256"]

        # read again under its own name, it goes back to its own copies
        sources, _ = parse_source_spec(renamed)
        sources[0].name, sources[0].stage = one.name, True
        ingest_sources(case, sources)
        assert sources[0].name == one.name
        assert sorted(r["path"] for r in case.db.iter_files(
            "source = ?", (one.name,))) == paths
    finally:
        _release()
        case.close()


def test_a_later_image_of_the_same_disk_is_its_own_source(tmp_path):
    """The first image is offline. The second is the same size, with the same first and
    last 4 MiB and every registered file, and a picture where the first had none."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    from fatwriter import build_fat32        # pylint: disable=import-error,import-outside-toplevel
    when = (2023, 6, 1, 12, 30, 0)

    def image(folder: str, blob: bytes) -> Path:
        (tmp_path / folder).mkdir()
        p = tmp_path / folder / "disk.img"
        p.write_bytes(build_fat32([
            ("IMG_0001", "JPG", PICS[1], when), ("FILLER", "BIN", bytes(6 << 20), when),
            ("BLOB", "BIN", blob, when)], clusters=40_000))
        return p

    one = image("1", bytes(len(PICS[2])))
    case = open_case(tmp_path / "case", create=True, examiner="t")
    try:
        _ingest(case, one)
        process(case, workers=1, keyframes=1, screen=False)
        _release()
        (tmp_path / "1").rename(tmp_path / "unplugged")
        two = image("2", PICS[2])
        a, b = (tmp_path / "unplugged" / "disk.img").read_bytes(), two.read_bytes()
        assert len(a) == len(b) and a != b
        assert (a[:4 << 20], a[-(4 << 20):]) == (b[:4 << 20], b[-(4 << 20):])
        assert _ingest(case, two) == "disk (2).img"
        process(case, workers=1, keyframes=1, screen=False)
        assert _by_source(case) == {"disk.img": [_sha(PICS[1])],
                                    "disk (2).img": sorted([_sha(PICS[1]), _sha(PICS[2])])}
    finally:
        _release()
        case.close()
