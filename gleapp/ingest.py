"""File discovery / ingestion."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from .vendor import exoprobe

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".jpe", ".png", ".gif", ".bmp", ".tif", ".tiff",
    ".webp", ".heic", ".heif", ".jfif", ".dng", ".cr2", ".nef", ".arw",
    ".ktx", ".ktx2", ".avif",
    ".jp2", ".j2k", ".j2c", ".jpf", ".jpx",     # JPEG 2000 (file format and bare codestream)
    ".emf",                                     # Windows Enhanced Metafile (rendered on Windows)
}
VIDEO_EXTS = {
    ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".wmv", ".flv", ".webm",
    ".mpg", ".mpeg", ".3gp", ".ts", ".m2ts", ".mts",
}
# Compressed / archive containers GLEAPP opens and expands (see gleapp/nested.py).
# A .tar carries no leading magic, so it is recognised by extension only.
ARCHIVE_EXTS = {
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".7z", ".rar",
}
# Major brands the MP4 Registration Authority (mp4ra.org, data/brands.csv, read
# 2026-09-03) registers for audio: the iTunes audio family and the CMAF, OMAF,
# IFE and IAMF audio media profiles. GLEAPP has no audio kind, so a file whose
# major brand is one of these is "other", not a video that then fails to decode.
# The registry notes M4A and M4B may also carry a video track; the brand is
# still read as declaring an audio file.
ISOBMFF_AUDIO_BRANDS = frozenset({
    b"M4A ", b"M4B ", b"M4P ",                       # iTunes audio, audiobook, protected audio
    b"caaa", b"caac", b"cama", b"camc", b"casu",     # CMAF AAC / USAC
    b"ca4m", b"ca4s", b"ca4e", b"ceac",              # CMAF AC-4 / E-AC-3
    b"cmh1", b"cmh2", b"cmhm", b"cmhs", b"cabl",     # CMAF MPEG-H / OMAF 3D audio
    b"dts1", b"dts2", b"dts3",                       # CMAF DTS
    b"oa2d", b"oabl", b"ifaa", b"iamf",              # OMAF audio, IFE-AAC, IAMF
})


# macOS writes a sidecar named ``._<name>`` beside every file it copies onto a
# volume that cannot hold the file's extended attributes: FAT, exFAT, and most
# network shares. The sidecar carries the resource fork and Finder info in
# AppleDouble form, and it takes the *whole* name of the file it belongs to, so
# ``._holiday.jpg`` ends in an image extension and holds no image. Classifying
# one by its extension makes it an image that then fails to decode, which reads
# as evidence corruption: a card that has been in a Mac carries one per file.
#
# Magic and version were read from a sidecar macOS wrote onto a FAT32 volume on
# 2026-09-10 (``00 05 16 07 00 02 00 00``) and match Apple's AppleSingle/
# AppleDouble specification. AppleSingle's 0x00051600 is a different format and
# is deliberately not matched, because macOS does not write one in this place.
APPLEDOUBLE_MAGIC = b"\x00\x05\x16\x07"
APPLEDOUBLE_PREFIX = "._"


def is_appledouble_name(name: str) -> bool:
    """True when ``name``'s last path component looks like a macOS sidecar.

    The name alone does not classify one, since a real file can be called
    ``._x.jpg``; it only says the bytes are worth reading.
    """
    return name.replace("\\", "/").rsplit("/", 1)[-1].startswith(APPLEDOUBLE_PREFIX)


# The Windows Search index: the one place a thumbcache entry's id can become a
# real name and path (see gleapp/winsearch.py). Kept regardless of
# ``include_other`` - unlike an arbitrary "other" file, these two fixed,
# well-known names are always worth having in the case when they exist. Name
# matching only, on purpose: unlike a container's magic bytes, an ESE or SQLite
# signature is too generic (shared with every other .edb/.db on the system) to
# select on safely, where a specific, fixed filename is not.
_SEARCH_INDEX_NAMES = {"windows.edb", "windows.db"}


def is_search_index_name(name: str) -> bool:
    return name.replace("\\", "/").rsplit("/", 1)[-1].lower() in _SEARCH_INDEX_NAMES


# Documents that can hold media (gleapp/docmedia.py). Kept as containers only when a
# source asks for it (``Source.documents``): a phone holds thousands of cached pages.
DOCUMENT_EXTS = {".pdf", ".html", ".htm", ".xhtml", ".mht", ".mhtml", ".webarchive"}


def is_document(name: str, head: bytes) -> bool:
    """A document gleapp/docmedia.py can open: by extension, or a PDF by its magic
    (a PDF an app saved often has no extension)."""
    ext = os.path.splitext(name.replace("\\", "/").rsplit("/", 1)[-1])[1].lower()
    return ext in DOCUMENT_EXTS or head[:5] == b"%PDF-"


# ExoPlayer's media cache (see gleapp/exocache.py, and the vendored exoprobe for the
# layout and its source). A piece holds the middle of a video, so its bytes cannot say
# what it is, and the first piece of an MP4 opens with a video header: these are
# decided by name and kept as containers, whatever their content or extension would say.
is_exoplayer_piece_name = exoprobe.is_piece_name
is_exoplayer_cache_name = exoprobe.is_cache_name


def is_appledouble(name: str, head: bytes) -> bool:
    """True for a macOS AppleDouble sidecar: the ``._`` name *and* the magic.

    Both halves are required. The name alone would reclassify a real image
    somebody happened to name ``._x.jpg``; the magic alone is four bytes some
    other format could open with.
    """
    return is_appledouble_name(name) and head[:4] == APPLEDOUBLE_MAGIC


def classify(ext: str) -> str:
    ext = ext.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in ARCHIVE_EXTS:
        return "archive"
    return "other"


def _kind_from_magic(h: bytes) -> str:
    """image / video / archive / other from a file's leading bytes."""
    if h[:4] == b"LZC\x00":                                  # Snapchat bundle
        return "archive"
    if h[:4] == b"CMMM":                                     # Windows thumbnail cache
        return "archive"
    if (h[:4] == b"PK\x03\x04" or h[:4] == b"PK\x05\x06"     # zip (incl. empty)
            or h[:2] == b"\x1f\x8b"                          # gzip
            or h[:3] == b"BZh"                               # bzip2
            or h[:6] == b"\xfd7zXZ\x00"                      # xz
            or h[:6] == b"7z\xbc\xaf\x27\x1c"                # 7-Zip
            or h[:4] == b"Rar!"):                            # RAR
        return "archive"
    if h[:3] == b"\xff\xd8\xff":
        return "image"
    if h[:8] == b"\x89PNG\r\n\x1a\n":
        return "image"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "image"
    if h[:2] == b"BM":
        return "image"
    if h[:4] in (b"II*\x00", b"MM\x00*"):                    # TIFF (and many RAWs)
        return "image"
    if h[:12] == b"\x00\x00\x00\x0cjP  \r\n\x87\n":            # JPEG 2000 file (JP2/JPX)
        return "image"
    if h[:4] == b"\xff\x4f\xff\x51":                          # JPEG 2000 codestream
        return "image"
    if h[:4] == b"RIFF":
        if h[8:12] == b"WEBP":
            return "image"
        if h[8:12] in (b"AVI ", b"AVI\x00"):
            return "video"
        return "other"
    if h[4:8] == b"ftyp":                                    # ISO-BMFF
        brand = h[8:12]
        if brand[:2] in (b"he", b"mi", b"ms") or brand in (b"avif", b"avis"):
            return "image"                                   # HEIC / AVIF
        if brand in ISOBMFF_AUDIO_BRANDS:
            return "other"                                   # m4a / m4b / m4p: audio, no video
        return "video"                                       # mp4 / mov / m4v
    if h[:4] == b"\x1aE\xdf\xa3":                            # Matroska / WebM
        return "video"
    if h[:3] == b"FLV":
        return "video"
    return "other"


