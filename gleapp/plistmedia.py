"""Pictures and videos an app stored inside a binary property list.

The Facebook iPhone app keeps cached videos under a video's name in files that are binary
property lists; other apps may do the same. Measured on five public iPhone images: 1,408
files named ``.mp4`` or ``.m4v`` (1,405 different contents) in the video caches of the app
``com.facebook.Facebook`` were keyed archives of one object, class
``FBVideoPrefetchedData``, with the media under ``DATA`` and a number under
``TOTAL_VIDEO_LENGTH``. That number was never smaller than the data, and was larger in
1,329. In many the inner MP4 has a sound track and no picture track.

The file in the evidence stays the entry in the case: its name, path, size, MD5, SHA1 and
SHA256 are the property list's. What is drawn or played, and what is read from that
(dimensions, duration, perceptual hash, faces, embedded metadata), comes from the inner
file. It is taken out under ``<case>/tmp/`` for processing and for reports, then removed;
for the viewer it is kept under ``<case>/cache/`` until the cache is full.
``files.inside_info`` records what was found.

The list is read with ``plistlib``, never searched for bytes, and a data value counts only
when its own first bytes are those of a picture or video GLEAPP reads, or of a piece of a
segmented MP4.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import plistlib
import struct
import uuid
from pathlib import Path
from typing import NamedTuple

from . import archive
from .ingest import _kind_from_magic
from .vendor.exoprobe import track_handlers

MAGIC = b"bplist00"
# the largest of those above was 30 MB
MAX_LIST_BYTES = 256 * 1024 * 1024
# values looked at in one list; a longer one is said to be only partly searched
MAX_VALUES = 1_000_000
LENGTH_KEY = "TOTAL_VIDEO_LENGTH"

# a piece of a segmented video that starts without the header its frames need
_PIECES = (b"styp", b"sidx", b"moof")

PREFIX = "Property list, not a picture or video: "
DAMAGED = PREFIX + "it could not be read, and may be damaged"
TOO_LARGE = PREFIX + f"larger than the {MAX_LIST_BYTES // 1024 ** 2} MB limit, so not opened"
NOTHING = PREFIX + "no picture or video that GLEAPP reads was found inside it"
SOUND = "Property list with sound only inside it: no picture track, so nothing can be drawn"
START = ("Property list with only the start of a video inside it: the header, and no picture "
         "data to draw")
PIECE = ("Property list with a piece of a video inside it: a stream segment without its "
         "header, so nothing can be drawn")

# which one of several is shown
_ORDER = {"video": 2, "image": 1, "sound": 0}

# in a report or the viewer, before the reason
NOT_GIVEN = "The file inside the property list could not be taken out"

_PLIST_ERRORS = (plistlib.InvalidFileException, ValueError, TypeError, KeyError, IndexError,
                 OverflowError, RecursionError, MemoryError, struct.error, AttributeError)


# what an earlier version may have read into the row by taking the list itself for a
# video: cleared the first time the row is read as a list
_FROM_DECODING = {"width": None, "height": None, "duration": None, "thumb": None,
                  "ahash": None, "phash": None, "dhash": None, "faces": 0, "skin_ratio": None}


def cleared(row) -> dict:
    """The fields to start a list's result from."""
    return {} if _info(row) else dict(_FROM_DECODING)


class Found(NamedTuple):
    """What a list holds. ``kind`` is ``image``, ``video``, ``sound`` or None, ``data``
    the inner file when there is one to show or play, ``error`` why nothing is drawn, and
    ``info`` the text for ``files.inside_info``, or None."""

    kind: str | None
    ext: str
    data: bytes | None
    info: str | None
    error: str | None


