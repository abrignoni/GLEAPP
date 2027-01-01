"""A video or picture an app kept inside a binary property list.

The entry stays the file in the evidence, with the list's name, path, size and hashes;
what is drawn, played and put in a report comes from the inner file. Everything here is
made up: the class name and keys are the ones the app writes, the media is generated.
"""

import contextlib
import csv
import hashlib
import io
import json
import plistlib
import sqlite3
import struct
import sys
import tarfile
import time
import types
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))

from ewfwriter import write_ewf                        # pylint: disable=import-error
from fatwriter import build_fat32                      # pylint: disable=import-error
from gleapp import archive, hashdb, hashstore, lava, nested, pipeline, plistmedia, report, stash
from gleapp.case import Source, open_case
from gleapp.ingest import kind_in_list
from gleapp.pipeline import ingest_sources, process, rematch_hashes

# pylint: disable=redefined-outer-name
# plistlib puts its formats in the module at run time
# pylint: disable=no-member


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _video(path: Path, seed: int, size=(96, 72), frames=20) -> bytes:
    rng = np.random.default_rng(seed)
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, size)
    if not vw.isOpened():
        pytest.skip("no MPEG-4 encoder in this OpenCV")
    base = rng.integers(0, 255, (9, 12, 3), dtype=np.uint8)
    for i in range(frames):
        big = cv2.resize(np.roll(base, i, axis=1), size, interpolation=cv2.INTER_NEAREST)
        vw.write(big)
    vw.release()
    return path.read_bytes()