def kind_in_list(ext: str, head: bytes, size: int, read: Callable[[], bytes],
                 unread: list | None = None) -> str:
    """``image`` or ``video`` for a file without an extension that is a binary property
    list with one inside it, as apps keep cached pictures and videos (gleapp/plistmedia.py),
    else ``other``. ``read`` gives the whole file and is called only for such a list.

    Never raises, so one list cannot stop an ingest. A list that is damaged or larger
    than plistmedia opens is ``other``, and so is one that could not be read, or not to
    its end, whose error goes into ``unread`` for the caller to record. So is one with
    sound only or a piece of a video, since nothing can be drawn from it.
    """
    if head[:8] != b"bplist00" or ext not in ("", "."):
        return "other"
    from . import plistmedia  # it imports this module
    if size > plistmedia.MAX_LIST_BYTES:
        return "other"
    try:
        data = read()
        if len(data) < size:
            short = OSError(f"read {len(data)} of {size} bytes of a property list")
            short.reason = "short read"
            raise short
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        if unread is not None:
            unread.append(exc)
        return "other"
    try:
        found = plistmedia.look_in(data)
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        return "other"
    return found.kind if found.kind in ("image", "video") and not found.error else "other"


def _head(path: str | Path, n: int = 16) -> bytes:
    """The first ``n`` bytes of ``path``, or empty when it cannot be read."""
    try:
        with open(path, "rb") as fh:
            return fh.read(n)
    except OSError:
        return b""


