"""Shared image-decoding setup and helpers.

Importing this module registers an extra Pillow decoder (HEIF/HEIC via
``heicreader``) and raises the safety limits, so every part of GLEAPP that
opens images gets the same behaviour.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import io
import math
import os
import platform
import re
import struct
import sys
import threading
import zlib
from pathlib import Path

import heicreader
import numpy as np
from PIL import (ExifTags, Image, ImageChops, ImageDraw, ImageFile, ImageOps, JpegImagePlugin,
                 PngImagePlugin)

ImageFile.LOAD_TRUNCATED_IMAGES = True
# Pillow warns above this and refuses a picture above twice as many
Image.MAX_IMAGE_PIXELS = 400_000_000

_read_color_profile = PngImagePlugin.PngStream.chunk_iCCP


def _color_profile(stream, pos: int, length: int) -> bytes:
    """Pillow refuses a whole PNG for a damaged color profile: step over such a one."""
    try:
        return _read_color_profile(stream, pos, length)
    except (SyntaxError, IndexError, ValueError):
        stream.fp.seek(pos)
        return ImageFile._safe_read(stream.fp, length)  # pylint: disable=protected-access


PngImagePlugin.PngStream.chunk_iCCP = _color_profile


# ---- pictures above the limit ------------------------------------------
#
# A JPEG can be decoded at an eighth of its width and height without the whole ever being
# in memory. Measured on a made-up baseline JPEG of 3.2 billion pixels: 0.23 GB in place
# of 12.8 GB. Other formats have no such way and stay refused.
_EIGHTH = 8
REDUCED_NOTE = ("This JPEG is too large to decode whole. The picture, its perceptual hashes and "
                "its faces come from a decode at an eighth of its width and height. The file "
                "itself and its MD5, SHA1 and SHA256 are not affected.")
FULL_SIZE = ("gleapp", "size")     # the key in Image.info that holds a reduced JPEG's own size


def shown_size(width: int | None, height: int | None) -> tuple[int, int] | None:
    """The size a JPEG of ``width`` x ``height`` is shown at, or None when it is decoded whole."""
    if not width or not height or width * height <= 2 * Image.MAX_IMAGE_PIXELS:
        return None
    return -(-width // _EIGHTH), -(-height // _EIGHTH)


def shown_text(shown: tuple[int, int], full: tuple[int, int]) -> str:
    return f"Shown at {shown[0]:,} x {shown[1]:,} of {full[0]:,} x {full[1]:,} pixels"


def open_header(src) -> Image.Image:
    """``Image.open``, and a JPEG above the limit set to be decoded at the reduced size.
    Nothing is decoded yet, except a HEIC."""
    try:
        return Image.open(src)
    except Image.DecompressionBombError:
        if hasattr(src, "seek"):
            src.seek(0)
        with contextlib.suppress(SyntaxError):           # not a JPEG
            im = JpegImagePlugin.JpegImageFile(src)      # the limit is Image.open's
            im.info[FULL_SIZE] = im.size
            # rounded down: a side rounded up makes Pillow choose a quarter
            im.draft(None, (im.width // _EIGHTH, im.height // _EIGHTH))
            return im
        raise


def open_image(src) -> Image.Image:
    """``open_header``, and ``TooMuchMemory`` for a picture that needs too much to decode."""
    im = open_header(src)
    if im.format != HeicImageFile.format:                # which was asked before its decode
        try:
            _refuse_above_limit(memory_needed(im), im.info.get(FULL_SIZE, im.size))
        except TooMuchMemory:
            im.close()
            raise
    return im


# ---- pictures that need much memory -------------------------------------
#
# What a decode needs follows from the header, so it is known before anything is decoded.
# A small damaged file can claim a very large picture.

# Bytes for each pixel to process a picture: decode, turn, hash, thumbnail and screening.
# From the peak footprint of the process on made-up pictures, macOS arm64, Pillow 13; for
# HEIF with the helper that decodes it. With screening on, estimate and measured peak:
# JPEG, PNG and TIFF of 400 million pixels 3.20 and 3.26 GB, a progressive 4:4:4 JPEG of the
# same size 4.00 and 4.06 GB, JPEG 2000 of 100 million pixels 1.90 and 1.99 GB.
_BYTES_PER_PIXEL = {"JPEG2000": 19, "HEIF": 17, "WEBP": 16, "AVIF": 11, "GIF": 6}
_BYTES_PER_PIXEL_ELSE = 8          # JPEG, PNG, TIFF
_BYTES_PER_PIXEL_CGBI = 18         # a PNG made for the iPhone
# above either, pictures are decoded one at a time
_ALONE_PIXELS = 250_000_000
_ALONE_BYTES = 2_000_000_000
# the part of the computer's memory that one picture may need
_MOST = 0.75
_alone = threading.RLock()

NOT_SHOWN = "Not shown: needs about "
MEMORY_NOTE = ("GLEAPP decodes a picture only when that needs at most three quarters of the "
               "memory of the computer. The need is estimated from the picture's header. The "
               "file's hashes and metadata are in the case. On a computer with more memory, "
               "Retry failed files fills in the picture.")


class TooMuchMemory(OSError):
    """A picture that was not decoded for the memory that would need. ``size`` is its own."""

    def __init__(self, need: float, size: tuple[int, int]):
        super().__init__(f"{NOT_SHOWN}{math.ceil(need / 1e9):,} GB of memory.")
        self.size = size


class _MemoryStatus(ctypes.Structure):
    """MEMORYSTATUSEX of Windows."""
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in (
            "total", "free", "page_total", "page_free", "virtual_total", "virtual_free",
            "extended_free")]


@functools.lru_cache(maxsize=1)
def computer_memory() -> int:
    """The bytes of memory this computer has, or 0 when it does not say."""
    if sys.platform == "win32":
        status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.total if ok else 0
    try:
        return max(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"), 0)
    except (OSError, ValueError):
        return 0


def _refuse_above_limit(need: float, size: tuple[int, int]) -> None:
    memory = computer_memory()
    if memory and need > memory * _MOST:
        raise TooMuchMemory(need, size)


def _in_scans(fp) -> bool:
    """Whether a JPEG is stored in several scans: progressive, or its colors one by one.
    libjpeg then holds the whole of it in memory, also for a decode at an eighth."""
    back = fp.tell()
    try:
        fp.seek(2)
        colors = 0
        while byte := fp.read(1):
            if byte != b"\xff":
                continue
            while (marker := fp.read(1)) == b"\xff":
                pass
            code = marker[0] if marker else 0xD9
            if code == 0xD9:                                    # the end
                break
            if code in (0x00, 0x01) or 0xD0 <= code <= 0xD8:    # these have no length
                continue
            length = int.from_bytes(fp.read(2), "big")
            if code == 0xDA:                                    # the first scan
                return fp.read(1)[:1] < bytes([colors])
            start = fp.tell()
            if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
                if code in (0xC2, 0xC6, 0xCA, 0xCE):
                    return True
                colors = (fp.read(6) or b"\0")[-1]
            fp.seek(start + max(length - 2, 0))
        return False
    finally:
        fp.seek(back)


def memory_needed(im: Image.Image) -> float:
    """About how many bytes decoding and processing an opened picture takes."""
    need = im.width * im.height * _BYTES_PER_PIXEL.get(im.format, _BYTES_PER_PIXEL_ELSE)
    layers = getattr(im, "layer", None)                         # of a JPEG
    if layers and _in_scans(im.fp):
        width, height = im.info.get(FULL_SIZE, im.size)
        most = max(la[1] for la in layers) * max(la[2] for la in layers)
        # two bytes for each sample of each color beside the picture itself, let go before
        # it is turned and hashed
        samples = width * height * sum(la[1] * la[2] for la in layers) / max(most, 1)
        need = max(need, 2 * samples + 4 * im.width * im.height)
    return need


def _cost(src: str | Path) -> tuple[int, float, tuple[int, int]]:
    """The pixels of a picture, what it takes to decode it, and its size."""
    if is_heic(src):
        with open(src, "rb") as fh:
            size = heic_size(fh.read()) or (0, 0)
        return size[0] * size[1], size[0] * size[1] * _BYTES_PER_PIXEL["HEIF"], size
    with open_header(src) as im:
        size = im.info.get(FULL_SIZE, im.size)
        return size[0] * size[1], memory_needed(im), size


def refusal(src: str | Path) -> str:
    """Why a picture is not decoded here for the memory it needs, or ""."""
    try:
        _refuse_above_limit(*_cost(src)[1:])
    except TooMuchMemory as exc:
        return str(exc)
    # pylint: disable-next=broad-exception-caught
    except Exception:  # noqa: BLE001 - not a picture, so not for its memory
        pass
    return ""


@contextlib.contextmanager
def turn(src: str | Path):
    """Around the decode and the use of a picture: a very large one waits for the one
    before it, so that several workers do not hold one each."""
    try:
        pixels, need, _size = _cost(src)
    # pylint: disable-next=broad-exception-caught
    except Exception:  # noqa: BLE001 - the decode finds out what is wrong
        pixels = need = 0
    with _alone if pixels > _ALONE_PIXELS or need > _ALONE_BYTES else contextlib.nullcontext():
        yield


# ---- HEIC / HEIF -------------------------------------------------------
#
# heicreader asks the computer to decode: ImageIO on macOS, the Windows Imaging
# Component on Windows, libheif on Linux. A computer without an HEVC decoder leaves
# the photo undecoded, which says nothing about the photo.

# The error column of such a file. A later run looks for files without a thumbnail,
# so once there is a decoder it fills these in.
NOT_DECODED = "Not decoded: the computer that processed it had no HEVC decoder."
# How the error of a photo that was only partly read starts. It has a thumbnail.
PARTLY_READ = "Damaged photo: "
# The same for a JPEG or PNG
DAMAGED_PICTURE = "Damaged picture: "
CUT_NOTE = ("gleapp", "cut")       # the key in Image.info; the texts of a PNG have a str
NOT_CHECKED = "Not checked whether the whole picture is there: "
NO_END_MARK = ("This JPEG has no end mark. No missing part was found, but a small part or fine "
               "detail may be missing.")
# The same for a video that is cut short. It can have pictures, and none when a text follows.
DAMAGED_VIDEO = "Damaged video: "
# Key frames the decoder refused. It does not say whether they are damaged or not supported.
NOT_DRAWN = "Key frames not drawn: "
STRIPED = "The missing parts are striped."
# A picture that was decoded and whose Exif was not. It has a thumbnail.
DAMAGED_EXIF = "Damaged Exif: not read, so the picture may not be upright."
EXIF_NOTE = "gleapp exif"          # the key in Image.info that carries it
HEIC_EXTS = (".heic", ".heif", ".hif")

_HEVC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs"}
_AVIF_BRANDS = {b"avif", b"avis"}


class HeicError(OSError):
    """A HEIC photo that could not be decoded. An OSError, as Pillow's own are."""