def is_property_list(path: str | Path) -> bool:
    """A binary property list, by its first bytes."""
    try:
        with open(path, "rb") as fh:
            return fh.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _ext(data: bytes, kind: str) -> str:
    """An extension for the copy, so that a browser and the decoders know it."""
    h = data[:12]
    for sig, ext in ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG", ".png"), (b"GIF8", ".gif"),
                     (b"BM", ".bmp"), (b"II*\x00", ".tif"), (b"MM\x00*", ".tif"),
                     (b"\x00\x00\x00\x0cjP", ".jp2"), (b"\xff\x4f\xff\x51", ".j2k"),
                     (b"\x1aE\xdf\xa3", ".webm"), (b"FLV", ".flv")):
        if h.startswith(sig):
            return ext
    if h[:4] == b"RIFF":
        return ".webp" if h[8:12] == b"WEBP" else ".avi"
    if kind == "image":
        return ".avif" if h[8:12] in (b"avif", b"avis") else ".heic"
    return ".mov" if h[8:12] == b"qt  " else ".mp4"


def _mp4_holds(data: bytes) -> str:
    """``"sound"`` for an MP4 whose header lists sound tracks and nothing else,
    ``"start"`` for one that ends before any media data, else ``""``."""
    pos, seen = 0, set()
    while pos + 16 <= len(data):
        size, typ = struct.unpack_from(">I4s", data, pos)
        if size == 1:
            size = struct.unpack_from(">Q", data, pos + 8)[0]
        if size < 8:
            break
        if typ == b"moov":
            try:
                if set(track_handlers(data[pos:pos + size])) == {"soun"}:
                    return "sound"
            except (struct.error, ValueError, IndexError):       # a damaged header
                return ""
        seen.add(typ)
        pos += size
    # the boxes have to fill the data: one cut short may be the media data itself
    whole = pos == len(data) and b"moov" in seen and not seen & {b"mdat", b"moof"}
    return "start" if whole else ""


def _values(root) -> tuple[list, bool]:
    """Every container and data value once, and whether the whole list was looked at.
    Kept on a stack, and each object once: a list may refer to one object many times,
    or to itself."""
    todo, seen, out, looked = [root], set(), [], 0
    while todo:
        v = todo.pop()
        looked += 1
        if looked > MAX_VALUES:
            return out, False
        if isinstance(v, (dict, list, tuple, bytes)):
            if id(v) in seen:
                continue
            seen.add(id(v))
            out.append(v)
            if not isinstance(v, bytes):
                inner = v.values() if isinstance(v, dict) else v
                if len(todo) + len(v) > MAX_VALUES:
                    return out, False
                todo.extend(inner)
    return out, True


def _stated_length(root, values: list) -> int | None:
    """The number under ``TOTAL_VIDEO_LENGTH``, when the list has exactly one."""
    objects = root.get("$objects") if isinstance(root, dict) else None
    got = set()
    for v in values:
        if isinstance(v, dict) and LENGTH_KEY in v:
            n = v[LENGTH_KEY]
            if isinstance(n, plistlib.UID) and isinstance(objects, list) and n.data < len(objects):
                n = objects[n.data]
            if isinstance(n, int) and not isinstance(n, bool) and n > 0:
                got.add(n)
    return got.pop() if len(got) == 1 else None


def read(path: str | Path) -> Found:
    """The picture or video inside the property list at ``path``.

    With several inside, the largest video, else the largest picture, else the largest
    with sound only; the count is recorded. Never raises for what the list holds; an ``OSError``
    from reading the file is the caller's.
    """
    if os.path.getsize(path) > MAX_LIST_BYTES:
        return Found(None, "", None, None, TOO_LARGE)
    try:
        data = Path(path).read_bytes()
    except MemoryError:
        return Found(None, "", None, None, DAMAGED)
    return look_in(data)


