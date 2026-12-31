"""A finished download holds GLEAPP's own video library and nothing else that decodes HEVC.

    python packaging/video_library/check_download.py FILE_OR_FOLDER

FILE is the .exe, the .zip around it, the .dmg, the .tar.gz, the .deb or the .rpm; FOLDER a build
in one folder. Run it on the kind of computer the download is for. Every program file that names
HEVC or FFmpeg's decoders is listed, and one that EXPECTED does not know fails the check. The
video library itself has to be the file files.txt names. On macOS PyInstaller and the signing
change the file, so it is loaded and asked instead."""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

import install

# What names HEVC and does not decode it: FFmpeg's other libraries and OpenCV's use of them,
# the AVIF libraries, Dolby Vision's data, a table of ICU, and heicreader, which asks the computer.
EXPECTED = re.compile(r"libavformat|libavfilter|libavutil|libswscale|libopencv_videoio|cv2\.(abi3|pyd)|"
                      r"libavif|_avif|libdovi|libicudata|heicreader")
TEXTS = (".txt", ".js", ".html", ".md", ".css", ".json", ".py", ".pyi", ".pyc")
NAMED = re.compile(rb"hevc|h\.?265|avcodec_find_decoder", re.IGNORECASE)
CODECS = b"HEVC (High Efficiency Video Coding)"      # in FFmpeg's list of all formats, always there


def _packed(data: bytes):
    """The files inside a PyInstaller single file, from the table at its end."""
    at = data.rfind(b"MEI\014\013\012\013\016")
    if at < 0:
        raise SystemExit("not a PyInstaller file")
    size, table, length = struct.unpack_from("!III", data, at + 8)
    start = at + 88 - size
    i, end = start + table, start + table + length
    while i < end:
        n, place, stored, _full, packed = struct.unpack_from("!IIIIB", data, i)
        body = data[start + place:start + place + stored]
        yield data[i + 18:i + n].rstrip(b"\0").decode().replace("\\", "/"), \
            zlib.decompress(body) if packed else body
        i += n


@contextlib.contextmanager
def _mounted(dmg: Path):
    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
                        "-mountpoint", t, str(dmg)], check=True, stdout=subprocess.DEVNULL)
        try:
            yield Path(t)
        finally:
            subprocess.run(["hdiutil", "detach", "-force", t], check=False,
                           stdout=subprocess.DEVNULL)


def files(path: Path):
    """(name, content, the place on the disk if it has one) of every file in a download."""
    kind = path.suffix.lower()
    if path.is_dir():
        for f in sorted(path.rglob("*")):
            if f.is_file() and not f.is_symlink():
                yield f.relative_to(path).as_posix(), f.read_bytes(), f
    elif kind == ".exe":
        yield from ((n, d, None) for n, d in _packed(path.read_bytes()))
    elif kind == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if not name.endswith(".exe"):
                    raise SystemExit(f"{name} beside the program in {path}")
                yield from ((n, d, None) for n, d in _packed(z.read(name)))
    elif kind == ".dmg":
        with _mounted(path) as folder:
            yield from files(folder)
    elif kind in (".gz", ".deb", ".rpm"):
        if kind == ".gz":
            tar = path.read_bytes()
        elif kind == ".deb":
            tar = subprocess.run(["dpkg-deb", "--fsys-tarfile", str(path)], check=True,
                                 capture_output=True).stdout
        else:
            tar = subprocess.run(["rpm2archive", "--nocompression", "-"], check=True,
                                 input=path.read_bytes(), capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            for m in t:
                if m.isfile():
                    yield m.name, t.extractfile(m).read(), None
    else:
        raise SystemExit(f"{path}: not a download")


def check(path: Path) -> list[str]:
    wrong, found, seen = [], 0, 0
    ours = install.pins()[install.kind()][3]
    for name, data, place in files(path):
        seen += 1
        if PurePosixPath(name).suffix.lower() in TEXTS or not NAMED.search(data):
            continue
        said = hashlib.sha256(data).hexdigest()
        if CODECS in data:
            found += 1
            print(f"video library   {name}  {said}")
            if sys.platform == "darwin":
                # in a process of its own: a disk image cannot be let go of while it is loaded
                if subprocess.run([*install.LIBRARY, "hevc", str(place)], check=False).returncode:
                    wrong.append(f"{name} has an HEVC decoder or could not be asked")
            elif said != ours:
                wrong.append(f"{name} is not the library files.txt names")
        elif EXPECTED.search(PurePosixPath(name).name):
            print(f"names HEVC      {name}")
        else:
            wrong.append(f"{name} names HEVC and is not known")
    print(f"{seen} files, {found} of them the video library")
    if not found:
        wrong.append("no video library was found")
    return wrong


def main(path: str) -> int:
    wrong = check(Path(path))
    for line in wrong:
        print("WRONG:", line)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