class NoHevcDecoder(HeicError):
    """This computer cannot decode HEVC, so the file is not the reason."""


def _is_heic_head(head: bytes) -> bool:
    """Whether a file that starts with ``head`` is HEIC/HEIF. The general brands mif1 and
    msf1 are also used by AVIF, which Pillow reads, so there the other brands decide."""
    if head[4:8] != b"ftyp":
        return False
    if head[8:12] in _HEVC_BRANDS:
        return True
    if head[8:12] not in (b"mif1", b"msf1"):
        return False
    end = min(int.from_bytes(head[:4], "big"), len(head))
    others = {head[i:i + 4] for i in range(16, end - 3, 4)}
    return bool(others & _HEVC_BRANDS) or not others & _AVIF_BRANDS


def is_heic(path: str | Path) -> bool:
    """Whether a file is HEIC/HEIF by its bytes, whatever its name."""
    try:
        with open(path, "rb") as fh:
            return _is_heic_head(fh.read(256))
    except OSError:
        return False


def _boxes(data: bytes, start: int, end: int):
    """The boxes between two places of an ISO file: the kind, and where its content is."""
    while start + 8 <= end:
        size, head = int.from_bytes(data[start:start + 4], "big"), 8
        if size == 1:
            size, head = int.from_bytes(data[start + 8:start + 16], "big"), 16
        stop = end if size == 0 else start + size
        if size and size < head or stop > end:
            return
        yield data[start + 4:start + 8], start + head, stop
        start = stop


def _heic_primary(data: bytes) -> list[tuple[bytes, bytes]]:
    """The properties of the picture a HEIC shows: their kind and content. A file can hold
    other pictures, each with its own (ISO/IEC 14496-12: ``pitm`` names the item shown,
    ``ipma`` says which of the properties in ``ipco`` are whose)."""
    boxes = {}
    for kind, at, stop in _boxes(data, 0, len(data)):
        if kind == b"meta":
            boxes.update((k, data[i:j]) for k, i, j in _boxes(data, at + 4, stop))
    inside = boxes.get(b"iprp", b"")
    lists = {k: inside[i:j] for k, i, j in _boxes(inside, 0, len(inside))}
    held = lists.get(b"ipco", b"")
    properties = [(k, held[i:j]) for k, i, j in _boxes(held, 0, len(held))]
    first = boxes.get(b"pitm", b"")
    shown = int.from_bytes(first[4:8 if first[:1] != b"\0" else 6], "big")

    whose = io.BytesIO(lists.get(b"ipma", b""))

    def number(size: int) -> int:
        got = whose.read(size)
        if len(got) < size:
            raise EOFError
        return int.from_bytes(got, "big")
    with contextlib.suppress(EOFError):
        version, flags = number(1), number(3)
        for _ in range(number(4)):
            item = number(4 if version else 2)
            # the top bit of each says whether a reader has to know the property
            its = [number(2) & 0x7FFF if flags & 1 else number(1) & 0x7F
                   for _ in range(number(1))]
            if item == shown:
                return [properties[n - 1] for n in its if 0 < n <= len(properties)]
    return []


def heic_size(data: bytes) -> tuple[int, int] | None:
    """The width and height a HEIC states, as it is shown, without a decode."""
    size, quarter = None, False
    for kind, body in _heic_primary(data):
        if kind == b"ispe" and len(body) >= 12:
            size = int.from_bytes(body[4:8], "big"), int.from_bytes(body[8:12], "big")
        elif kind == b"irot" and body:
            quarter = bool(body[0] & 1)
    if not size or not size[0] * size[1]:
        return None
    return size[::-1] if quarter else size