def sniff_kind(path: str | Path) -> str:
    """Classify a file by content when its name gives nothing away.

    Covers extension-less exports (Snapchat's ``SCContent`` cache names files
    by hash) and files with a wrong/missing extension.
    """
    return _kind_from_magic(_head(path))


def _file_in_list(path: Path, ext: str, head: bytes, unread: list | None = None) -> str:
    """``kind_in_list`` for a file on disk."""
    try:
        return kind_in_list(ext, head, path.stat().st_size, path.read_bytes, unread)
    except OSError:
        return "other"


@dataclass
class Discovered:
    path: str
    rel_path: str
    ext: str
    kind: str
    size: int
    mtime: float
    ctime: float
    atime: float = 0.0


def scan(
    root: str | Path,
    *,
    include_other: bool = False,
    follow_symlinks: bool = False,
    max_bytes: int | None = None,
    documents: bool = False,
) -> Iterator[Discovered]:
    """Walk ``root`` yielding image/video files (and 'other' if requested).

    ``documents`` keeps a PDF, HTML, MHTML or web archive as a container
    (``archive``) so ``gleapp/nested.py`` extracts the media inside it.
    """
    root = Path(root).resolve()
    if root.is_file():
        yield from _one(root, root.parent, documents=documents)
        return
    for dirpath, _dirs, filenames in os.walk(root, followlinks=follow_symlinks):
        for name in filenames:
            fp = Path(dirpath) / name
            ext = fp.suffix.lower()
            kind = "archive" if is_exoplayer_cache_name(name) else classify(ext)
            # a sidecar carries its sibling's whole name, extension and all
            if kind != "other" and is_appledouble(name, _head(fp)):
                kind = "other"
            if kind == "other":
                # extension says nothing - look at the bytes (Snapchat's
                # SCContent cache and many app caches drop the extension)
                head = _head(fp)
                unread: list = []
                sniffed = _kind_from_magic(head)
                if sniffed == "other":
                    sniffed = _file_in_list(fp, ext, head, unread)
                if sniffed != "other":
                    kind = sniffed
                elif documents and is_document(name, head):
                    kind = "archive"
                # a list that could not be read is kept, so that processing, which reads
                # it again, records the error with its name
                elif not include_other and not unread and not is_search_index_name(name):
                    continue
            try:
                st = fp.stat()
            except OSError:
                continue
            if max_bytes and st.st_size > max_bytes:
                continue
            yield Discovered(
                path=str(fp),
                rel_path=str(fp.relative_to(root)),
                ext=ext,
                kind=kind,
                size=st.st_size,
                mtime=st.st_mtime,
                ctime=st.st_ctime,
                atime=st.st_atime,
            )


def _one(fp: Path, root: Path, *, documents: bool = False) -> Iterator[Discovered]:
    st = fp.stat()
    kind = "archive" if is_exoplayer_cache_name(fp.name) else classify(fp.suffix)
    if kind != "other" and is_appledouble(fp.name, _head(fp)):
        kind = "other"
    if kind == "other":
        kind = sniff_kind(fp)
    if kind == "other":
        kind = _file_in_list(fp, fp.suffix, _head(fp))
    if kind == "other" and documents and is_document(fp.name, _head(fp)):
        kind = "archive"
    yield Discovered(
        path=str(fp),
        rel_path=fp.name,
        ext=fp.suffix.lower(),
        kind=kind,
        size=st.st_size,
        mtime=st.st_mtime,
        ctime=st.st_ctime,
        atime=st.st_atime,
    )
