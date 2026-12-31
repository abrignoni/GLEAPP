"""Write the lists of packages the macOS builds take from conda-forge, osx-arm64.txt and
osx-64.txt, with the address and SHA-256 of each:

    python packaging/macos/lock.py <micromamba>

Run it on a Mac to take newer ones, after changing the versions below, and read the diff. The
reasons for conda-forge, for FFmpeg's LGPL build and for Pillow are in release.yml."""

import json
import subprocess
import sys
from pathlib import Path

# OpenCV and FFmpeg by their exact builds, one for each kind of Mac
WANT = {
    "osx-arm64": ["libopencv=5.0.0=headless_h3b8e439_12", "ffmpeg=9.0.2=lgpl_ha6b1e4b_7"],
    "osx-64": ["libopencv=5.0.0=headless_hc6ff45e_12", "ffmpeg=9.0.2=lgpl_h2734629_7"],
}

for kind, exact in WANT.items():
    got = subprocess.run(
        [sys.argv[1], "create", "--dry-run", "--json", "-y", "-n", "none", "--no-rc",
         "--override-channels", "-c", "conda-forge", "--platform", kind,
         "python=3.12", "py-opencv", "pillow", *exact],
        check=True, capture_output=True, text=True).stdout
    packages = json.loads(got)["actions"]["LINK"]
    # in the solver's order: some packages run a program of an earlier one when installed
    lines = [f"{p['url']}#sha256:{p['sha256']}" for p in packages]
    Path(__file__).with_name(f"{kind}.txt").write_text(
        "# Written by lock.py\n@EXPLICIT\n" + "\n".join(lines) + "\n", encoding="utf-8")
    print(kind, len(lines), "packages")
