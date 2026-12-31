"""Put GLEAPP's own video library into the installed OpenCV, before a build.

    python packaging/video_library/install.py [FOLDER]

files.txt names, for each kind of computer, the file, the SHA-256 of the one OpenCV comes with
(on macOS its conda package) and the SHA-256 of ours, which is fetched from github.com/abrignoni/gleapp-video-library. A
FOLDER with the files is used instead of the download. Anything else than the expected files
stops the build: a new OpenCV needs a new library, see .claude/rules/gleapp-build-and-release.md.

This changes the Python environment it runs in."""

from __future__ import annotations

import hashlib
import platform
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIBRARY = [sys.executable, str(HERE / "library.py")]


def pins() -> dict[str, tuple[str, str, str, str]]:
    """kind of computer: (its line in files.txt) address, file, SHA-256 of OpenCV's, of ours"""
    out, release = {}, ""
    for line in (HERE / "files.txt").read_text(encoding="utf-8").splitlines():
        words = line.split("#")[0].split()
        if words[:1] == ["release"]:
            release = words[1]
        elif words:
            computer, name, theirs, ours = words
            out[computer] = (f"{release}/{name}", name, theirs, ours)
    return out


def kind() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    return f"{system}-{'x64' if machine in ('amd64', 'x86_64') else machine}"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_ours() -> bool:
    """Whether the installed OpenCV has our library, for the notices of a build."""
    said = subprocess.run([*LIBRARY, "where"], check=False, capture_output=True, text=True)
    return said.returncode == 0 and kind() in pins() \
        and sha256(Path(said.stdout.strip())) == pins()[kind()][3]


def main(folder: str = "") -> int:
    if kind() not in pins():
        raise SystemExit(f"no video library for {kind()}")
    url, name, theirs, ours = pins()[kind()]
    place = Path(subprocess.run([*LIBRARY, "where"], check=True, capture_output=True,
                                text=True).stdout.strip())
    if sha256(place) == ours:
        print(place, "is ours already")
        return subprocess.run([*LIBRARY, "hevc"], check=False).returncode
    # On macOS conda writes its folder into the file, so the package tells which one it is.
    if not (Path(sys.prefix, "conda-meta", theirs + ".json").is_file()
            if sys.platform == "darwin" else sha256(place) == theirs):
        raise SystemExit(f"{place} is not the file of the OpenCV that files.txt was written for")
    # the control: the library that is there has to be found to have an HEVC decoder
    if "WRONG: decoders: hevc" not in subprocess.run([*LIBRARY, "hevc"], check=False, text=True,
                                                     errors="replace", capture_output=True).stdout:
        raise SystemExit("the check does not see the HEVC decoder of OpenCV's own library")
    if folder:
        data = Path(folder, name).read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=300) as r:
            data = r.read()
    if hashlib.sha256(data).hexdigest() != ours:
        raise SystemExit(f"{url} is not the file files.txt names")
    place.unlink()                       # it can be a hard link into a cache of packages
    place.write_bytes(data)
    place.chmod(0o755)
    print("installed", name, "as", place)
    return subprocess.run([*LIBRARY, "hevc"], check=False).returncode


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