def _jpeg(seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    im = Image.fromarray(rng.integers(0, 255, (9, 12, 3), dtype=np.uint8)).resize((240, 180))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def _keyed(data: bytes, total: int | None = None, *, wrapped: bool = False) -> bytes:
    """A keyed archive of one object, as the app writes it."""
    root = {"DATA": plistlib.UID(2), "$class": plistlib.UID(3)}
    if total is not None:
        root["TOTAL_VIDEO_LENGTH"] = total
    held = {"NS.data": data, "$class": plistlib.UID(4)} if wrapped else data
    return plistlib.dumps({
        "$archiver": "NSKeyedArchiver", "$version": 100000,
        "$top": {"root": plistlib.UID(1)},
        "$objects": ["$null", root, held,
                     {"$classname": "FBVideoPrefetchedData",
                      "$classes": ["FBVideoPrefetchedData", "NSObject"]},
                     {"$classname": "NSMutableData", "$classes": ["NSMutableData"]}],
    }, fmt=plistlib.FMT_BINARY)


def _sound() -> bytes:
    """An MP4 header whose only track is sound, and its data."""
    def box(kind, body):
        return struct.pack(">I4s", 8 + len(body), kind) + body
    hdlr = box(b"hdlr", bytes(8) + b"soun" + bytes(13))
    return (box(b"ftyp", b"mp41\0\0\0\0mp41") + box(b"moov", box(b"trak", box(b"mdia", hdlr)))
            + box(b"mdat", bytes(500)))


def _start(clip: bytes) -> bytes:
    """The first bytes of a video, up to the end of a header that lists its track."""
    at = clip.index(b"moov") - 4
    return clip[:clip.index(b"ftyp") - 4 + struct.unpack(">I", clip[:4])[0]] \
        + clip[at:at + struct.unpack(">I", clip[at:at + 4])[0]]


STYP = struct.pack(">I4s", 24, b"styp") + b"msdh\0\0\0\0msdhmsix" + bytes(200)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    clip, other = _video(d / "a.mp4", 1), _video(d / "b.mp4", 2, frames=60)
    assert len(other) > len(clip)
    return {"clip": clip, "bigger": other, "jpg": _jpeg(3)}


@pytest.fixture(scope="module")
def files(media):
    """Name in the evidence -> bytes."""
    clip = media["clip"]
    xml = plistlib.dumps({"DATA": clip}, fmt=plistlib.FMT_XML)
    return {
        "one.mp4": _keyed(clip, len(clip) * 3),
        "wrapped.m4v": _keyed(clip + b"\0" * 9, wrapped=True),
        "several.mp4": plistlib.dumps({"a": clip, "b": [media["bigger"], clip], "c": media["jpg"]},
                                      fmt=plistlib.FMT_BINARY),
        "picture.mp4": plistlib.dumps({"p": media["jpg"]}, fmt=plistlib.FMT_BINARY),
        "picture.jpg": plistlib.dumps([media["jpg"], b"x"], fmt=plistlib.FMT_BINARY),
        "sound.mp4": _keyed(_sound(), 9000),
        "start.mp4": _keyed(_start(clip), len(clip)),
        "piece.m4v": _keyed(STYP, len(STYP)),
        "nothing.mp4": plistlib.dumps({"a": b"abc", "b": "text"}, fmt=plistlib.FMT_BINARY),
        "damaged.mp4": _keyed(clip)[:-40],
        "cut.mp4": _keyed(clip[:len(clip) // 2], len(clip)),
        "xml.mp4": xml,
        "plain.mp4": media["bigger"],
        "plain.jpg": media["jpg"],
        "settings.plist": plistlib.dumps({"p": media["jpg"]}, fmt=plistlib.FMT_BINARY),
    }


@pytest.fixture(scope="module", params=["folder", "zip"])
def case(request, files, tmp_path_factory):
    d = tmp_path_factory.mktemp(request.param)
    if request.param == "folder":
        src = Source("ev", str(d / "ev"), include_other=True)
        (d / "ev").mkdir()
        for n, b in files.items():
            (d / "ev" / n).write_bytes(b)
    else:
        src = Source("ev", str(d / "ev.zip"), kind="archive", include_other=True)
        with zipfile.ZipFile(d / "ev.zip", "w") as z:
            for n, b in files.items():
                z.writestr("app/" + n, b)
    c = open_case(d / "case", create=True)
    ingest_sources(c, [src])
    process(c, workers=2, similar=False)
    yield c
    c.close()


def _row(case, name):
    return next(r for r in case.db.iter_files() if r["rel_path"].endswith(name)
                and Path(r["rel_path"]).name == name)


def _info(row):
    return json.loads(row["inside_info"])


def _left(case, sub):
    d = case.root / sub
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def test_the_video_inside_is_drawn_and_the_entry_stays_the_list(case, files, media):
    for name, data in (("one.mp4", media["clip"]), ("wrapped.m4v", media["clip"] + b"\0" * 9)):
        r = _row(case, name)
        assert (r["kind"], r["error"], r["width"], r["height"]) == ("video", None, 96, 72)
        assert r["thumb"] and case.db.keyframes_for(r["id"])
        assert r["sha256"] == _sha(files[name]) and r["size"] == len(files[name])
        assert (_info(r)["sha256"], _info(r)["size"]) == (_sha(data), len(data))
    assert _info(_row(case, "one.mp4"))["stated_length"] == len(media["clip"]) * 3
    assert "stated_length" not in _info(_row(case, "wrapped.m4v"))


def test_with_several_inside_the_largest_video_is_shown_and_the_number_given(case, media):
    r = _row(case, "several.mp4")
    # the clip that is there twice counts once
    assert (_info(r)["sha256"], _info(r)["found"]) == (_sha(media["bigger"]), 3)
    assert "It holds 3 different pictures, videos or sound tracks; the largest video is the one used." \
        in plistmedia.describe(r)


def test_a_picture_inside_is_drawn_whatever_the_name_says(case, files, media):
    for name in ("picture.mp4", "picture.jpg"):
        r = _row(case, name)
        assert (r["kind"], r["error"], r["width"]) == ("image", None, 240)
        assert r["thumb"] and r["sha256"] == _sha(files[name])
        assert _info(r)["sha256"] == _sha(media["jpg"])


def test_what_cannot_be_drawn_says_so_and_costs_only_itself(case, files):
    for name, why in (("piece.m4v", plistmedia.PIECE), ("sound.mp4", plistmedia.SOUND),
                      ("start.mp4", plistmedia.START), ("nothing.mp4", plistmedia.NOTHING),
                      ("damaged.mp4", plistmedia.DAMAGED)):
        r = _row(case, name)
        assert (r["error"], r["thumb"], r["sha256"]) == (why, None, _sha(files[name]))
    assert "a piece of a video inside it" in plistmedia.describe(_row(case, "piece.m4v"))
    # a video cut short is reported by its own boxes, not as a property list
    cut = _row(case, "cut.mp4")
    assert _info(cut)["kind"] == "video" and cut["error"] and "Property" not in cut["error"]


def test_other_files_are_left_alone(case):
    for name in ("plain.mp4", "plain.jpg", "xml.mp4", "settings.plist"):
        assert _row(case, name)["inside_info"] is None
    assert _row(case, "plain.mp4")["thumb"] and _row(case, "plain.jpg")["thumb"]
    assert _row(case, "settings.plist")["kind"] == "other"
    assert "Property" not in _row(case, "xml.mp4")["error"]


def test_no_copy_stays_and_no_path_leaks(case):
    assert _left(case, archive.TMP_DIR) == []
    assert not list(case.root.glob("extracted/*"))
    for r in case.db.iter_files():
        assert str(case.root) not in (r["error"] or "") + (r["inside_info"] or "")


def test_the_viewer_gives_the_inner_file_and_the_hex_view_the_listed_one(case, files, media):
    from gleapp.web.app import create_app       # looked up here: see conftest
    client = create_app(str(case.root)).test_client()
    for name, data, mime in (("one.mp4", media["clip"], "video/mp4"),
                             ("sound.mp4", _sound(), "video/mp4"),
                             ("picture.mp4", media["jpg"], "image/jpeg")):
        fid = _row(case, name)["id"]
        for _ in range(2):                                   # taken out, then from the cache
            for url in (f"/media/{fid}", f"/view/{fid}"):
                got = client.get(url)
                assert (got.status_code, got.data, got.mimetype) == (200, data, mime)
        hexed = client.get(f"/api/file/{fid}/hex?length=32").get_json()
        assert bytes.fromhex(hexed["bytes"]) == files[name][:32]
        assert hexed["size"] == len(files[name])
        assert _sha(data) in client.get(f"/api/file/{fid}").get_json()["inside_desc"]
    found = client.get(f"/api/files?q={_sha(media['bigger'])}").get_json()["files"]
    assert {Path(f["rel_path"]).name for f in found} == {"several.mp4", "plain.mp4"}


def test_the_reports_say_it_and_name_both_hashes(case, files, media, tmp_path):
    page = report.export_html(case, tmp_path / "r.html", fields=["name", "sha256"],
                              full_images=True, full_videos=True).read_text(encoding="utf-8")
    one = page[page.index(f"id='file-{_row(case, 'one.mp4')['id']}'"):].split("</details>")[0]
    assert "property list with a video inside it" in one
    assert _sha(files["one.mp4"]) in one and _sha(media["clip"]) in one
    assert plistmedia.PIECE in page and plistmedia.DAMAGED in page
    copies = {_sha(p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()}
    assert {_sha(media["clip"]), _sha(media["jpg"])} <= copies
    assert _sha(files["one.mp4"]) not in copies
    text = report.export_csv(case, tmp_path / "r.csv").read_text(encoding="utf-8")
    assert "inside_info" in text.splitlines()[0] and _sha(media["clip"]) in text
    assert _left(case, archive.TMP_DIR) == []


def test_the_lava_report_holds_the_inner_file(case, media, files, tmp_path):
    out = tmp_path / "lava"
    lava.export_lava(case, out)
    copies = {_sha(p.read_bytes()) for p in out.rglob("*") if p.is_file()}
    assert _sha(media["clip"]) in copies and _sha(files["one.mp4"]) not in copies
    assert _left(case, archive.TMP_DIR) == []


@pytest.mark.parametrize("how", ["read", "write", "damaged", "other", "gone"])
def test_the_list_is_never_given_for_what_is_inside(how, files, media, tmp_path, monkeypatch):
    names = ("one.mp4", "picture.jpg", "sound.mp4")
    ev = tmp_path / "ev"
    ev.mkdir()
    for n in names:
        (ev / n).write_bytes(files[n])
    c = open_case(tmp_path / "case", create=True)
    ingest_sources(c, [Source("ev", str(ev), include_other=True)])
    process(c, workers=1, similar=False)

    def fail(*_a, **_k):
        raise OSError(28, "No space left on device", str(ev))
    if how in ("read", "write"):
        monkeypatch.setattr(plistmedia, "read" if how == "read" else "write_copy", fail)
    for n in names:
        if how == "damaged":
            (ev / n).write_bytes(files[n][:-40])
        elif how == "other":
            (ev / n).write_bytes(_keyed(media["bigger"]) if n == "one.mp4" else media["jpg"]
                                 if n == "picture.jpg" else _keyed(_sound() + bytes(8)))
        elif how == "gone":
            (ev / n).unlink()

    out = tmp_path / "out"
    out.mkdir()
    page = report.export_html(c, out / "r.html", full_images=True,
                              full_videos=True).read_text(encoding="utf-8")
    assert page.count(plistmedia.NOT_GIVEN) == 3 and "open what is inside" not in page
    now = {_sha(p.read_bytes()) for p in ev.iterdir()} | {_sha(files[n]) for n in names}
    assert not now & {_sha(p.read_bytes()) for p in out.rglob("*") if p.is_file()}
    lava.export_lava(c, tmp_path / "lava")
    assert not now & {_sha(p.read_bytes()) for p in (tmp_path / "lava").rglob("*") if p.is_file()}
    from gleapp.web.app import create_app       # looked up here: see conftest
    client = create_app(str(c.root)).test_client()
    for n in names:
        got = client.get(f"/media/{_row(c, n)['id']}")
        assert got.status_code == 410 and str(tmp_path).encode() not in got.data
    assert str(ev) + ": " not in page and _left(c, archive.TMP_DIR) == []
    c.close()


def test_what_an_earlier_version_took_the_list_for_is_cleared(files, tmp_path):
    (tmp_path / "ev").mkdir()
    for name in ("sound.mp4", "nothing.mp4", "piece.m4v", "one.mp4"):
        (tmp_path / "ev" / name).write_bytes(files[name])
    c = open_case(tmp_path / "case", create=True)
    try:
        ingest_sources(c, [Source("ev", str(tmp_path / "ev"))])
        c.db.conn.execute("UPDATE files SET width=7521, height=6490, duration=9, thumb='t.jpg', "
                          "phash='00', faces=2, md5='m'")
        for r in c.db.iter_files():
            c.db.add_keyframe(r["id"], 0.0, "t.jpg", "00")
        c.db.commit()
        process(c, workers=1, force=True, screen=False, similar=False)
        for r in c.db.iter_files():
            drawn = r["rel_path"] == "one.mp4"
            assert r["faces"] == 0 and (r["width"], r["thumb"] != "t.jpg") == (
                96 if drawn else None, True)
            assert bool(c.db.keyframes_for(r["id"])) == drawn
            assert all(k["thumb"] != "t.jpg" for k in c.db.keyframes_for(r["id"]))
    finally:
        c.close()


def test_a_case_from_an_earlier_version_gets_them_when_processed_again(files, tmp_path):
    (tmp_path / "ev").mkdir()
    (tmp_path / "ev" / "one.mp4").write_bytes(files["one.mp4"])
    c = open_case(tmp_path / "case", create=True)
    try:
        ingest_sources(c, [Source("ev", str(tmp_path / "ev"))])
        c.db.conn.execute("ALTER TABLE files DROP COLUMN inside_info")
        c.db.conn.execute("UPDATE files SET md5='m', sha1='s', sha256='h', error='no video frames'")
        c.db.commit()
    finally:
        c.close()
    c = open_case(tmp_path / "case")
    try:
        process(c, workers=1, similar=False)
        r = _row(c, "one.mp4")
        assert r["thumb"] and r["error"] is None and r["inside_info"]
        assert r["sha256"] == "h"                       # an imported hash is still kept
    finally:
        c.close()


# ---- the reader alone ---------------------------------------------------

def _read(tmp_path, raw):
    p = tmp_path / "x.mp4"
    p.write_bytes(raw)
    return plistmedia.read(p)


def test_a_list_that_refers_to_itself_or_to_one_object_many_times_ends(tmp_path):
    # object 0 is an array holding itself; written by hand, plistlib will not
    loop = b"bplist00" + b"\xa1\x00" + b"\x08" + bytes(6) + b"\x01\x01" + struct.pack(">QQQ", 1, 0, 10)
    assert _read(tmp_path, loop).error == plistmedia.NOTHING
    v = [b"abc"]
    for _ in range(60):                                   # 2 ** 60 paths, 61 objects
        v = [v, v]
    assert _read(tmp_path, plistlib.dumps(v, fmt=plistlib.FMT_BINARY)).error == plistmedia.NOTHING


def test_limits_for_size_depth_and_number(tmp_path, monkeypatch, media):
    # arrays 5,000 deep, written by hand: each holds the next
    n = 5000
    body = b"".join(b"\xa1" + struct.pack(">H", i + 1) for i in range(n)) + b"\x09"
    offs = b"".join(struct.pack(">H", 8 + 3 * i) for i in range(n + 1))
    deep = (b"bplist00" + body + offs + bytes(6) + b"\x02\x02"
            + struct.pack(">QQQ", n + 1, 0, 8 + len(body)))
    assert _read(tmp_path, deep).error in (plistmedia.DAMAGED, plistmedia.NOTHING)
    raw = plistlib.dumps({"a": list(range(50)), "v": media["clip"]}, fmt=plistlib.FMT_BINARY)
    assert _read(tmp_path, raw).kind == "video"
    monkeypatch.setattr(plistmedia, "MAX_VALUES", 10)
    assert _read(tmp_path, plistlib.dumps(list(range(50)), fmt=plistlib.FMT_BINARY)
                 ).error.endswith("in the part that was searched")
    monkeypatch.setattr(plistmedia, "MAX_LIST_BYTES", 100)
    assert _read(tmp_path, raw).error == plistmedia.TOO_LARGE


@pytest.mark.parametrize("keep", [8, 9, 40, 200, 1000])
def test_a_list_cut_anywhere_is_damaged_and_never_raises(tmp_path, media, keep):
    assert _read(tmp_path, _keyed(media["clip"])[:keep]).error == plistmedia.DAMAGED


# -- known-hash lists on the file inside ----------------------------------------

def _hash_case(tmp_path, content: dict):
    ev = tmp_path / "ev"
    ev.mkdir()
    for n, b in content.items():
        (ev / n).write_bytes(b)
    c = open_case(tmp_path / "case", create=True)
    ingest_sources(c, [Source("ev", str(ev), include_other=True)])
    process(c, workers=1, similar=False)
    return c


def _set(case, tmp_path, name, values, kind="known"):
    p = tmp_path / f"{name}.csv"
    p.write_text("\n".join(values), encoding="utf-8")
    return hashdb.import_hashset(case.db, p, name=name, kind=kind)[0]


def _hits(case, name):
    raw = _row(case, name)["hashset_sources"]
    return [(s["name"], s["via"], s.get("of")) for s in json.loads(raw)] if raw else []


@pytest.fixture
def one(tmp_path, files, media):
    c = _hash_case(tmp_path, {"one.mp4": files["one.mp4"], "sound.mp4": files["sound.mp4"],
                              "piece.m4v": files["piece.m4v"], "plain.jpg": media["jpg"]})
    yield c
    c.close()


@pytest.mark.parametrize("algo", ["md5", "sha1", "sha256"])
def test_a_list_hits_the_file_inside_and_says_so(one, tmp_path, files, media, algo):
    def h(b):
        return hashlib.new(algo, b).hexdigest()
    _set(one, tmp_path, "inner", [h(media["clip"]) + ",2", h(_sound()), h(STYP), h(media["jpg"])])
    rematch_hashes(one)
    for n in ("one.mp4", "sound.mp4", "piece.m4v"):
        assert _hits(one, n) == [("inner", algo, "inside")]
        assert _row(one, n)[algo] == h(files[n])              # the row's own stay the list's
    assert _hits(one, "plain.jpg") == [("inner", algo, None)]  # an ordinary file as before
    assert _row(one, "one.mp4")["category"] == 2


@pytest.mark.parametrize("when", ["before processing", "re-check"])
def test_a_known_file_inside_is_found_when_nothing_can_be_drawn(tmp_path, files, media, when):
    inner = {"sound.mp4": _sound(), "start.mp4": _start(media["clip"]), "piece.m4v": STYP}
    ev = tmp_path / "ev"
    ev.mkdir()
    for n in inner:
        (ev / n).write_bytes(files[n])
    c = open_case(tmp_path / "case", create=True)
    try:
        ingest_sources(c, [Source("ev", str(ev), include_other=True)])
        if when == "re-check":
            process(c, workers=1, similar=False)
            assert not any(_hits(c, n) for n in inner)
        for algo in ("md5", "sha1", "sha256"):
            _set(c, tmp_path, algo, [hashlib.new(algo, b).hexdigest() + ",1"
                                     for b in inner.values()])
        if when == "re-check":
            from gleapp.web.app import create_app       # looked up here: see conftest
            client = create_app(str(c.root)).test_client()
            assert client.post("/api/rehash").status_code == 200
            for _ in range(600):
                job = client.get("/api/job").get_json()
                if not job["running"]:
                    break
                time.sleep(0.05)
            assert (job["running"], job["stage"]) == (False, "done")
        else:
            process(c, workers=1, similar=False)
        for n in inner:
            row = _row(c, n)
            assert row["error"] and not row["thumb"]
            assert set(_hits(c, n)) == {(a, a, "inside") for a in ("md5", "sha1", "sha256")}
            assert (row["category"], row["md5"]) == (1, hashlib.md5(files[n]).hexdigest())
    finally:
        c.close()


def test_a_set_with_both_files_and_a_set_that_is_removed(one, tmp_path, files, media):
    both = _set(one, tmp_path, "both", [_sha(media["clip"]), _sha(files["one.mp4"])])
    _set(one, tmp_path, "outer", [_sha(files["one.mp4"])])
    _set(one, tmp_path, "inner", [_sha(media["clip"])])
    rematch_hashes(one)
    assert set(_hits(one, "one.mp4")) == {("both", "sha256", None), ("both", "sha256", "inside"),
                                          ("outer", "sha256", None), ("inner", "sha256", "inside")}
    assert {s["name"]: s["hits"] for s in one.db.list_hashsets()} == {"both": 1, "outer": 1,
                                                                     "inner": 1}
    one.db.delete_hashset(both)
    rematch_hashes(one)
    assert set(_hits(one, "one.mp4")) == {("outer", "sha256", None), ("inner", "sha256", "inside")}
    assert one.db.drop_sources(name="outer") == 1
    assert _hits(one, "one.mp4") == [("inner", "sha256", "inside")]
    assert one.db.drop_sources(name="inner") == 1
    assert _row(one, "one.mp4")["hashset_hit"] is None


def test_known_good_and_notable_do_what_they_do_for_any_file(one, tmp_path, files, media):
    _set(one, tmp_path, "good", [_sha(media["clip"]), _sha(media["jpg"])], kind="known-good")
    rematch_hashes(one)
    assert {_row(one, n)["category"] for n in ("one.mp4", "plain.jpg")} == {0}
    assert _row(one, "one.mp4")["hashset_kind"] == "known-good"
    # the list itself in a notable set: that one leads, and both are told
    _set(one, tmp_path, "bad", [_sha(files["one.mp4"]) + ",1"])
    one.db.update_file(_row(one, "one.mp4")["id"], category=5)
    rematch_hashes(one)
    row = _row(one, "one.mp4")
    assert (row["hashset_hit"], row["hashset_kind"], row["category"]) == ("bad", "known", 1)
    assert _hits(one, "one.mp4") == [("bad", "sha256", None), ("good", "sha256", "inside")]


def test_a_project_vic_record_and_a_perceptual_hit_say_which_file(one, tmp_path, media):
    vic = tmp_path / "vic.json"
    vic.write_text(json.dumps({
        "@odata.context": "http://example.invalid/ProjectVic/DataModels/2.0.xml/US/$metadata#Media",
        "value": [{"MediaID": 77, "Category": 1, "Series": "S",
                   "MD5": hashlib.md5(media["clip"]).hexdigest()}]}), encoding="utf-8")
    hashstore.import_path(vic, name="VICS", kind="known")       # the store every case uses
    stash.add([(hashlib.md5(media["clip"]).hexdigest(), 2, "t")], one.db.scheme.id)
    rematch_hashes(one)
    row = _row(one, "one.mp4")
    assert _hits(one, "one.mp4") == [("VICS", "md5", "inside"),
                                     (stash.STASH_NAME, "md5-stash", "inside")]
    assert row["category"] == 1
    rec = json.loads(row["hashset_vic"])
    assert (rec["media_id"], rec["of"]) == (77, "inside")
    page = report.export_html(one, tmp_path / "v.html").read_text(encoding="utf-8")
    assert "VIC record is of" in page
    with open(report.export_csv(one, tmp_path / "v.csv"), newline="", encoding="utf-8") as fh:
        got = next(r for r in csv.DictReader(fh) if r["file_path"].endswith("one.mp4"))
    assert (got["vic_record_media_id"], got["vic_record_of"]) == ("77", plistmedia.FILE_INSIDE)
    # a perceptual hash is of the picture inside, also on a row matched before that was kept
    near = tmp_path / "near.json"
    near.write_text(json.dumps([{"PHash": row["phash"]}]), encoding="utf-8")
    for s in hashstore.sets():
        hashstore.delete_set(s["id"])
    stash.clear()
    hashdb.import_hashset(one.db, near, name="near", kind="known")
    rematch_hashes(one)
    assert _hits(one, "one.mp4") == [("near", "phash~0", "inside")]
    assert plistmedia.hit_is_of(row, {"name": "near", "via": "phash~0"}) == plistmedia.FILE_INSIDE


def test_every_way_out_says_which_file_was_hit(one, tmp_path, files, media):
    _set(one, tmp_path, "inner", [_sha(media["clip"]), _sha(media["jpg"])])
    _set(one, tmp_path, "outer", [_sha(files["sound.mp4"])])
    rematch_hashes(one)
    inside, itself = plistmedia.FILE_INSIDE, plistmedia.LIST_ITSELF
    want = {"one.mp4": inside, "sound.mp4": itself, "plain.jpg": ""}
    with open(report.export_csv(one, tmp_path / "r.csv"), newline="", encoding="utf-8") as fh:
        rows = {Path(r["file_path"]).name: r for r in csv.DictReader(fh)}
    assert {n: rows[n]["hashset_of"] for n in want} == want
    assert rows["one.mp4"]["hash_matches"] == f"Hash set (inner): {inside}"
    assert rows["plain.jpg"]["hash_matches"] == "Hash set (inner)"
    got = json.loads(report.export_json(one, tmp_path / "r.json").read_text(encoding="utf-8"))
    for f in got["files"]:
        n = Path(f["file_path"]).name
        if n in want:
            assert f["hashset_of"] == want[n]
            assert [s.get("of", "") for s in f["hashset_sources"]] == [want[n]]
    page = report.export_html(one, tmp_path / "r.html", fields=["name", "hashset"]
                              ).read_text(encoding="utf-8")
    assert f"inner: {inside}" in page and f"outer: {itself}" in page
    lava.export_lava(one, tmp_path / "lava")
    with contextlib.closing(sqlite3.connect(next((tmp_path / "lava").glob("*.db")))) as db:
        tables = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        hits = next(t for t in tables if "known_hash_set_hits" in t.lower())
        told = dict(db.execute(f'SELECT file_name, hit_is_of FROM "{hits}"'))
        assert {Path(k).name: v or "" for k, v in told.items()} == want
        listed = next(t for t in tables if "media_files" in t.lower())
        assert {inside, itself} <= {v for (v,) in db.execute(
            f'SELECT known_hash_set_is_of FROM "{listed}"')}
    from gleapp.web.app import create_app       # looked up here: see conftest
    client = create_app(str(one.root)).test_client()
    for q, names in (("hashset_name=*inside", {"one.mp4"}), ("hashset_name=inner", {"one.mp4",
                     "plain.jpg"}), (f"q={hashlib.md5(media['clip']).hexdigest()}", {"one.mp4"})):
        found = client.get(f"/api/files?{q}").get_json()["files"]
        assert {Path(f["rel_path"]).name for f in found} == names
        assert all("inside_desc" in f for f in found)


@pytest.mark.parametrize("evidence", ["there", "gone", "other", "same file in another list"])
def test_rows_read_before_the_hashes_were_kept_get_only_those(one, tmp_path, media, evidence):
    fid = _row(one, "one.mp4")["id"]
    old = {k: v for k, v in _info(_row(one, "one.mp4")).items() if k not in ("md5", "sha1")}
    kf = one.db.keyframes_for(fid)[0]["id"]
    one.db.replace_keyframe_faces(kf, fid, [{"bbox": (1, 1, 9, 9), "score": 0.9}])
    one.db.update_file(fid, inside_info=json.dumps(old), faces=1)
    one.db.commit()

    def state():
        return ({k: v for k, v in dict(one.db.get_file(fid)).items()
                 if k != "inside_info" and not k.startswith("hashset_")},
                [k["id"] for k in one.db.keyframes_for(fid)],
                one.db.conn.execute("SELECT COUNT(*) FROM faces").fetchone()[0])
    before = state()
    assert before[2] == 1
    _set(one, tmp_path, "inner", [hashlib.md5(b).hexdigest()
                                  for b in (media["clip"], media["bigger"])], kind="other")
    rematch_hashes(one)
    assert _hits(one, "one.mp4") == []                       # a re-check opens no evidence
    path = tmp_path / "ev" / "one.mp4"
    if evidence == "gone":
        path.unlink()
    elif evidence == "other":
        path.write_bytes(_keyed(media["bigger"]))
    elif evidence != "there":
        path.write_bytes(_keyed(media["clip"], 5))
    process(one, workers=1, similar=False)
    assert state() == before
    there = evidence in ("there", "same file in another list")
    assert _hits(one, "one.mp4") == ([("inner", "md5", "inside")] if there else [])
    new = _info(_row(one, "one.mp4"))
    assert ("md5" in new) is there
    assert {k: v for k, v in new.items() if k not in ("md5", "sha1")} == old


# ---- lists whose names have no extension ----------------------------------------------
@pytest.fixture(scope="module")
def bare(files):
    """Name in the evidence -> bytes. The names have no extension but the last."""
    return {"video": files["one.mp4"], "several": files["several.mp4"],
            "picture": files["picture.mp4"], "sound": files["sound.mp4"],
            "start": files["start.mp4"], "piece": files["piece.m4v"],
            "nothing": files["nothing.mp4"], "damaged": files["damaged.mp4"],
            "xml": files["xml.mp4"], "picture.caar": files["picture.mp4"]}


KEPT = {"video": "video", "several": "video", "picture": "image"}


def _nested(z: io.BytesIO, bare):
    with zipfile.ZipFile(z, "w") as inner:
        for n, b in bare.items():
            inner.writestr(n, b)
    return z.getvalue()


@pytest.mark.parametrize("stage", [False, True])
@pytest.mark.parametrize("how", ["folder", "zip", "tar", "tar.gz", "nested", "E01"])
def test_a_list_without_an_extension_is_listed_for_a_picture_or_video_inside(
        how, stage, bare, media, tmp_path):
    if how == "folder":
        src = Source("ev", str(tmp_path / "ev"), stage=stage)
        (tmp_path / "ev").mkdir()
        for n, b in bare.items():
            (tmp_path / "ev" / n).write_bytes(b)
    elif how in ("zip", "nested"):
        src = Source("ev", str(tmp_path / "ev.zip"), kind="archive", stage=stage)
        with zipfile.ZipFile(tmp_path / "ev.zip", "w") as z:
            for n, b in ({"in.zip": _nested(io.BytesIO(), bare)} if how == "nested"
                         else bare).items():
                z.writestr("app/" + n, b)
    elif how == "E01":
        # FAT short names: the .caar list becomes .CAA
        fat = [(n.partition(".")[0].upper(), n.partition(".")[2][:3].upper(), b,
                (2023, 6, 1, 12, 30, 0)) for n, b in bare.items()]
        src = Source("ev", str(write_ewf(tmp_path, "acq", build_fat32(fat))[0]),
                     kind="archive", stage=stage)
    else:
        src = Source("ev", str(tmp_path / f"ev.{how}"), kind="archive", stage=stage)
        with tarfile.open(src.path, "w:gz" if how == "tar.gz" else "w") as t:
            for n, b in bare.items():
                member = tarfile.TarInfo("app/" + n)
                member.size = len(b)
                t.addfile(member, io.BytesIO(b))
    c = open_case(tmp_path / "case", create=True)
    ingest_sources(c, [src])
    process(c, workers=2, similar=False)
    rows = {Path(r["rel_path"]).name.lower(): r for r in c.db.iter_files()
            if r["kind"] != "archive"}
    assert {n: r["kind"] for n, r in rows.items()} == KEPT
    for n, inner in (("video", media["clip"]), ("several", media["bigger"]),
                     ("picture", media["jpg"])):
        r = rows[n]
        # the row's hashes are the list's, those of the file inside are beside them
        assert (r["sha256"], r["size"], r["error"]) == (_sha(bare[n]), len(bare[n]), None)
        assert r["thumb"] and _info(r)["sha256"] == _sha(inner)
    assert _info(rows["several"])["found"] == 3
    c.close()


class _Logical:
    """What the reader gives for an L01, as far as the listing uses it."""
    checksum_errors: list = []

    def __init__(self, path, entries):
        self.paths, self.logical_entries = [str(path)], entries
        self.format = archive.ewfprobe.FORMAT_L01

    def open_entry(self, entry):
        return entry.fin()

    def close(self):
        """Nothing to release."""


def _entry(name, data, fin=None):
    return types.SimpleNamespace(names=(name,), path=name, size=len(data), times={},
                                 is_folder=False, md5=None, sha1=None,
                                 fin=fin or (lambda: io.BytesIO(data)))


def test_logical_evidence_lists_them_and_counts_one_it_cannot_read(
        bare, tmp_path, monkeypatch):
    class Fails(io.BytesIO):
        def read(self, n=-1):
            if self.tell() >= 16:
                raise OSError("unreadable")
            return super().read(n)

    ev = tmp_path / "ev.L01"
    ev.write_bytes(b"LVF\x09\x0d\x0a\xff\x00" + bytes(4096))
    image = _Logical(ev, [_entry(n, b) for n, b in bare.items()]
                     + [_entry("lost", bare["video"], lambda: Fails(bare["video"]))])
    monkeypatch.setattr(archive.ewfprobe, "open_ewf", lambda *a, **k: image)
    archive._drop_logical(ev)                            # pylint: disable=protected-access
    c = open_case(tmp_path / "case", create=True)
    archive.ingest_archive(c, Source("ev", str(ev), kind="archive"))
    assert {r["orig_path"]: r["kind"] for r in c.db.iter_files()} == KEPT
    assert c.db.get_meta(f"{archive._meta_key('ev')}:failed") == "1"  # pylint: disable=protected-access
    archive._drop_logical(ev)                            # pylint: disable=protected-access
    c.close()


def test_a_list_that_cannot_be_read_is_counted_and_the_rest_is_listed(bare, tmp_path):
    with zipfile.ZipFile(tmp_path / "ev.zip", "w") as z:
        for n in ("bad", "video"):
            z.writestr("app/" + n, bare["video"])
    raw = bytearray((tmp_path / "ev.zip").read_bytes())
    raw[raw.index(b"bplist00") + 100] ^= 0xFF            # its checksum no longer matches
    (tmp_path / "ev.zip").write_bytes(raw)
    c = open_case(tmp_path / "case", create=True)
    ingest_sources(c, [Source("ev", str(tmp_path / "ev.zip"), kind="archive")])
    assert [Path(r["rel_path"]).name for r in c.db.iter_files()] == ["video"]
    assert c.db.get_meta(f"{archive._meta_key('ev')}:failed") == "1"  # pylint: disable=protected-access
    c.close()


def test_a_list_in_a_folder_that_cannot_be_read_is_listed_with_the_error(
        bare, tmp_path, monkeypatch):
    ev = tmp_path / "ev"
    ev.mkdir()
    for n in ("bad", "nothing", "video"):
        (ev / n).write_bytes(bare["video" if n == "bad" else n])

    def fails(*_a, **_k):
        raise OSError(5, "Input/output error")
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda p: fails() if p.name == "bad" else real(p))
    c = open_case(tmp_path / "case", create=True)
    ingest_sources(c, [Source("ev", str(ev))])
    assert {r["rel_path"]: r["kind"] for r in c.db.iter_files()} == {
        "bad": "other", "video": "video"}
    hashes = pipeline.crypto_hashes
    monkeypatch.setattr(pipeline, "crypto_hashes",
                        lambda p, *a: fails() if Path(p).name == "bad" else hashes(p, *a))
    process(c, workers=1, similar=False)
    assert "Input/output error" in _row(c, "bad")["error"] and not _row(c, "video")["error"]
    c.close()


def test_an_archive_an_earlier_version_got_nothing_from_is_opened_again(
        bare, tmp_path, monkeypatch):
    (tmp_path / "ev").mkdir()
    (tmp_path / "ev" / "in.zip").write_bytes(_nested(io.BytesIO(), {"picture": bare["picture"]}))
    c = open_case(tmp_path / "case", create=True)
    with monkeypatch.context() as earlier:
        earlier.setattr(nested, "MARK_GENERATION", 3)
        earlier.setattr(nested, "kind_in_list", lambda *a: "other")
        ingest_sources(c, [Source("ev", str(tmp_path / "ev"))])
    assert [r["kind"] for r in c.db.iter_files()] == ["archive"]
    nested.expand_containers(c)
    assert sorted(r["kind"] for r in c.db.iter_files()) == ["archive", "image"]
    c.close()


def test_what_is_read_whole_while_listing_has_a_limit(bare, monkeypatch):
    data, asked = bare["picture"], []

    def read():
        asked.append(1)
        return data

    def kind(ext="", head=data[:16], size=len(data), get=read):
        return kind_in_list(ext, head, size, get)

    assert kind() == "image" and len(asked) == 1
    # another extension, or no property list: decided without reading it
    assert kind(ext=".caar") == kind(head=b"plain text") == "other" and len(asked) == 1
    monkeypatch.setattr(plistmedia, "MAX_LIST_BYTES", len(data) - 1)
    assert kind() == "other" and len(asked) == 1
    monkeypatch.setattr(plistmedia, "MAX_LIST_BYTES", len(data))
    for error in (OSError("gone"), MemoryError()):
        def fails(error=error):
            raise error
        assert kind(get=fails) == "other"
    # a read that ends early is a failure too, not a list with nothing inside
    unread = []
    assert kind_in_list("", data[:16], len(data), lambda: data[:-9], unread) == "other"
    assert unread[0].reason == "short read"


def test_a_list_cut_anywhere_never_stops_the_listing(bare):
    data = bare["picture"]
    for keep in [*range(8, 60), *range(60, len(data), 211), len(data) - 1]:
        cut = data[:keep]
        assert kind_in_list("", cut[:16], keep, lambda cut=cut: cut) == "other"


def test_a_deleted_list_without_an_extension_is_recovered(bare, tmp_path, monkeypatch):
    """The reader's own recovery is tested in test_ntfs_deleted; here it is given a
    deleted record that holds each list."""
    c = open_case(tmp_path / "case", create=True)
    image = write_ewf(tmp_path, "acq", build_fat32(
        [("NOTES", "TXT", b"text", (2023, 6, 1, 12, 30, 0))]))[0]
    ingest_sources(c, [Source("ev", str(image), kind="archive")])
    gone = [types.SimpleNamespace(name=n, size=len(b), is_dir=False, recoverable=True,
                                  data=b, first_cluster=100 + i, times=None)
            for i, (n, b) in enumerate(bare.items())]
    monkeypatch.setattr(archive.qnxprobe.Fat32Walker, "deleted_files", lambda self: gone)
    monkeypatch.setattr(archive.qnxprobe.Fat32Walker, "read_deleted",
                        lambda self, e, limit=None: iter([e.data[:limit]]))
    assert archive.recover_deleted(c, "ev")[0] == len(KEPT)
    assert {r["orig_name"]: r["kind"] for r in c.db.iter_files("origin='deleted'")} == KEPT
    c.close()
