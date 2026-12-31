"""The video library inside OpenCV: which decoders it has, and that it has none for HEVC.

    python library.py where                  print the library of the installed OpenCV
    python library.py list FILE              write the names of its decoders and encoders to FILE
    python library.py compare BEFORE AFTER   the two lists differ by HEVC only
    python library.py hevc                   exit 0 when it has no HEVC decoder or encoder but
                                             still gives the packets of an HEVC file
    python library.py hevc FILE              the same of the library FILE, without the packets;
                                             not on Windows

The library is asked, not searched for text. On macOS and Linux it is FFmpeg's libavcodec, which
lists its codecs. On Windows it is one DLL that lets only OpenCV in, so OpenCV is told to open a
video with each name in codec_names.txt; it cannot tell of the encoders. ``list`` on macOS and
Linux makes sure that the file knows every name."""

from __future__ import annotations

import concurrent.futures
import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

# pylint: disable=no-member

HERE = Path(__file__).resolve().parent
NAMES = (HERE / "codec_names.txt").read_text(encoding="utf-8").split()
FIXTURES = HERE.parents[1] / "tests" / "fixtures"


def where() -> Path:
    import cv2
    folder = Path(cv2.__file__).resolve().parent
    if sys.platform == "win32":
        found = list(folder.glob("opencv_videoio_ffmpeg*.dll"))
    elif sys.platform == "darwin":
        found = [Path(sys.prefix, "lib", "libavcodec.63.dylib").resolve()]
    else:
        found = list(folder.parent.glob("opencv_python_headless.libs/libavcodec-*.so*"))
    if len(found) != 1 or not found[0].is_file():
        raise SystemExit(f"expected one video library beside {folder}, found {found}")
    return found[0]


class _Codec(ctypes.Structure):               # the public start of AVCodec, libavcodec/codec.h
    _fields_ = [("name", ctypes.c_char_p), ("long_name", ctypes.c_char_p),
                ("type", ctypes.c_int), ("id", ctypes.c_int)]


def _load(path: Path):
    lib = ctypes.CDLL(str(path))
    for name in ("av_codec_iterate", "avcodec_find_decoder", "avcodec_find_encoder"):
        getattr(lib, name).restype = ctypes.POINTER(_Codec)
    for name in ("av_codec_is_decoder", "av_codec_is_encoder"):
        getattr(lib, name).argtypes = [ctypes.POINTER(_Codec)]
    for name in ("avcodec_descriptor_get_by_name", "av_bsf_get_by_name"):
        getattr(lib, name).restype = ctypes.c_void_p
        getattr(lib, name).argtypes = [ctypes.c_char_p]
    return lib


def _hevc_id(lib) -> int:
    found = lib.avcodec_descriptor_get_by_name(b"hevc")      # AVCodecDescriptor starts with the id
    return ctypes.cast(found, ctypes.POINTER(ctypes.c_int))[0]


def _ask_opencv(name: str) -> bool:
    """Whether OpenCV's DLL finds a decoder of this name."""
    code = ("import cv2, sys; "
            "print(cv2.VideoCapture(sys.argv[1], cv2.CAP_FFMPEG).isOpened())")
    r = subprocess.run([sys.executable, "-c", code, str(FIXTURES / "keys-h264.mp4")],
                       capture_output=True, text=True, errors="replace", timeout=120, check=False,
                       env={**os.environ, "OPENCV_LOG_LEVEL": "ERROR",
                            "OPENCV_FFMPEG_CAPTURE_OPTIONS": f"video_codec;{name}"})
    if "Could not find decoder" in r.stderr:
        return False
    # with some decoders OpenCV crashes after it has said that this one does not open the video
    if r.stdout.strip() in ("True", "False") or "Could not open codec" in r.stderr:
        return True
    raise SystemExit(f"OpenCV gave no answer about {name}: {r.returncode} {r.stderr[-300:]}")