def _striped(im: Image.Image) -> Image.Image:
    """Gray stripes where a partly read photo has nothing, so that a missing part cannot
    be taken for a plain area of the photo. The same as the LEAPPs show."""
    w, h = im.size
    size = max(w, h)
    under = Image.new("RGBA", im.size, (236, 236, 236, 255))
    draw = ImageDraw.Draw(under)
    for x in range(-h, w, max(size // 24, 4)):
        draw.line((x, h, x + h, 0), fill=(150, 150, 150, 255), width=max(size // 160, 1))
    under.alpha_composite(im.convert("RGBA"))
    return under.convert("RGB")


def _decode_heic(data: bytes) -> tuple[Image.Image, str]:
    """The photo and a note, empty when the decoder took the photo as a whole."""
    try:
        return heicreader.to_pil(data), ""
    except heicreader.Unavailable as exc:
        raise NoHevcDecoder(NOT_DECODED) from exc
    except (heicreader.HeicReaderError, ValueError) as exc:
        reason = exc
    try:
        part = heicreader.readable_part(data)
    except heicreader.Unavailable as exc:
        raise NoHevcDecoder(NOT_DECODED) from exc
    except (heicreader.HeicReaderError, ValueError):
        # a file cut short is found without a decoder, so ask whether there is one
        if not heicreader.available():
            raise NoHevcDecoder(NOT_DECODED) from reason
        raise HeicError(f"HEIC photo could not be decoded: {reason}") from reason
    got = part.image
    im = Image.frombytes(got.mode, (got.width, got.height), got.pixels)
    if part.read < part.tiles:
        return _striped(im), (f"{PARTLY_READ}{part.read} of {part.tiles} parts could be read. "
                              f"{STRIPED}")
    return im, (f"{PARTLY_READ}it could not be decoded as a whole, but each of its "
                f"{part.tiles} parts could be read.")


def heic_exif(source: str | Path | bytes) -> Image.Exif | None:
    """The Exif stored in a HEIC, read without decoding the photo, or None."""
    raw = heicreader.raw_exif(source)
    if not raw:
        return None
    exif = Image.Exif()
    exif.load(raw if raw.startswith(b"Exif\0\0") else b"Exif\0\0" + raw)
    return exif


class HeicImageFile(ImageFile.ImageFile):
    """HEIC/HEIF for Pillow. The photo is decoded when it is opened.

    ``info["heic"]`` is the note of ``_decode_heic``, so it is present on every HEIC and
    not empty on one that was only partly read.
    """

    format = "HEIF"
    format_description = "HEIC/HEIF through the decoder of the computer"

    def _open(self):
        data = self.fp.read()
        if not _is_heic_head(data[:256]):
            # Pillow asked with the first 16 bytes only, which leave out the other
            # brands; this is the answer that makes it try its next opener
            raise SyntaxError("not a HEIC, an AVIF under a general brand")
        width, height = heic_size(data) or (0, 0)
        if width * height > 2 * Image.MAX_IMAGE_PIXELS:         # Pillow asks after _open
            raise Image.DecompressionBombError(f"({width * height} pixels)")
        _refuse_above_limit(width * height * _BYTES_PER_PIXEL["HEIF"], (width, height))
        im, note = _decode_heic(data)
        self._mode, self._size = im.mode, im.size
        self.im = im.im
        self.tile = []
        self.info["heic"] = note
        try:
            exif = heic_exif(data)
            if exif is not None:
                exif[0x0112] = 1          # the decoder has already turned the photo
                self.info["exif"] = exif.tobytes()
        # pylint: disable-next=broad-exception-caught
        except Exception:  # noqa: BLE001 - damaged Exif must not cost the photo
            pass

    def load(self):
        pixels = super().load()
        # everything was read in _open; an open file could not be deleted on Windows
        if self.fp is not None and getattr(self, "_exclusive_fp", False):
            self.fp.close()
            self.fp = None
        return pixels


Image.register_open(HeicImageFile.format, HeicImageFile, _is_heic_head)
Image.register_extensions(HeicImageFile.format, list(HEIC_EXTS))
Image.register_mime(HeicImageFile.format, "image/heif")


def heic_help() -> str:
    """What an examiner has to install before HEIC and HEVC can be decoded here, or ""."""
    lines = heicreader.what_to_install()
    if not lines:
        return ""
    return ("HEIC photos and HEVC videos will get no thumbnail, no similar pictures and no "
            "faces. Dates, camera and place are still read. To change that, install what is not there yet:\n" + "\n".join(lines))


def heic_decoder() -> str:
    """The decoder that draws HEIC photos on this computer, for the report."""
    if sys.platform == "darwin":
        return f"ImageIO of macOS {platform.mac_ver()[0]}"
    if sys.platform == "win32":
        return f"Windows Imaging Component of Windows {platform.version()}"
    try:
        name = platform.freedesktop_os_release().get("PRETTY_NAME") or "Linux"
    except OSError:
        name = "Linux"
    return f"libheif of {name}"


# formats a Chromium/WebView2 <img> can display directly
WEB_IMAGE_EXTS = {".jpg", ".jpeg", ".jfif", ".jpe", ".png", ".gif", ".webp",
                  ".bmp", ".ico", ".svg", ".avif"}


# ---- KTX 1 / Apple GPU-texture decoding --------------------------------
#
# iOS ships GPU textures in two containers: a normal KTX 1 file (some are
# LZFSE-compressed and flagged with a ``Compression_APPLE`` key/value pair),
# and Apple's own ``AAPL\r\n\x1a\n`` chunked format used for app-switcher
# snapshots under ``SplashBoard/Snapshots``.  Both usually hold ASTC data
# that must be LZFSE-decompressed before the block decoder runs.
_KTX1_MAGIC = b"\xabKTX 11\xbb\r\n\x1a\n"
_AAPL_MAGIC = b"AAPL\r\n\x1a\n"

# glInternalFormat -> (decoder-name, extra-args)
_KTX_FORMATS = {
    # PVRTC 4bpp / 2bpp (RGB and RGBA share a decoder)
    0x8C00: ("pvrtc", (False,)), 0x8C02: ("pvrtc", (False,)),
    0x8C01: ("pvrtc", (True,)),  0x8C03: ("pvrtc", (True,)),
    0x9274: ("etc2", ()),        0x9275: ("etc2", ()),
    0x9278: ("etc2a8", ()),      0x9279: ("etc2a8", ()),
    0x9270: ("eacr", ()),        0x9272: ("eacrg", ()),
    0x8D64: ("etc1", ()),
    0x83F0: ("bc1", ()),         0x83F1: ("bc1", ()),
    0x83F3: ("bc3", ()),
    0x8E8C: ("bc7", ()),         0x8E8D: ("bc7", ()),
}
# ASTC block footprints, in glInternalFormat order (linear 0x93B0.., sRGB 0x93D0..)
_ASTC_BLOCKS = [(4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8),
                (10, 5), (10, 6), (10, 8), (10, 10), (12, 10), (12, 12)]
for _i, _bs in enumerate(_ASTC_BLOCKS):
    _KTX_FORMATS[0x93B0 + _i] = ("astc", _bs)   # COMPRESSED_RGBA_ASTC_*
    _KTX_FORMATS[0x93D0 + _i] = ("astc", _bs)   # COMPRESSED_SRGB8_ALPHA8_ASTC_*


def _min_compressed_bytes(codec: str, w: int, h: int, extra) -> int:
    """Lower bound on the level-0 payload for a codec, to reject truncated data."""
    def blocks(bw, bh):
        return ((w + bw - 1) // bw) * ((h + bh - 1) // bh)
    if codec == "astc":
        return blocks(*extra) * 16
    if codec == "pvrtc":            # 2bpp or 4bpp, min 2x2 blocks
        return max(32, (w * h) // (4 if extra and extra[0] else 2) // 8 * 8)
    if codec in ("etc1", "etc2", "eacr", "bc1"):
        return blocks(4, 4) * 8
    if codec in ("etc2a8", "eacrg", "bc3", "bc7"):
        return blocks(4, 4) * 16
    return 0


# ---- tiled ASTC 4x4 in AAPL textures --------------------------------------
#
# Ported from iLEAPP's scripts/ktx/ios_ktx2png.py (KTX_reader.untile_astc_4x4),
# where the layout was measured. Snapshots and other AAPL textures seen from iOS
# 16 to 27 hold their ASTC 4x4 blocks either in raster order (exactly one block
# per 4x4 pixels, HEAD word 12 = 0, or a HEAD too short to hold word 12) or in
# tiles of 32x32 blocks, Morton (Z) ordered inside each tile, on a surface
# padded to whole tiles plus one block
# (HEAD word 12 = 1). Every AAPL file measured had one of those two lengths with
# that word 12; the tiled length with no trailing block is accepted with word 12 =
# 1 but was not seen. Any other length, or a length whose word 12 disagrees, is
# refused, because the decoder would turn a cut-short texture into a full-size
# picture. Apple does not document any of it.
#
# Inside a tile, x sits in the even bits and y in the odd bits, except on a 2x
# screen: an @2x file name gets the swapped order. That order was measured on one
# 2x device (iOS 26.2.1); whether the screen scale or the GPU decides it is not
# established, and no field in the file was found to tell them apart.
_ASTC_BLOCK_BYTES = 16
_TILE_BLOCKS = 32


def _spread_bits(value: int) -> int:
    """Interleave a 5-bit value with zeros: abcde -> 0a0b0c0d0e."""
    result = 0
    for bit in range(5):
        result |= ((value >> bit) & 1) << (2 * bit)
    return result


_MORTON_EVEN = tuple(_spread_bits(v) for v in range(_TILE_BLOCKS))
_MORTON_ODD = tuple(_spread_bits(v) << 1 for v in range(_TILE_BLOCKS))
_SCALE_IN_NAME = re.compile(r"@(\d+)x\.ktx$", re.IGNORECASE)


def _image_scale(name: str | None) -> int | None:
    """The screen scale in a snapshot file name (``<id>@2x.ktx``), or None.
    Read from the file name only, never from the folders above it."""
    if not name:
        return None
    match = _SCALE_IN_NAME.search(re.split(r"[\\/]", str(name))[-1])
    return int(match.group(1)) if match else None


def evidence_name(row) -> str | None:
    """The file name a row had in the evidence, for a decoder that reads it.

    A copy out of a zip, tar, image or logical source is named by a digest of its
    member path (``archive._digest_name``), so ``path`` loses the ``@2x`` that picks
    a snapshot's tile order. ``orig_name`` keeps it; a folder row has none and its
    ``path`` is the evidence file itself."""
    keys = row.keys()
    name = row["orig_name"] if "orig_name" in keys else None
    return name or (row["path"] if "path" in keys else None)


def _aapl_astc44_raster(data: bytes, w: int, h: int, word12: int,
                        scale: int | None) -> bytes | None:
    """ASTC 4x4 blocks of an AAPL texture in raster order, or None for a length
    that is neither the linear nor the tiled one."""
    bx, by = -(-w // 4), -(-h // 4)
    exact = bx * by
    tx, ty = -(-bx // _TILE_BLOCKS), -(-by // _TILE_BLOCKS)
    padded = tx * ty * _TILE_BLOCKS * _TILE_BLOCKS
    count, rem = divmod(len(data), _ASTC_BLOCK_BYTES)
    if rem:
        return None
    if count == exact and word12 == 0:
        return data
    if word12 != 1 or count not in (padded, padded + 1):
        return None
    mx, my = (_MORTON_ODD, _MORTON_EVEN) if scale == 2 else (_MORTON_EVEN, _MORTON_ODD)
    src = memoryview(data)
    out = bytearray(exact * _ASTC_BLOCK_BYTES)
    pos = 0
    for y in range(by):
        row = (y // _TILE_BLOCKS) * tx
        ybits = my[y % _TILE_BLOCKS]
        for x in range(bx):
            idx = (row + x // _TILE_BLOCKS) * _TILE_BLOCKS * _TILE_BLOCKS + (mx[x % _TILE_BLOCKS] | ybits)
            start = idx * _ASTC_BLOCK_BYTES
            out[pos:pos + _ASTC_BLOCK_BYTES] = src[start:start + _ASTC_BLOCK_BYTES]
            pos += _ASTC_BLOCK_BYTES
    return bytes(out)


def _lzfse_decompress(buf: bytes) -> bytes:
    """LZFSE-decompress ``buf`` (already stripped to the ``bvx`` stream)."""
    import liblzfse

    return liblzfse.decompress(buf)


def _parse_aapl(b: bytes):
    """Parse Apple's chunked ``AAPL`` texture -> (glinternal, w, h, data, word12) or None.

    Layout: after the 8-byte magic, a run of ``<uint32 size><4-byte id><body>``
    chunks.  ``HEAD`` carries 11 little-endian uint32s (glInternalFormat at
    index 4, width/height at 5/6 within the payload after a 4-byte lead);
    ``LZFS`` is an LZFSE-compressed payload, ``astc``/``ASTC`` a raw one -
    both preceded by a 4-byte lead value.
    """
    pos, n = 8, len(b)
    glinternal = w = h = word12 = 0
    dpos = dsize = 0
    compressed = False
    while pos + 8 <= n:
        item_size = struct.unpack_from("<I", b, pos)[0]
        ident = b[pos + 4:pos + 8]
        body = pos + 8
        if item_size <= 0 or body + item_size > n + 8:
            break
        if ident == b"HEAD" and body + 44 <= n:
            vals = struct.unpack_from("<11I", b, body)
            glinternal, w, h = vals[4], vals[6], vals[7]
            if item_size >= 52 and body + 52 <= n:
                word12 = struct.unpack_from("<I", b, body + 48)[0]
        elif ident == b"LZFS":
            dpos, dsize, compressed = body + 4, item_size - 4, True
        elif ident in (b"astc", b"ASTC"):
            dpos, dsize, compressed = body + 4, item_size - 4, False
        pos = body + item_size
    if not (glinternal and w and h and dsize > 0):
        return None
    raw = bytes(b[dpos:dpos + dsize])
    if compressed:
        try:
            raw = _lzfse_decompress(raw)
        except Exception:  # noqa: BLE001
            return None
    return glinternal, w, h, raw, word12


def _decode_texture(glinternal: int, data: bytes, w: int, h: int):
    """Turn decompressed GPU-texture bytes into a PIL Image, or None."""
    if not w or not h or w * h > 40_000_000:
        return None

    spec = _KTX_FORMATS.get(glinternal)
    if spec:
        name, extra = spec
        # payload must be a plausible size, or the (Rust) decoder can segfault
        need = _min_compressed_bytes(name, w, h, extra)
        if need and len(data) < need:
            return None
        try:
            import texture2ddecoder as t2d
        except Exception:  # noqa: BLE001
            return None
        fn = getattr(t2d, f"decode_{name}", None)
        if fn is None:
            return None
        try:
            rgba = fn(data, w, h, *extra)
        except Exception:  # noqa: BLE001
            return None
        if not rgba or len(rgba) < w * h * 4:
            return None
        return Image.frombytes("RGBA", (w, h), rgba, "raw", "BGRA").convert("RGB")

    # uncompressed / float fallbacks (rare)
    if glinternal in (0x8058, 0x8051, 0x1908, 0x1907):     # RGBA8 / RGB8
        ch = 4 if glinternal in (0x8058, 0x1908) else 3
        if len(data) >= w * h * ch:
            arr = np.frombuffer(data[:w * h * ch], np.uint8).reshape(h, w, ch)
            return Image.fromarray(arr[..., :3].copy())
    if glinternal in (0x822E, 0x8814):                     # R32F / RGBA32F
        arr = np.frombuffer(data, np.float32)
    elif glinternal in (0x822D, 0x881A):                   # R16F / RGBA16F
        arr = np.frombuffer(data, np.float16).astype(np.float32)
    else:
        return None
    ch = 4 if glinternal in (0x8814, 0x881A) else 1
    want = w * h * ch
    if arr.size < want:
        return None
    arr = arr[:want].reshape(h, w, ch) if ch == 4 else arr[:want].reshape(h, w)
    if ch == 4:
        g = (arr[..., :3].clip(0, 1) * 255).astype(np.uint8)
        return Image.fromarray(g)
    lo, hi = float(np.nanmin(arr)), float(np.nanmax(arr))
    if hi <= lo:
        return None
    g = ((arr - lo) / (hi - lo) * 255).clip(0, 255).astype(np.uint8)
    return Image.fromarray(g, "L").convert("RGB")


def _decode_ktx1(path: str | Path, name: str | None = None):
    """Decode a KTX 1 or Apple ``AAPL`` GPU texture -> PIL Image, or None.

    ``name`` is the evidence path when the bytes sit under another name (a cached
    or extracted copy); the @2x scale of a snapshot is read from it."""
    b = Path(path).read_bytes()

    if b[:8] == _AAPL_MAGIC:
        parsed = _parse_aapl(b)
        if parsed is None:
            return None
        glinternal, w, h, data, word12 = parsed
        if glinternal == 0x93B0:
            data = _aapl_astc44_raster(data, w, h, word12, _image_scale(name or str(path)))
            if data is None:
                return None
        return _decode_texture(glinternal, data, w, h)

    if b[:12] != _KTX1_MAGIC:
        return None
    (_endian, _gltype, _gltsz, _glfmt, glinternal, _glbase,
     w, h, _d, _arr, faces, _levels, kvbytes) = struct.unpack_from("<13I", b, 12)
    # faces == 6 is a cubemap; the level-0 size field covers one face, and the
    # slice below lands on the +X face, which is enough for a triage thumbnail.
    if not w or not h or faces > 6:
        return None

    kv_start = 12 + 13 * 4
    kv = b[kv_start:kv_start + kvbytes]
    payload = bytes(b[kv_start + kvbytes:])
    if b"Compression_APPLE" in kv:
        # LZFSE stream starts after a 12-byte lead; verify the 'bvx' magic
        if payload[12:15] == b"bvx":
            try:
                data = _lzfse_decompress(payload[12:])
            except Exception:  # noqa: BLE001
                return None
        else:
            data = payload[4:]
    else:
        # normal KTX 1: <uint32 imageSize> then the level-0 bytes
        size = struct.unpack_from("<I", payload, 0)[0] if len(payload) >= 4 else 0
        data = payload[4:4 + size] if size else payload[4:]

    return _decode_texture(glinternal, data, w, h)


# magic bytes -> human label for formats we still can't turn into an image
_MAGIC = [
    (b"AAPL", "Apple GPU-texture snapshot - unsupported pixel codec"),
    (b"\xabKTX 20", "KTX2 GPU texture - unsupported codec"),
    (b"PVR\x03", "PVR GPU texture container - can't display"),
    (b"DDS ", "DDS GPU texture - can't display"),
]


def _incomplete_image(path: str | Path) -> str | None:
    """Recognise a file that carries a real image header but no usable pixel
    data - e.g. the 80-odd-byte header-only PNG stubs in Snapchat's
    ``SCContent`` cache. Returns a plain-English reason, or None."""
    try:
        p = Path(path)
        sz = p.stat().st_size
        with open(p, "rb") as fh:
            head = fh.read(65536)
            if sz > 65536:
                fh.seek(-4, 2)
                tail = fh.read(4)
            else:
                tail = head[-4:]
    except OSError:
        return None
    if sz == 0:
        return "Empty file (0 bytes) - nothing was recovered"
    for magic, label in _BLOB_MAGICS:
        if head.startswith(magic):
            return f"{label} ({sz:,} bytes)"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        if head[12:16] != b"IHDR":
            return f"PNG signature only - the file is not a valid image ({sz:,} bytes)"
        if b"IDAT" not in head:
            return f"Truncated PNG - file header only, no image data ({sz:,} bytes)"
        if tail != b"\xaeB`\x82":        # CRC of the trailing IEND chunk
            return f"Truncated PNG - image data is cut off ({sz:,} bytes)"
    elif head[:3] == b"\xff\xd8\xff":
        if tail[-2:] != b"\xff\xd9":
            return f"Truncated / corrupt JPEG - no end-of-image marker ({sz:,} bytes)"
    elif head[:6] in (b"GIF87a", b"GIF89a"):
        if tail[-1:] != b"\x3b":
            return f"Truncated GIF ({sz:,} bytes)"
    return None


# Files that carry a media magic but hold no decodable media - e.g. Snapchat's
# encrypted content cache and MPEG audio-frame fragments left by streamed video.
_BLOB_MAGICS = [
    (bytes.fromhex("a8b713e83741c3b6"),
     "Proprietary app-asset container (AR/makeup-filter texture) - not a standard image"),
    (b"\xff\xf3\x84\xc4\x00\x00\x00\x00",
     "Audio-frame fragment - no video/image content"),
    (b"\x1f\x8b\x08",
     "Gzip-compressed data (web cache) - not a decodable image"),
]


# An absolute path as it appears inside an exception message: POSIX, a Windows
# drive, a UNC share, including the doubled backslashes a repr gives them. A quoted
# path may hold whitespace; a bare one is taken to end at the first whitespace.
_PATH_START = r"(?:/|[A-Za-z]:[\\/]|\\\\)"
_QUOTED_PATH = re.compile(r"'" + _PATH_START + r"[^']*'|\"" + _PATH_START + r'[^"]*"')
_BARE_PATH = re.compile(r"(?<![\w./\\-])" + _PATH_START + r"[^\s'\"<>|,;)\]]+")


def scrub_local_paths(text: str, *known: str | Path | None) -> str:
    """``text`` with every absolute path removed.

    Pillow, the OSError family and the media libraries name the file they were
    handed, and that name is a path on the examiner's machine: the case folder for
    a staged or on-demand copy, the evidence mount otherwise. Stored error text
    reaches the reports and the exports, and the row already identifies the file,
    so the path is dropped rather than rewritten.

    Each path in ``known`` is removed in every spelling a message can carry (as
    given, with the other separator, and with a repr's doubled backslashes), which
    is what handles a folder name holding a space. Anything else shaped like an
    absolute path, quoted or bare, is removed by shape; a bare path with a space in
    it is only fully removed when it is passed as ``known``. The brackets a path sat
    in, and the punctuation or space left dangling beside it, go with it.
    """
    out = text
    for k in known:
        if not k:
            continue
        s = os.fspath(k)
        forms = {s, s.replace("\\", "/"), s.replace("/", "\\")}
        forms |= {repr(f)[1:-1] for f in list(forms)}
        for f in sorted(forms, key=len, reverse=True):
            out = re.sub(r"(['\"]?)" + re.escape(f) + r"\1", "", out)
    out = _QUOTED_PATH.sub("", out)
    out = _BARE_PATH.sub("", out)
    # what a removed path leaves behind: a colon or space before a closing bracket,
    # empty brackets, a space before the punctuation that followed it
    out = re.sub(r"[\s:,;]+(?=\))", "", out)
    out = re.sub(r"\(\s*\)", "", out)
    out = re.sub(r"\s+(?=[:,;)])", "", out)
    return re.sub(r"\s+", " ", out).strip(" :,;")


def describe_failure(path: str | Path, exc: Exception) -> str:
    """A useful error string for a file that wouldn't decode. Never carries the
    path: the row names the file, and the path is the examiner's machine."""
    if isinstance(exc, NoHevcDecoder):
        return NOT_DECODED
    es = str(exc)
    if isinstance(exc, Image.DecompressionBombError):
        size = re.search(r"\((\d+) pixels\)", es)
        return "Too large to show" + (f": {int(size[1]):,} pixels." if size else ".")
    if isinstance(exc, TooMuchMemory):
        return es
    if isinstance(exc, HeicError):
        return scrub_local_paths(es, path)[:300]
    if isinstance(exc, OSError) and es.startswith("cannot find loader for this WMF"):
        # Pillow read a valid metafile header and has no renderer for it: it draws
        # metafiles through Windows GDI, which only Windows has. Any other failure
        # (truncated, mislabeled, unreadable) keeps its own diagnostic.
        return "EMF metafile - can only be rendered on Windows"
    reason = _incomplete_image(path)
    if reason:
        return reason
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
        if head[:12] == _KTX1_MAGIC:
            return "KTX texture - unsupported pixel codec"
        for sig, label in _MAGIC:
            if head.startswith(sig):
                return label
    except OSError:
        pass
    text = scrub_local_paths(es, path)
    name = type(exc).__name__
    return (f"{name}: {text}" if text else name)[:300]


# extensions whose decode can hard-crash -> must go through a child process
RISKY_EXTS = {".ktx", ".ktx2", ".dds", ".pvr", ".astc"}

# Bump when a GPU-texture decode changes, so a case keeps no preview the older
# decoder made (2: tiled ASTC 4x4 in AAPL snapshots is untiled; 3: a staged @2x
# snapshot is untiled in its own order, read from the evidence name).
TEXTURE_PREVIEW_VERSION = 3


def preview_cache_name(file_id: int, suffix: str) -> str:
    """The file name of a cached display transcode under ``<case>/views``."""
    if suffix.lower() in RISKY_EXTS:
        return f"{file_id}.tex{TEXTURE_PREVIEW_VERSION}.jpg"
    return f"{file_id}.jpg"


# ---- Apple CgBI ("iPhone-optimised") PNG -----------------------------
#
# Xcode's asset pipeline rewrites PNGs bundled in .app packages into a
# non-standard variant that ordinary decoders (Pillow, Chromium/WebView2)
# render as a black or empty image: a ``CgBI`` chunk is inserted before
# ``IHDR``, the IDAT stream is raw DEFLATE (no zlib header), the colour
# channels are byte-swapped (BGRA) and the alpha is premultiplied. An
# ``iDOT`` chunk may additionally split the IDAT into two zlib streams.
_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def is_cgbi_png(src: str | Path) -> bool:
    """True if ``src`` is an Apple CgBI PNG (needs the fallback decoder)."""
    try:
        with open(src, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return False
    return head[:8] == _PNG_SIG and head[12:16] == b"CgBI"


# Adam7 interlace passes: (x0, y0, x-step, y-step)
_ADAM7 = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
          (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]


def _png_unfilter(buf, start, rows, stride, bpp):
    """Reverse PNG filtering for ``rows`` scanlines starting at ``buf[start]``.

    Returns an (rows, stride) uint8 array. Each scanline is ``1 + stride`` bytes
    (a leading filter-type byte), so the caller advances ``start`` itself.
    ``bpp`` is the byte distance to the pixel to the left.
    """
    off = start
    if off + rows * (stride + 1) > len(buf):
        raise ValueError("PNG pixel data is truncated")
    out = np.zeros((rows, stride), np.uint16)
    prior = np.zeros(stride, np.uint16)
    for y in range(rows):
        ftype = buf[off]
        cur = np.frombuffer(buf, np.uint8, count=stride, offset=off + 1).astype(
            np.uint16)
        off += 1 + stride
        if ftype == 0:
            pass
        elif ftype == 2:                                   # Up
            cur = (cur + prior) & 0xFF
        elif ftype == 1:                                   # Sub
            chan = np.cumsum(cur.reshape((-1, bpp)), axis=0, dtype=np.int64)
            cur = (chan & 0xFF).reshape(-1).astype(np.uint16)
        elif ftype == 3:                                   # Average
            for x in range(stride):
                left = int(cur[x - bpp]) if x >= bpp else 0
                cur[x] = (cur[x] + ((left + int(prior[x])) >> 1)) & 0xFF
        elif ftype == 4:                                   # Paeth
            for x in range(stride):
                left = int(cur[x - bpp]) if x >= bpp else 0
                up = int(prior[x])
                ul = int(prior[x - bpp]) if x >= bpp else 0
                p = left + up - ul
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else ul)
                cur[x] = (cur[x] + pred) & 0xFF
        else:
            raise ValueError(f"unknown PNG filter type {ftype}")
        out[y] = cur
        prior = cur
    return out.astype(np.uint8)


def _decode_cgbi_png(src: str | Path) -> Image.Image:
    """Decode an Apple CgBI PNG into a normal RGB(A) image."""
    data = Path(src).read_bytes()
    if data[:8] != _PNG_SIG:
        raise ValueError("not a PNG")
    pos, width, height, depth, color, interlace = 8, 0, 0, 0, 0, 0
    idat = bytearray()
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length                       # length + type + data + CRC
        if ctype == b"IHDR":
            width, height, depth, color, _c, _f, interlace = struct.unpack(
                ">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            break
    if depth != 8 or color not in (2, 6) or interlace not in (0, 1):
        raise ValueError(
            f"unsupported CgBI PNG (depth={depth}, color={color}, "
            f"interlace={interlace})")
    channels = 4 if color == 6 else 3
    _refuse_above_limit(width * height * _BYTES_PER_PIXEL_CGBI, (width, height))

    stream = bytes(idat)
    rawpix = bytearray()
    while stream:                                # iDOT can split it in two
        dec = zlib.decompressobj(-zlib.MAX_WBITS)
        rawpix += dec.decompress(stream)
        rawpix += dec.flush()
        stream = dec.unused_data
    need, _ = _png_need(struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
    note = ""
    if len(rawpix) < need:                       # what is missing stays empty
        note = _damage_text(_CUT, None if interlace else len(rawpix) / need)
        rawpix += bytes(need - len(rawpix))
    rawpix = bytes(rawpix)

    if interlace == 0:
        flat = _png_unfilter(rawpix, 0, height, width * channels, channels)
        px = flat.reshape((height, width, channels)).copy()
    else:
        px = np.zeros((height, width, channels), np.uint8)
        off = 0
        for x0, y0, dx, dy in _ADAM7:
            pw = (width - x0 + dx - 1) // dx
            ph = (height - y0 + dy - 1) // dy
            if pw <= 0 or ph <= 0:
                continue
            sub = _png_unfilter(rawpix, off, ph, pw * channels, channels)
            off += ph * (pw * channels + 1)
            px[y0:height:dy, x0:width:dx] = sub.reshape((ph, pw, channels))

    px[:, :, [0, 2]] = px[:, :, [2, 0]]         # BGRA -> RGBA
    if channels == 4:
        alpha = px[:, :, 3].astype(np.uint16)
        nz = alpha > 0
        for ch in range(3):
            c = px[:, :, ch].astype(np.uint16)
            c[nz] = np.minimum(255, (c[nz] * 255 + alpha[nz] // 2) // alpha[nz])
            px[:, :, ch] = c.astype(np.uint8)
    im = Image.fromarray(px, "RGBA" if channels == 4 else "RGB")
    if note:
        im.info[CUT_NOTE] = note
    return im


# ---- a JPEG or PNG that is cut short or damaged --------------------------
#
# Pillow draws what is there and says nothing. Its decoder does know whether it finished,
# so only a picture that it did not finish is looked at again, and a JPEG whose file does
# not end in the end mark.

class _Outcome:
    """How the decoder ended: finished, stopped at an error, or neither."""
    finished = failed = False


class _WatchedDecoder:
    """One of Pillow's own decoders, writing to the ``_Outcome`` among its arguments."""

    def __init__(self, name: str, mode: str, *args):
        self._outcome = next(a for a in args if isinstance(a, _Outcome))
        self._decoder = Image._getdecoder(        # pylint: disable=protected-access
            mode, name, tuple(a for a in args if a is not self._outcome))

    def decode(self, data):
        used, code = self._decoder.decode(data)
        if used < 0:
            self._outcome.failed = code < 0
            self._outcome.finished = code >= 0
        return used, code

    def __getattr__(self, name):
        return getattr(self._decoder, name)


for _name in ("jpeg", "zip"):
    Image.register_decoder(f"gleapp {_name}", functools.partial(_WatchedDecoder, _name))


def _watch(im: Image.Image) -> _Outcome | None:
    """Have the decoder of an opened JPEG or PNG say how it ended."""
    if im.format not in ("JPEG", "MPO", "PNG") or len(im.tile) != 1:
        return None
    tile, outcome = im.tile[0], _Outcome()
    if tile[0] not in ("jpeg", "zip"):
        return None
    name = f"gleapp {tile[0]}"
    im.tile = [tile._replace(codec_name=name) if hasattr(tile, "_replace")
               else (name, *tile[1:])]
    im.decoderconfig = (*im.decoderconfig, outcome)
    return outcome


_CUT = "the file is cut short"
_ZEROS = "the end of the file holds only zeros, so part of the picture may be missing"
_NO_DATA = 64                      # so many zeros at the end; fewer can be the picture's own


def _damage_text(why: str, share: float | None = None) -> str:
    """``share`` is the part of the picture that is there, when that is known."""
    if share is None:
        return f"{DAMAGED_PICTURE}{why}."
    much = "less than 1%" if share < 0.01 else f"about {min(int(share * 100), 99)}%"
    return f"{DAMAGED_PICTURE}{why}, {much} of the picture is in it."


# Starts with the byte that makes an FF before it picture data, and holds no FF
_OTHER_DATA = bytes(1) + bytes(i * 73 % 251 for i in range(1, 4096))


def _other_end(data: bytes) -> bytes:
    """An ending that is no picture data of this JPEG. A decoder that waits for a restart
    marker skips everything up to it, so the one that comes next is in it."""
    marks = re.findall(rb"\xff([\xd0-\xd7])", data[data.rfind(b"\xff\xda"):])
    due = 0xD0 + ((marks[-1][0] + 1) % 8 if marks else 0)
    return _OTHER_DATA + bytes((0xFF, due)) + _OTHER_DATA + b"\xff\xd9"


# two decodes of a picture above this are made at an eighth, for the memory they take
_WHOLE_TWICE = 25_000_000


def _two_endings(data: bytes) -> tuple[bool, float]:
    """Whether a JPEG decodes to the same picture whichever of two endings is put behind
    it, and about how much of it is the same. A whole picture is, because its decoder
    never gets to them. So can be one that lacks its last few bytes, or, compared at an
    eighth, one that lacks fine detail."""
    drawn = []
    for end in (b"\xff\xd9", _other_end(data)):
        im = JpegImagePlugin.JpegImageFile(io.BytesIO(data + end))
        line = 8 * max(la[2] for la in im.layer)       # the height of a line of blocks
        if im.width * im.height > _WHOLE_TWICE:
            im.draft(None, (max(im.width // _EIGHTH, 1), max(im.height // _EIGHTH, 1)))
            line //= _EIGHTH
        im.load()
        drawn.append(im)
    differs = ImageChops.difference(drawn[0], drawn[1])
    if not (box := differs.getbbox()):
        return True, 1.0
    width, height = differs.size
    first = differs.crop((0, box[1], width, min(box[1] + line, height))).getbbox()
    return False, (box[1] + min(line, height - box[1]) * first[0] / width) / height


def _scans_and_end(data: bytes) -> tuple[bool, bool]:
    """Whether the scans of a JPEG hold every value of every color to its last bit, and
    whether its end mark follows them. One cut exactly between two scans has nothing else
    to show it, and other data can stand behind the end mark."""
    left: dict[int, dict[int, int]] = {}     # color: value: bits that are still to come
    at, ended, in_steps = 2, False, False
    while found := re.compile(rb"\xff([^\x00\x01\xd0-\xd8\xff])", re.S).search(data, at):
        code, at = found[1][0], found.end()
        if code == 0xD9:
            ended = bool(left)
            break
        length = int.from_bytes(data[at:at + 2], "big")
        body = data[at + 2:at + length]
        if len(body) < length - 2:
            return False, False
        if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
            in_steps = code & 3 == 2         # progressive
            left = {body[6 + 3 * n]: dict.fromkeys(range(64), 99) for n in range(body[5])}
        elif code == 0xDA:
            # the other kinds have it all in one scan; some programs write zeros here then
            first, last, bits = body[-3:] if in_steps else (0, 63, 0)
            for n in range(body[0]):
                left[body[1 + 2 * n]].update(dict.fromkeys(range(first, last + 1), bits & 15))
        at += length
    every = bool(left) and not any(bits for color in left.values() for bits in color.values())
    return every, ended


def _jpeg_cut(src: str | Path, one_scan: bool) -> str:
    """The note of a JPEG without its end mark, or "" when it has one. Where nothing is
    found missing the note says that: a small loss cannot be ruled out."""
    data = Path(src).read_bytes()
    kept = data.rstrip(b"\0")
    zeros = len(data) - len(kept) >= _NO_DATA
    why = _ZEROS if zeros else _CUT          # an even area can be zeros too: no share then
    try:                                     # the file is in memory: errors are the decoder's
        every, ended = _scans_and_end(data)
        if ended:
            return ""
        whole, share = _two_endings(data)
        if whole and zeros:
            # An even area can be stored as zeros. Then all of them are needed; those a
            # file was filled up with are more than that.
            if _two_endings(data[:-_NO_DATA // 2])[0]:
                whole = _two_endings(kept)[0]
        if whole and every:
            return NO_END_MARK
    except (OSError, SyntaxError, ValueError, IndexError, KeyError):
        return _damage_text(why)
    return _damage_text(why, share if one_scan and not whole and not zeros else None)


def _png_need(header: bytes) -> tuple[int, bool]:
    """How many bytes the lines of a PNG take unpacked, and whether it is interlaced."""
    width, height, depth, color, _c, _f, interlaced = struct.unpack(">IIBBBBB", header)
    bits = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color] * depth
    need = 0
    for x0, y0, dx, dy in _ADAM7 if interlaced else [(0, 0, 1, 1)]:
        across, down = -((x0 - width) // dx), -((y0 - height) // dy)
        if across > 0 and down > 0:
            need += down * (1 + (across * bits + 7) // 8)
    return need, bool(interlaced)


def _png_cut(src: str | Path) -> str:
    """The note of a PNG its decoder did not finish, or "" when every line is there."""
    got = 0
    inflate = zlib.decompressobj()

    def unpack(piece: bytes) -> None:
        nonlocal got
        while piece:
            got += len(inflate.decompress(piece, 1 << 20))
            piece = inflate.unconsumed_tail

    with open(src, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        fh.seek(len(_PNG_SIG) + 8)
        need, interlaced = _png_need(fh.read(13))
        fh.seek(4, 1)
        started = False
        why = "part of its data is missing"
        while head := fh.read(8):
            length, kind = int.from_bytes(head[:4], "big"), head[4:]
            started = started or kind == b"IDAT"
            if len(head) < 8 or fh.tell() + length > size:
                why = _CUT
            if kind != b"IDAT":
                if started:                      # the picture data is over
                    if got < need and kind == bytes(4):
                        return _damage_text(_ZEROS)
                    break
                fh.seek(length + 4, 1)
                continue
            while length > 0 and (piece := fh.read(min(length, 4096))):
                length -= len(piece)
                try:
                    unpack(piece)
                except zlib.error:
                    return _damage_text("its data has an error, so part of it can be wrong")
            fh.seek(4, 1)
        else:
            why = _CUT
    return "" if got >= need else _damage_text(why, None if interlaced else got / need)


def _ends_in_its_mark(src: str | Path) -> bool:
    with open(src, "rb") as fh:
        fh.seek(-2, 2)
        return fh.read() == b"\xff\xd9"


def _cut_note(src: str | Path, im: Image.Image, outcome: _Outcome | None) -> str:
    """What is missing from a decoded JPEG or PNG, for the error column, or ""."""
    if outcome is None:
        return ""
    try:
        # Pillow sets _ended when it had to add the end mark. A decoder can also draw the
        # rest of a JPEG out of what stands behind it, zeros say, and finish.
        if outcome.finished and not hasattr(im, "_ended") and (
                im.format == "PNG" or _ends_in_its_mark(src)):
            return ""
        note = ""
        if im.format == "PNG":
            note = _png_cut(src)
        elif not outcome.failed:
            with open(src, "rb") as fh:
                one_scan = not _in_scans(fh)
            note = _jpeg_cut(src, one_scan)
    # pylint: disable-next=broad-exception-caught
    except Exception as exc:  # noqa: BLE001 - the picture is drawn; this only describes it
        # a drive that stopped answering, say, which is no damage of the picture
        if not outcome.failed:
            return f"{NOT_CHECKED}{type(exc).__name__}."
        note = ""
    return note or (_damage_text("only part of it could be read") if outcome.failed else "")


_TURNS = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
          4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
          6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
          8: Image.Transpose.ROTATE_90}


def upright(im: Image.Image) -> Image.Image:
    """A decoded picture turned as its Exif says. Damaged Exif must not cost the
    picture: it is taken off, and ``info[EXIF_NOTE]`` says so."""
    # asked on a picture without pixels: a JPEG has already tried its Exif while it was
    # opened, and answers a second question with an empty one
    probe = Image.new("1", (1, 1))
    probe.info = im.info
    way = None
    try:
        way = probe.getexif().get(ExifTags.Base.Orientation)
    # pylint: disable-next=broad-exception-caught
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for damaged Exif
        for key in ("exif", "Raw profile type exif"):
            im.info.pop(key, None)
        im.info[EXIF_NOTE] = DAMAGED_EXIF
    if way in (5, 6, 7, 8) and FULL_SIZE in im.info:
        im.info[FULL_SIZE] = im.info[FULL_SIZE][::-1]
    try:
        return ImageOps.exif_transpose(im)
    # pylint: disable-next=broad-exception-caught
    except Exception:  # noqa: BLE001
        # Pillow also writes the Exif back without its orientation, and some that can be
        # read cannot be written
        if way not in _TURNS:
            raise
        return im.transpose(_TURNS[way])


def load_any(src: str | Path, name: str | None = None) -> Image.Image:
    """Open an image with Pillow; fall back to the KTX GPU-texture decoder.

    Only safe for non-risky formats (jpg/png/heic/tiff/...).  For KTX-family
    files call ``transcode_isolated`` instead - their decoder can segfault.
    """
    if is_cgbi_png(src):
        try:
            return _decode_cgbi_png(src)
        except TooMuchMemory:
            raise
        except (ValueError, struct.error, zlib.error, OSError):
            pass                                # fall through to the normal path
    try:
        im = open_image(src)
        outcome = None if is_cgbi_png(src) else _watch(im)
        im.load()
        if note := _cut_note(src, im, outcome):
            im.info[CUT_NOTE] = note
        return upright(im)
    except Exception:
        ktx = _decode_ktx1(src, name)
        if ktx is not None:
            return ktx
        raise


def load_for_processing(src: str | Path, name: str | None = None) -> Image.Image:
    """Return a fully-loaded RGB image for hashing/thumbnailing.

    Safe formats are opened in-process; risky GPU-texture formats are decoded in
    a child process first.  Raises if nothing can decode it.
    """
    if Path(src).suffix.lower() not in RISKY_EXTS:
        return load_any(src, name)
    import tempfile

    tmp = Path(tempfile.mkdtemp()) / "tex.jpg"
    try:
        if not transcode_isolated(src, tmp, name=name):
            raise ValueError("GPU-texture codec could not be decoded")
        im = Image.open(tmp)
        im.load()
        return im.copy()          # detach from the temp file
    finally:
        try:
            tmp.unlink()
            tmp.parent.rmdir()
        except OSError:
            pass


def transcode_isolated(src: str | Path, dest: Path, *, max_side: int = 2200,
                       timeout: int = 40, name: str | None = None) -> bool:
    """Decode ``src`` to a JPEG at ``dest`` in a child process (crash-safe)."""
    import subprocess

    from .workers import worker_command

    src, dest = str(src), Path(dest)
    if dest.exists():
        return True
    if Path(src).suffix.lower() not in RISKY_EXTS:
        return to_web_jpeg(src, dest, max_side=max_side, name=name)   # safe in-process
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = worker_command("texworker") + [src, str(dest), str(max_side)]
    if name:
        cmd.append(str(name))
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0 and dest.exists()


def _write_web_image(src: str | Path, dest: Path, max_side: int, fmt: str,
                     keep: tuple[str, ...], fallback: str, name: str | None = None,
                     **save_kw) -> bool:
    """``load_any`` + downscale + save as ``fmt``; False on any decode failure."""
    try:
        with turn(src):
            im = load_any(src, name)
            if im.mode not in keep:
                im = im.convert(fallback)
            if max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.LANCZOS)
            dest.parent.mkdir(parents=True, exist_ok=True)
            im.save(dest, fmt, **save_kw)
            del im
        return True
    except Exception:  # noqa: BLE001
        return False


def to_web_jpeg(src: str | Path, dest: Path, *, max_side: int = 2200,
                name: str | None = None) -> bool:
    """Decode ``src`` (Pillow or KTX) and write a display JPEG to ``dest``.

    Returns False when nothing can turn it into an image (Apple AAPL assets,
    unknown codecs, truly corrupt data).
    """
    return _write_web_image(src, dest, max_side, "JPEG", ("RGB", "L"), "RGB",
                            name=name, quality=88)


def to_web_png(src: str | Path, dest: Path, *, max_side: int = 2200) -> bool:
    """Decode ``src`` and write a display PNG to ``dest``, keeping any alpha.

    Used for formats a browser can't render but that carry transparency worth
    preserving (Apple CgBI PNGs). Returns False when nothing can decode it.
    """
    return _write_web_image(src, dest, max_side, "PNG",
                            ("RGB", "RGBA", "L", "LA"), "RGBA")