def look_in(plist: bytes) -> Found:
    """``read`` for a list that is in memory. The caller has checked its size."""
    try:
        root = plistlib.loads(plist)
        values, whole = _values(root)
    except _PLIST_ERRORS:
        return Found(None, "", None, None, DAMAGED)
    media: dict[bytes, tuple[str, bytes]] = {}
    pieces: dict[bytes, bytes] = {}
    for v in values:
        if not isinstance(v, bytes):
            continue
        kind = _kind_from_magic(v[:16])
        if kind in ("image", "video"):
            if v[4:8] == b"ftyp" and kind == "video" and _mp4_holds(v) == "sound":
                kind = "sound"
            media.setdefault(hashlib.sha256(v).digest(), (kind, v))
        elif v[4:8] in _PIECES:
            pieces.setdefault(hashlib.sha256(v).digest(), v)
    if not media and not pieces:
        return Found(None, "", None, None,
                     NOTHING if whole else NOTHING + " in the part that was searched")
    if media:
        digest, (kind, data) = max(media.items(), key=lambda m: (_ORDER[m[1][0]], len(m[1][1])))
    else:
        digest, data = max(pieces.items(), key=lambda m: len(m[1]))
        kind = "piece"
    # all three, so that a hash list of any kind can be matched on it (hashdb.match_all)
    info = {"kind": kind, "size": len(data), "sha256": digest.hex(),
            "md5": hashlib.md5(data, usedforsecurity=False).hexdigest(),
            "sha1": hashlib.sha1(data, usedforsecurity=False).hexdigest(),
            "found": len(media) or len(pieces)}
    if not whole:
        info["searched"] = "part"
    length = _stated_length(root, values)
    if length is not None:
        info["stated_length"] = length
    if kind == "piece":
        return Found(None, "", None, json.dumps(info), PIECE)
    error = SOUND if kind == "sound" else None
    if kind == "video" and data[4:8] == b"ftyp" and _mp4_holds(data) == "start":
        error = START
    return Found(kind, _ext(data, kind), data, json.dumps(info), error)


class Unavailable(OSError):
    """The inner file a row records cannot be given now. The text says why."""


def _again(row, local: str | Path) -> Found:
    """The inner file the row records, read once more. Raises ``Unavailable`` when the
    list cannot be read or holds another file now: the list itself, or another file, is
    never given in its place."""
    try:
        found = read(local)
    except OSError as exc:
        raise Unavailable(f"{NOT_GIVEN}: {exc.strerror or type(exc).__name__}") from exc
    if found.data is None:
        raise Unavailable(f"{NOT_GIVEN}: {found.error}")
    if hashlib.sha256(found.data).hexdigest() != _info(row).get("sha256"):
        raise Unavailable(f"{NOT_GIVEN}: its SHA-256 is not the one recorded in the case")
    return found


def _name(file_id: int, ext: str) -> str:
    # the row id: unique in the case and the same on every run, which the
    # thumbnails, named from this path, rely on
    return f"inside-{file_id}{ext}"


def write_copy(folder: str | Path, file_id: int, found: Found, name: str = "") -> Path:
    """The inner file, written into ``folder``. It is moved to its name once it is
    whole, so a run that stops part way leaves no short copy under it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (name or _name(file_id, found.ext))
    part = folder / f"{dest.name}.{uuid.uuid4().hex}.part"
    try:
        part.write_bytes(found.data)
        os.replace(part, dest)
    finally:
        with contextlib.suppress(OSError):
            part.unlink()
    return dest


def has_media(row) -> bool:
    """True when a run found something inside this row's property list to show or play."""
    return _info(row).get("kind") in _ORDER


@contextlib.contextmanager
def opened(case_root: str | Path, row, local: str | Path):
    """``local`` itself, or, for a row whose picture or video sits in a property list,
    a copy of it that is there for the length of the block. For a report. Raises
    ``Unavailable`` when that copy cannot be made."""
    if not has_media(row):
        yield Path(local)
        return
    found = _again(row, local)
    # a name of its own: a run may have the row's copy under its name at the same time
    tmp = Path(case_root) / archive.TMP_DIR
    dest = tmp / f"inside-{row['id']}-{uuid.uuid4().hex}{found.ext}"
    with archive.in_use(dest):
        try:
            try:
                write_copy(tmp, row["id"], found, dest.name)
            except OSError as exc:
                raise Unavailable(f"{NOT_GIVEN}: {exc.strerror or type(exc).__name__}") from exc
            yield dest
        finally:
            with contextlib.suppress(OSError):
                dest.unlink()