def codecs(path: Path | None = None, names: list[str] | None = None) -> dict[str, list[str]]:
    """The names of the decoders and, but on Windows, the encoders of the installed library or
    the one at ``path``, which Windows refuses. ``names``: on Windows ask only for these."""
    if sys.platform == "win32":
        if path:
            raise SystemExit(f"{path} was not asked: on Windows only the library of the installed "
                             "OpenCV can be. check_download.py compares its SHA-256.")
        names = names or NAMES
        with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
            there = dict(zip(names, pool.map(_ask_opencv, names)))
        if not _ask_opencv("h264") or _ask_opencv("no_such_decoder"):
            raise SystemExit("OpenCV does not answer which decoders there are")
        return {"decoders": [n for n in names if there[n]]}
    lib, state = _load(path or where()), ctypes.c_void_p()
    out: dict[str, list[str]] = {"decoders": [], "encoders": []}
    hevc_id = _hevc_id(lib)
    while codec := lib.av_codec_iterate(ctypes.byref(state)):
        name = codec.contents.name.decode()
        if codec.contents.id == hevc_id and "hevc" not in name:
            name = f"hevc ({name})"                          # an HEVC codec under another name
        for kind, known in (("decoders", lib.av_codec_is_decoder),
                            ("encoders", lib.av_codec_is_encoder)):
            if known(codec):
                out[kind].append(name)
    if unknown := set(out["decoders"]) - set(NAMES):
        raise SystemExit(f"codec_names.txt does not have {sorted(unknown)}")
    return {k: sorted(v) for k, v in out.items()}


def compare(before: dict, after: dict) -> list[str]:
    """What differs besides HEVC."""
    wrong = []
    for kind in before.keys() | after.keys():
        a, b = set(before.get(kind, ())), set(after.get(kind, ()))
        wrong += [f"{kind}: {n} is gone" for n in sorted(a - b) if "hevc" not in n]
        wrong += [f"{kind}: {n} is new" for n in sorted(b - a)]
        print(f"{kind}: {len(a)} before, {len(b)} after, gone: {sorted(a - b)}")
    return wrong


def wrong_in(path: Path | None = None) -> list[str]:
    """HEVC decoders and encoders of the installed library or the one at ``path``."""
    there = codecs(path, [n for n in NAMES if "hevc" in n])
    wrong = [f"{kind}: {n}" for kind, names in there.items() for n in names if "hevc" in n]
    if sys.platform != "win32":
        lib = _load(path or where())
        for name in ("avcodec_find_decoder", "avcodec_find_encoder"):
            if getattr(lib, name)(_hevc_id(lib)):
                wrong.append(f"{name} finds one for HEVC")
        if not lib.av_bsf_get_by_name(b"hevc_mp4toannexb"):
            wrong.append("hevc_mp4toannexb is missing")
    return wrong


def hevc() -> list[str]:
    """What is wrong with the installed library, for a download that has no HEVC decoder."""
    import cv2
    wrong = wrong_in()
    video = str(FIXTURES / "keys-hevc.mp4")
    if cv2.VideoCapture(video, cv2.CAP_FFMPEG).read()[0]:
        wrong.append("OpenCV decodes an HEVC video")
    cap, packets = cv2.VideoCapture(video, cv2.CAP_FFMPEG, [cv2.CAP_PROP_FORMAT, -1]), []
    while cap.grab():
        packets.append(cap.retrieve()[1].tobytes())
    if len(packets) != 80 or not all(p.startswith((b"\0\0\0\1", b"\0\0\1")) for p in packets):
        wrong.append(f"{len(packets)} packets of the 80 of an HEVC video, or not as a stream")
    return wrong


def main(what: str, *files: str) -> int:
    if what == "where":
        print(where())
        return 0
    if what == "list":
        Path(files[0]).write_text(json.dumps(codecs(), indent=1), encoding="utf-8")
        return 0
    if what == "compare":
        wrong = compare(*(json.loads(Path(f).read_text(encoding="utf-8")) for f in files))
    elif what == "hevc":
        print(files[0] if files else where())
        wrong = wrong_in(Path(files[0])) if files else hevc()
    else:
        raise SystemExit(__doc__)
    for line in wrong:
        print("WRONG:", line)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]) if sys.argv[1:] else print(__doc__))
