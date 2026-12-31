#!/usr/bin/env python3
"""Assemble the third-party notices a distributed build has to carry.

Nearly every permissive licence asks for the same thing and asks for it in the
binary, not only in the source tree: MIT wants its notice in "all copies or
substantial portions", BSD wants it "in the documentation and/or other materials
provided with the distribution", and the Apache 1.1 licence on the vendored
Impacket code wants a named acknowledgment in the end-user documentation. A frozen
build is a binary distribution, so all of it belongs inside the build.

PyInstaller does not do this by itself. It copies a package's dist-info only when a
hook happens to ask for metadata, so on one measured build 45 installed
distributions produced 14 dist-info folders, and GLEAPP's own LICENSE was not in the
bundle at all.

    python3 tools/make_notices.py                 # write NOTICES.txt at the repo root
    python3 tools/make_notices.py --check         # report gaps, write nothing
    python3 tools/make_notices.py -o somewhere.txt

packaging/gleapp.spec calls build_notices() with the distributions PyInstaller
actually bundled, so the file cannot credit something the build does not ship, nor
miss something it does.

A package that ships no licence text is reported, never skipped. Three did when this
was written (proxy_tools and two pyobjc frameworks), each declaring MIT in metadata
and shipping no file, and the entry says exactly that. A package with neither a text
nor a declared licence is the one case the build refuses, because then nothing is
known about it at all.
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import platform
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

# Installed so the build can run, never part of what it ships. Keeping this list
# short and explicit is deliberate: anything not named here is treated as shipped,
# so a new dependency lands in the notices rather than being silently dropped.
BUILD_ONLY = {
    "pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib",
    "altgraph", "macholib", "pefile", "pywin32-ctypes",
    "pytest", "pytest-xdist", "execnet", "iniconfig", "pluggy", "piexif", "pylint", "astroid",
    # the encoder that writes the HEIC test fixture; the app decodes with heicreader
    # and packaging/gleapp.spec excludes this one from the build
    "pillow-heif",
}

# Licence texts that live in this repo rather than in a package. The vendored
# readers and the YuNet model are MIT, the SFace and DINOv2 models are Apache 2.0, Impacket is
# Apache 1.1, the map code is BSD-3-Clause with some MIT parts and the map glyphs are
# OFL 1.1, and each asks for its notice to travel with a binary copy (the Protomaps
# text also covers the style design, which is CC0 and asks nothing). A vendored file's
# or a model's label names that file, and tests/test_notices.py relies on it to check
# that every model packaging/gleapp.spec copies out of gleapp/models has an entry
# here. tests/test_licence_metadata.py checks every licence text under gleapp/ has one.
REPO_NOTICES = [
    ("GLEAPP", "LICENSE"),
    ("Impacket (gleapp/vendor/impacket_ese.py)", "gleapp/vendor/LICENSE-impacket"),
    ("qnxprobe (gleapp/vendor/qnxprobe.py)", "gleapp/vendor/LICENSE-qnxprobe"),
    ("ewfprobe (gleapp/vendor/ewfprobe.py)", "gleapp/vendor/LICENSE-ewfprobe"),
    ("mediacarve (gleapp/vendor/mediacarve.py)", "gleapp/vendor/LICENSE-mediacarve"),
    ("exoprobe (gleapp/vendor/exoprobe.py)", "gleapp/vendor/LICENSE-exoprobe"),
    ("c2pareader (gleapp/vendor/c2pareader.py)", "gleapp/vendor/LICENSE-c2pareader"),
    ("SFace face-recognition model (gleapp/models/face_recognition_sface_2021dec.onnx)",
     "gleapp/models/LICENSE-sface"),
    ("DINOv2-small image model (gleapp/models/dinov2_small.onnx)",
     "gleapp/models/LICENSE-dinov2"),
    ("YuNet face-detection model (gleapp/models/face_detection_yunet_2023mar.onnx)",
     "gleapp/models/LICENSE-yunet"),
    ("MapLibre GL JS (gleapp/web/static/maps/maplibre-gl.js, maplibre-gl.css)",
     "gleapp/web/static/maps/LICENSE-maplibre-gl.txt"),
    ("PMTiles (gleapp/web/static/maps/pmtiles.js)",
     "gleapp/web/static/maps/LICENSE-pmtiles.txt"),
    ("Protomaps basemap styles and sprites (gleapp/web/static/maps/layers-*.json, sprites/)",
     "gleapp/web/static/maps/LICENSE-protomaps-basemaps.txt"),
    ("Noto Sans map glyphs (gleapp/web/static/maps/fonts/)",
     "gleapp/web/static/maps/fonts/OFL.txt"),
]

# GLEAPP's own distribution, as pyproject.toml names it. REPO_NOTICES already carries
# its LICENSE and every other licence text its wheel names in license-files, so
# describing it again as an installed package would print each of them a second time.
# tests/test_licence_metadata.py pins this to the name in pyproject.toml.
OWN_DISTRIBUTION = "gleapp-forensics"

# Binaries a package carries without carrying their terms. pywebview bundles
# Microsoft's WebView2 SDK assemblies on Windows and ships only its own BSD licence,
# so the terms that actually cover those files have to come from somewhere. They are
# Microsoft.Web.WebView2 from NuGet, and that package's LICENSE.txt is BSD-3-Clause
# whose second clause asks for the notice in a binary distribution. A copy is kept at
# packaging/licenses/ and reproduced in the notice beside the package that carries it.
CARRIED_BINARIES = {
    "pywebview": {
        "note": (
            "pywebview bundles Microsoft's WebView2 SDK assemblies on Windows:\n"
            "Microsoft.Web.WebView2.Core.dll, Microsoft.Web.WebView2.WinForms.dll and\n"
            "WebView2Loader.dll for x64, x86 and arm64. All five are byte-identical\n"
            "(SHA-256) to the NuGet package Microsoft.Web.WebView2 1.0.3856.49, whose\n"
            "LICENSE.txt is the BSD-3-Clause text reproduced below. pywebview ships no\n"
            "copy of it, so GLEAPP carries one, which is what that licence's second\n"
            "clause asks for.\n"
            "\n"
            "The WebView2 Runtime is a separate, proprietary Microsoft component and is\n"
            "NOT bundled: it ships with Windows, and packaging/installer.iss shows how a\n"
            "build could chain Microsoft's bootstrapper if an older machine needs it."
        ),
        "licence": "packaging/licenses/LICENSE-webview2.txt",
    },
}

# FFmpeg's libavcodec inside OpenCV is a build of our own in the downloads, see
# packaging/video_library/. OpenCV's package and conda-forge's do not know of it.
FFMPEG_NOTE = """\
OpenCV reads videos with FFmpeg (https://ffmpeg.org). The library of its codecs in this
build, libavcodec, or opencv_videoio_ffmpeg*.dll on Windows, was built by the GLEAPP project
from FFmpeg 9.0.2, without the HEVC decoder and encoders and with one small change to the
IMM5 decoder. The source, the change, the build scripts and the settings are at
https://github.com/abrignoni/gleapp-video-library/releases/tag/ffmpeg-9.0.2-1.
FFmpeg belongs to its authors. This library calls itself "LGPL version 2.1 or later" on
Windows and Linux and "LGPL version 3 or later" on macOS. The texts follow."""
FFMPEG_TEXTS = [f"packaging/licenses/ffmpeg-COPYING.{x}.txt" for x in ("LGPLv2.1", "LGPLv3", "GPLv3")]

_HEADER = """\
THIRD-PARTY NOTICES
===================

This build includes the software listed below. Each entry gives the licence the
package declares and, where the package ships one, its licence text in full.

GLEAPP's own licence is the first entry. Everything after it belongs to someone
else and is reproduced here because its licence asks for the notice to travel with
a binary copy.
"""

_RULE = "=" * 78


def _norm(name: str) -> str:
    return (name or "").strip().lower().replace("_", "-")


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def declared_licence(dist: md.Distribution) -> str:
    """The licence a package states in metadata, as a name rather than a text."""
    meta = dist.metadata
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    classifiers = [c.rsplit("::", 1)[-1].strip()
                   for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return ", ".join(classifiers)
    # the free-text License field is often the whole licence, so keep the first line
    lic = (meta.get("License") or "").strip()
    return lic.splitlines()[0][:80] if lic else ""


def licence_texts(dist: md.Distribution) -> list[tuple[str, str]]:
    """Every licence text a package ships, as (file name, text).

    Both places are searched. A package's dist-info carries what the wheel declared
    as licence files, and some packages instead keep them beside their code, which
    is where OpenCV puts the 179 KB third-party notice covering the FFmpeg stack it
    bundles. Missing either one would drop real notices.
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for f in dist.files or []:
        name = str(f).rsplit("/", 1)[-1]
        upper = name.upper()
        in_dist_info = ".dist-info/" in str(f)
        looks_like = upper.startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE"))
        if not (looks_like or (in_dist_info and "/licenses/" in str(f))):
            continue
        if not looks_like and not name:
            continue
        try:
            path = Path(dist.locate_file(f))
        except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            # a broken metadata entry must not stop the notices being written
            continue
        if not path.is_file():
            continue
        text = _read(path)
        if not text or text in seen:
            continue
        seen.add(text)
        out.append((name, text))
    return sorted(out)


def _entry(dist: md.Distribution) -> dict:
    name = dist.metadata["Name"] or "?"
    return {
        "name": name,
        "version": dist.version or "?",
        "declared": declared_licence(dist),
        "texts": licence_texts(dist),
    }


def installed_entries(only: set[str] | None = None) -> list[dict]:
    """One entry per shipped distribution, skipping the build-only ones and GLEAPP's own.

    ``only`` is the set of distribution names the build actually bundles. Without
    it every installed distribution is described, which over-reports rather than
    under-reports: a notices file listing something absent is untidy, one missing
    something present is the failure worth avoiding. GLEAPP itself is skipped because
    REPO_NOTICES already carries every text its wheel does.
    """
    entries, seen = [], set()
    for dist in md.distributions():
        name = _norm(dist.metadata["Name"] or "")
        if not name or name in BUILD_ONLY or name == OWN_DISTRIBUTION or name in seen:
            continue
        if only is not None and name not in only:
            continue
        seen.add(name)
        entries.append(_entry(dist))
    return sorted(entries, key=lambda e: e["name"].lower())


def conda_entries(files: list[str], prefix: Path | None = None) -> list[dict]:
    """One entry per conda package that one of the files belongs to.

    The macOS build takes OpenCV and the libraries below it from conda-forge. conda notes in
    conda-meta which files a package brought and where it was unpacked; its licence texts
    are there, not in the environment. Without conda there is nothing to list.
    """
    prefix = Path(prefix or sys.prefix).resolve()
    shipped = {Path(f).resolve() for f in files}
    entries = []
    for note in sorted((prefix / "conda-meta").glob("*.json")):
        package = json.loads(note.read_text(encoding="utf-8"))
        if not any((prefix / f).resolve() in shipped for f in package["files"]):
            continue
        unpacked = Path(package["extracted_package_dir"])
        if not unpacked.is_dir():
            raise SystemExit(f"{unpacked} is gone, and the licence texts of {package['name']} with it")
        texts = unpacked / "info" / "licenses"
        entries.append({
            "name": package["name"],
            "version": package["version"],
            "declared": package.get("license") or "",
            "texts": [(f.relative_to(texts).as_posix(), _read(f) or "")
                      for f in sorted(texts.rglob("*")) if f.is_file()],
        })
    return entries


def python_entry() -> dict:
    """Python itself. On Windows its text also covers the libraries that come with it."""
    places = [Path(sys.base_prefix, "LICENSE.txt"),
              Path(sysconfig.get_path("stdlib"), "LICENSE.txt")]
    texts = [("LICENSE.txt", text) for text in map(_read, places) if text]
    return {"name": "Python", "version": platform.python_version(),
            "declared": "PSF-2.0", "texts": texts[:1]}


def system_entries(files: list[str]) -> list[dict]:
    """One entry per Debian or Ubuntu package that one of the files belongs to.

    PyInstaller takes Python's system libraries, OpenSSL and others, from the computer it
    runs on. Their terms are in /usr/share/doc. Without dpkg there is nothing to look up.
    """
    if not shutil.which("dpkg-query"):
        return []
    out: dict[str, dict] = {}
    for file in sorted({str(Path(f).resolve()) for f in files}):
        if not file.startswith(("/lib/", "/usr/lib/")):
            continue
        # dpkg can know a file under /lib that the computer has under /usr/lib
        for spelling in (file, file.removeprefix("/usr")):
            said = subprocess.run(["dpkg-query", "-S", spelling], check=False,
                                  capture_output=True, text=True).stdout
            if said:
                break
        name = said.split(":")[0].split(",")[0] or Path(file).name
        text = _read(Path("/usr/share/doc", name, "copyright"))
        out[name] = {"name": name, "version": "(Debian or Ubuntu package)",
                     "declared": "in the text below" if text else "",
                     "texts": [("copyright", text)] if text else []}
    return list(out.values())


def gaps(entries: list[dict]) -> list[str]:
    """Distributions nothing is known about: no licence text and no declaration.

    A package that ships no text but declares a licence is not a gap. Three did
    when this was written and the notice says so for each. A package with neither
    is the case the build refuses, because the notice would have nothing to say.
    """
    return sorted(e["name"] for e in entries if not e["texts"] and not e["declared"])


def build_notices(only: set[str] | None = None, root: Path | None = None,
                  files: list[str] | None = None, our_ffmpeg: bool = False) -> tuple[str, list[str]]:
    """The whole notices text, and the list of distributions nothing is known about.

    ``files`` are the places the bundled files come from, to find their conda packages.
    ``our_ffmpeg``: packaging/video_library/install.py has put our library into OpenCV."""
    root = root or Path(__file__).resolve().parent.parent
    entries = installed_entries(only)
    known = {_norm(e["name"]) for e in entries}
    more = conda_entries(files or [])
    if files and not any(e["name"] in ("python", "libpython") for e in more):
        more.append(python_entry())
    entries += [e for e in more + system_entries(files or []) if _norm(e["name"]) not in known]
    entries.sort(key=lambda e: e["name"].lower())
    parts = [_HEADER]

    for label, rel in REPO_NOTICES:
        text = _read(root / rel)
        if text is None:
            continue
        parts.append(f"{_RULE}\n{label}\n{_RULE}\n\n{text}\n")

    if our_ffmpeg:
        texts = "\n".join(f"--- {Path(rel).name} ---\n{(root / rel).read_text(encoding='utf-8')}"
                          for rel in FFMPEG_TEXTS)
        parts.append(f"{_RULE}\nFFmpeg (the video library of OpenCV)\n{_RULE}\n\n"
                     f"{FFMPEG_NOTE}\n\n{texts}\n")

    for e in entries:
        head = f"{e['name']} {e['version']}"
        declared = f"Declared licence: {e['declared']}" if e["declared"] else \
                   "Declared licence: not stated by the package"
        block = [f"{_RULE}\n{head}\n{_RULE}\n", declared]
        carried = CARRIED_BINARIES.get(_norm(e["name"]))
        if carried:
            block.append("\n" + carried["note"])
            extra = _read(root / carried["licence"])
            if extra:
                block.append(f"\n--- {Path(carried['licence']).name} ---\n{extra}")
        if e["texts"]:
            for fname, text in e["texts"]:
                block.append(f"\n--- {fname} ---\n{text}")
        else:
            block.append("\nThis package ships no licence text of its own; the licence it "
                         "declares is recorded above.")
        parts.append("\n".join(block) + "\n")

    return "\n".join(parts), gaps(entries)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", "--output", default="NOTICES.txt",
                    help="where to write (default: NOTICES.txt at the repo root)")
    ap.add_argument("--check", action="store_true",
                    help="report distributions nothing is known about, write nothing")
    args = ap.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    text, missing = build_notices(root=root)
    entries = installed_entries()
    no_text = [e["name"] for e in entries if not e["texts"]]

    print(f"{len(entries)} shipped distribution(s)")
    print(f"  with a licence text: {len(entries) - len(no_text)}")
    if no_text:
        print(f"  declaring a licence but shipping no text: {', '.join(sorted(no_text))}")
    if missing:
        print(f"  NOTHING KNOWN (no text, no declaration): {', '.join(missing)}")

    if args.check:
        return 1 if missing else 0

    out = Path(args.output)
    if not out.is_absolute():
        out = root / out
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out} ({len(text):,} characters)")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