def cached(case_root: str | Path, row, local: str | Path) -> Path:
    """The same for the viewer, which reads a video in many requests: a copy under
    ``<case>/cache/`` that stays until the cache is full. Raises ``Unavailable`` as
    ``opened`` does."""
    if not has_media(row):
        return Path(local)
    cache = Path(case_root) / archive.CACHE_DIR
    name = f"inside-{row['id']}-{str(_info(row).get('sha256'))[:16]}"
    for hit in cache.glob(name + ".*"):
        if hit.suffix != ".part":
            with contextlib.suppress(OSError):
                os.utime(hit, None)
            return hit
    found = _again(row, local)
    dest = write_copy(cache, row["id"], found, name + found.ext)
    archive.evict_cache(cache, keep=dest)
    return dest


def _info(row) -> dict:
    raw = row["inside_info"] if "inside_info" in row.keys() else None
    try:
        got = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def hashes(row) -> dict:
    """The hashes of the file inside this row's property list, by algorithm; empty for
    any other row."""
    return {k: v for k, v in _info(row).items() if k in ("md5", "sha1", "sha256") and v}


def hashes_missing(row) -> bool:
    """True for a row read before the MD5 and SHA1 of the file inside were kept."""
    got = hashes(row)
    return "sha256" in got and not ("md5" in got and "sha1" in got)


def with_hashes(info: str, again: str | None) -> str | None:
    """``info`` with the MD5 and SHA1 of ``again``, both ``inside_info`` texts, or None
    when they are not of one inner file by its SHA-256. The rest stays as it was: the list
    read again can be another one that holds the same file."""
    old, new = (_info({"inside_info": x}) for x in (info, again))
    if not old.get("sha256") or old["sha256"] != new.get("sha256"):
        return None
    return json.dumps({**old, "md5": new["md5"], "sha1": new["sha1"]})


# which of the two files a known-hash hit is of. A hit's ``of`` is INSIDE or absent.
INSIDE = "inside"
FILE_INSIDE = "the file inside the property list"
LIST_ITSELF = "the property list itself"


def hit_is_of(row, hit) -> str:
    """Which file a known-hash hit (an entry of ``files.hashset_sources``, or
    ``files.hashset_vic``) is of. Empty for a file that is not such a list, where a hit
    can only be of the file. A perceptual hash is always of the picture inside."""
    if hit.get("of") == INSIDE:
        return FILE_INSIDE
    if not _info(row):
        return ""
    return FILE_INSIDE if str(hit.get("via") or "").startswith("phash") else LIST_ITSELF


def headline_is_of(row, sources: list[dict]) -> str:
    """The same for the set named in ``files.hashset_hit``, which may have hit both."""
    name = row["hashset_hit"] if "hashset_hit" in row.keys() else None
    if not name:
        return ""
    got = [hit_is_of(row, s) for s in sources if s.get("name") == name] or [hit_is_of(row, {})]
    return " and ".join(x for x in dict.fromkeys(got) if x)


def describe(row) -> str:
    """``inside_info`` as a line a person reads, the same in the details pane, the
    reports and the exports. Empty for any other file."""
    i = _info(row)
    if not i:
        return ""
    what = {"video": "a video", "image": "a picture", "sound": "a sound track"}.get(
        i.get("kind"), "a piece of a video")
    size, stated = int(i.get("size") or 0), i.get("stated_length")
    text = f"This file is a property list with {what} inside it. "
    if i.get("kind") != "piece":
        text += ("Anything shown or played for this entry comes from inside the list, not "
                 "from the file itself. ")
    text += f"Inside: {size:,} bytes, "
    if i.get("md5") and i.get("sha1"):
        text += f"MD5 {i['md5']}, SHA1 {i['sha1']}, "
    text += f"SHA-256 {i.get('sha256')}."
    if stated:
        text += f" The list gives {LENGTH_KEY} as {stated:,}."
    n = i.get("found") or 1
    if n > 1:
        text += (f" It holds {n:,} different pictures, videos or sound tracks; the largest "
                 f"{what[2:]} is the one used."
                 if i.get("kind") != "piece" else f" It holds {n:,} different pieces.")
    if i.get("searched"):
        text += " Only a part of the list was searched, because of the number of values in it."
    return text + (" The size, MD5, SHA1 and SHA256 of this entry are those of the "
                   "property list.")
