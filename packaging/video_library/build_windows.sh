#!/bin/bash
# The video library of the Windows x64 download: opencv_videoio_ffmpeg_64.dll, made with
# OpenCV's own scripts (github.com/opencv/opencv_3rdparty, folder ffmpeg), which build it on
# Linux with MinGW from the sources of FFmpeg, openh264, libvpx, aom and OpenCV.
#
#   build_windows.sh <work folder> <out folder>       on Linux with Docker
set -euo pipefail
. "$(dirname "$0")/options.sh"
mkdir -p "$1" "$2"
W="$(cd "$1" && pwd)"; O="$(cd "$2" && pwd)"
DLL=opencv_videoio_ffmpeg_64.dll
get() { # folder url ref commit
  git init -q "$1"
  git -C "$1" fetch -q --depth 1 "$2" "$3"
  git -C "$1" checkout -q FETCH_HEAD
  [ "$(git -C "$1" rev-parse HEAD)" = "$4" ] || { echo "$1 is not $4"; exit 1; }
}
# the commit OpenCV 5.1.0 takes the DLL from (3rdparty/ffmpeg/ffmpeg.cmake), and 5.1.0 itself
S=11bef4e1575a7f3c1577e726c1d7845ea02bce45
V=f7ca3a382a311db3a14f956698bb2520bd2d96de
mkdir -p "$W/build"
get "$W/scripts" https://github.com/opencv/opencv_3rdparty.git $S $S
get "$W/build/opencv" https://github.com/opencv/opencv.git $V $V
get "$W/build/ffmpeg" https://git.ffmpeg.org/ffmpeg.git "refs/tags/n$FFMPEG" 946fcce07b6dcd0331c8cc609192aeff5e1924f8
get "$W/build/openh264" https://github.com/cisco/openh264.git refs/tags/v2.7.0 1bca62311e447fd9c39fc93de2c4b96cd5ce971c
get "$W/build/libvpx" https://chromium.googlesource.com/webm/libvpx.git refs/tags/v1.17.0 6df3ec34557879fff673706f4a1d9fbd0f3a6f0e
get "$W/build/aom" https://aomedia.googlesource.com/aom refs/tags/v3.15.0 de4c1d1edc49723a78954d30a83690aa1937422f
mkdir -p "$O/source" "$O/old"
for part in ffmpeg openh264 libvpx aom; do
  git -C "$W/build/$part" archive --prefix="$part/" -o "$O/source/$part.tar.gz" HEAD
done
git -C "$W/scripts" archive --prefix=opencv_3rdparty/ -o "$O/source/opencv_3rdparty-scripts.tar.gz" \
  HEAD ffmpeg ":(exclude)*.dll"
cp "$HERE/imm5.patch" "$O/source/"
touch "$W/build/env.sh"                    # the scripts read it, OpenCV's own is empty
A="$W/scripts/ffmpeg"
mv "$A/$DLL" "$O/old/$DLL"
git -C "$W/build/ffmpeg" apply "$HERE/imm5.patch"

# without the 32-bit half, and with the options
python3 - "$A" "$WITHOUT_HEVC" <<'PY'
import re
import sys
from pathlib import Path

folder, options = Path(sys.argv[1]), sys.argv[2]
script = folder / "make_mingw.sh"
parts, cut = [], 0
for part in re.split(r"(?ms)^(\(\n.*?^\)\n)", script.read_text()):
    if part.startswith("(\n") and re.search(r"i686-w64|x86-mingw", part):
        part, cut = "(\n:\n)\n", cut + 1
    parts.append(part)
text, n = re.subn(r'(?m)^(FFMPEG_CONFIGURE_OPTIONS=".*)"$', lambda m: f'{m[1]} {options}"', "".join(parts))
assert (cut, n) == (4, 1), (cut, n)
script.write_text(text)
plugin = folder / "build_videoio_plugin.sh"
text = plugin.read_text()
assert text.count(" build_opencv_32 build_plugin_32}") == 1
plugin.write_text(text.replace(" build_opencv_32 build_plugin_32}", "}"))
PY
chmod +x "$A"/*.sh
sed -i 's|^FROM ubuntu:24.04$|FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09|' "$A/docker/Dockerfile"
grep -q '^FROM ubuntu:24.04@sha256' "$A/docker/Dockerfile"
docker build -q -t mingw "$A/docker"
docker run --rm mingw dpkg-query -W > "$O/tools.txt"
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$A:/app" -v "$W/build:/build" \
  mingw bash -c "cd /app && ./make_mingw.sh /build" > "$O/build.log" 2>&1 || { tail -80 "$O/build.log"; exit 1; }
found="$(find "$A" -name "$DLL")"
[ -f "$found" ] || { echo "expected one DLL, got: $found"; exit 1; }
cp "$found" "$O/$DLL"
