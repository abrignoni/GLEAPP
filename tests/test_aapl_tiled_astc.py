"""AAPL snapshots that hold ASTC 4x4 blocks in 32x32-block Morton tiles decode with every
pixel from its own block, in both bit orders, and a cut-short tiled file is refused."""

import random
import struct
from pathlib import Path

import pytest

from gleapp import imaging

pytest.importorskip("texture2ddecoder")

_decode_ktx1 = imaging._decode_ktx1  # pylint: disable=protected-access
_image_scale = imaging._image_scale  # pylint: disable=protected-access


def _void(red, green, blue):
    """A valid ASTC void-extent block: one solid colour."""
    def channel(value):
        return struct.pack("<H", value * 257)
    return bytes.fromhex("fcfdffffffffffff") + channel(red) + channel(green) + channel(blue) + channel(255)


def _morton(a, b):
    """a in the even bits, b in the odd bits."""
    value = 0
    for bit in range(5):
        value |= ((a >> bit) & 1) << (2 * bit) | ((b >> bit) & 1) << (2 * bit + 1)
    return value


def _blocks(w, h, seed):
    rng = random.Random(seed)
    bx, by = -(-w // 4), -(-h // 4)
    return bx, by, [(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(bx * by)]


def _tiled_payload(w, h, colours, swapped):
    bx, by = -(-w // 4), -(-h // 4)
    tx, ty = -(-bx // 32), -(-by // 32)
    out = bytearray((tx * ty * 1024 + 1) * 16)
    for y in range(by):
        for x in range(bx):
            local = _morton(y % 32, x % 32) if swapped else _morton(x % 32, y % 32)
            idx = ((y // 32) * tx + x // 32) * 1024 + local
            out[idx * 16:(idx + 1) * 16] = _void(*colours[y * bx + x])
    return bytes(out)


def _aapl(w, h, payload, word12):
    head = [0] * 13
    head[4], head[5], head[6], head[7], head[10], head[12] = 0x93B0, 0x1908, w, h, 1, word12
    body = struct.pack("<13I", *head)
    chunk = struct.pack("<I", 0) + payload
    return (b"AAPL\r\n\x1a\n" + struct.pack("<I", len(body)) + b"HEAD" + body
            + struct.pack("<I", len(chunk)) + b"astc" + chunk)


def _wrong_pixels(img, w, h, colours):
    bx = -(-w // 4)
    px = img.convert("RGB").load()
    return sum(1 for y in range(h) for x in range(w) if px[x, y] != colours[(y // 4) * bx + x // 4])


@pytest.mark.parametrize("name, swapped", [("ABC@3x.ktx", False), ("ABC@2x.ktx", True), ("ABC.atx", False)])
def test_tiled_snapshot_decodes_in_the_order_its_scale_names(tmp_path, name, swapped):
    w, h = 132, 260                       # 33x65 blocks on a 64x96-block surface
    _bx, _by, colours = _blocks(w, h, 7)
    path = tmp_path / name
    path.write_bytes(_aapl(w, h, _tiled_payload(w, h, colours, swapped), 1))
    img = _decode_ktx1(path)
    assert img is not None and img.size == (w, h)
    assert _wrong_pixels(img, w, h, colours) == 0


def test_scale_comes_from_the_evidence_name_when_the_bytes_are_a_copy(tmp_path):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 8)
    copy = tmp_path / "cache" / "4711.ktx"
    copy.parent.mkdir()
    copy.write_bytes(_aapl(w, h, _tiled_payload(w, h, colours, True), 1))
    img = _decode_ktx1(copy, "/private/var/x/SplashBoard/Snapshots/app/ABC@2x.ktx")
    assert _wrong_pixels(img, w, h, colours) == 0
    # a folder name holding @2x.ktx is not a file name
    assert _image_scale("/case@2x.ktx/ABC.ktx") is None


def test_linear_snapshot_is_unchanged(tmp_path):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 9)
    path = tmp_path / "ABC@2x.ktx"
    path.write_bytes(_aapl(w, h, b"".join(_void(*c) for c in colours), 0))
    assert _wrong_pixels(_decode_ktx1(path), w, h, colours) == 0


def test_cut_short_tiled_snapshot_is_refused(tmp_path):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 10)
    payload = _tiled_payload(w, h, colours, False)
    path = tmp_path / "ABC@3x.ktx"
    path.write_bytes(_aapl(w, h, payload[: len(payload) // 2], 1))
    assert _decode_ktx1(path) is None


def test_flagged_texture_at_the_linear_length_is_refused(tmp_path):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 11)
    path = tmp_path / "ABC@3x.ktx"
    path.write_bytes(_aapl(w, h, b"".join(_void(*c) for c in colours), 1))
    assert _decode_ktx1(path) is None


def test_word_12_is_read_only_from_inside_head(tmp_path):
    # An 11-word HEAD, then a chunk whose ID would read as word 12 = 1 if the
    # parser looked past the end of HEAD. The texture is linear and must stay so.
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 12)
    head = struct.pack("<11I", 0, 0, 0, 0, 0x93B0, 0x1908, w, h, 1, 1, 1)
    fill = struct.pack("<I", 1) + bytes(12)
    chunk = struct.pack("<I", 0) + b"".join(_void(*c) for c in colours)
    data = (b"AAPL\r\n\x1a\n" + struct.pack("<I", len(head)) + b"HEAD" + head
            + struct.pack("<I", len(fill)) + struct.pack("<I", 1) + fill
            + struct.pack("<I", len(chunk)) + b"astc" + chunk)
    path = tmp_path / "ABC@3x.ktx"
    path.write_bytes(data)
    assert _wrong_pixels(_decode_ktx1(path), w, h, colours) == 0


def test_texture_previews_use_a_versioned_cache_name():
    assert imaging.preview_cache_name(7, ".KTX") == f"7.tex{imaging.TEXTURE_PREVIEW_VERSION}.jpg"
    assert imaging.preview_cache_name(7, ".heic") == "7.jpg"


@pytest.mark.parametrize("word12", [0, 2])
def test_tiled_length_needs_word_12_set(tmp_path, word12):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 13)
    path = tmp_path / "ABC@3x.ktx"
    path.write_bytes(_aapl(w, h, _tiled_payload(w, h, colours, False), word12))
    assert _decode_ktx1(path) is None


def test_linear_length_needs_word_12_clear(tmp_path):
    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 14)
    path = tmp_path / "ABC@3x.ktx"
    path.write_bytes(_aapl(w, h, b"".join(_void(*c) for c in colours), 2))
    assert _decode_ktx1(path) is None


@pytest.mark.parametrize("fmt", ["zip", "tar"])
@pytest.mark.parametrize("stage", [False, True])
def test_a_snapshot_from_an_archive_is_untiled_in_the_order_its_evidence_name_gives(
        tmp_path, fmt, stage):
    """An archive member is copied (staged, or on demand) under a digest name, so its
    @2x has to come from the name it had in the evidence, for processing, for the
    thumbnail a forced pass rewrites, and for the full-size view."""
    # pylint: disable=import-outside-toplevel,too-many-locals
    import tarfile
    import zipfile
    from gleapp.case import open_case, parse_source_spec
    from gleapp.hashing import perceptual_hashes
    from gleapp.pipeline import ingest_sources, process
    from gleapp.web.app import create_app

    w, h = 132, 260
    _bx, _by, colours = _blocks(w, h, 15)
    data = _aapl(w, h, _tiled_payload(w, h, colours, True), 1)
    member = "private/var/mobile/Library/SplashBoard/Snapshots/sceneID/ABC@2x.ktx"
    zpath = tmp_path / f"extraction.{fmt}"
    if fmt == "zip":
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr(member, data)
    else:
        src = tmp_path / "tarsrc" / member
        src.parent.mkdir(parents=True)
        src.write_bytes(data)
        with tarfile.open(zpath, "w") as t:
            t.add(tmp_path / "tarsrc" / "private", arcname="private")
    named = tmp_path / "named" / "ABC@2x.ktx"
    named.parent.mkdir()
    named.write_bytes(data)

    case = open_case(tmp_path / "case", create=True, examiner="t")
    sources, _ = parse_source_spec(str(zpath))
    sources[0].stage = stage
    ingest_sources(case, sources)
    process(case, workers=1, keyframes=0, screen=False, similar=False)
    rows = [r for r in case.db.iter_files() if r["orig_name"] == "ABC@2x.ktx"]
    assert len(rows) == 1
    row = rows[0]
    assert Path(row["path"]).name != "ABC@2x.ktx"     # the copy's name lost the scale
    assert row["error"] is None, row["error"]

    right = perceptual_hashes(imaging.load_for_processing(named, name="ABC@2x.ktx"))
    wrong = perceptual_hashes(imaging.load_for_processing(named, name=row["path"]))
    assert right != wrong                               # the order does show in the hashes
    assert {k: row[k] for k in right} == right

    # A case processed by an older decoder keeps its thumbnail through a normal
    # pass; a forced pass writes the one the right decode makes.
    thumb = Path(case.thumb_dir) / row["thumb"]
    made = thumb.read_bytes()
    thumb.write_bytes(b"left by an older decoder")
    process(case, workers=1, keyframes=0, screen=False, similar=False)
    assert thumb.read_bytes() == b"left by an older decoder"
    process(case, force=True, workers=1, keyframes=0, screen=False, similar=False)
    assert thumb.read_bytes() == made
    file_id = row["id"]
    case.close()

    cl = create_app(None).test_client()
    assert cl.post("/api/case/open", json={"path": str(tmp_path / "case")}).status_code == 200
    r = cl.get(f"/view/{file_id}")
    assert r.status_code == 200
    right_view, wrong_view = tmp_path / "right.jpg", tmp_path / "wrong.jpg"
    assert imaging.transcode_isolated(named, right_view, name="ABC@2x.ktx")
    assert imaging.transcode_isolated(named, wrong_view, name=str(Path(row["path"]).name))
    assert right_view.read_bytes() != wrong_view.read_bytes()
    assert r.data == right_view.read_bytes()
