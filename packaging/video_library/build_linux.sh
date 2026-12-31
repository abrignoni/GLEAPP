#!/bin/bash
# The video library of the Linux x64 downloads: FFmpeg built again in the image that made
# OpenCV's package, with the options of that image's own recipe
# (github.com/opencv/opencv-python, tag 95, docker/manylinux_2_28/Dockerfile_x86_64).
#
#   build_linux.sh <out folder>       on Linux x64 with Docker
#
# The library has to take the place of the one in OpenCV's package, whose tools renamed it and
# what it needs. It gets the same names.
set -euo pipefail
. "$(dirname "$0")/options.sh"
IMAGE=quay.io/opencv-ci/opencv-python-manylinux_2_28-x86-64@sha256:19509befc1bb5695966a0523195de288d748754969e7f6fdb511e001c173f52c
WHEEL=https://files.pythonhosted.org/packages/c2/be/cdf44e32b580af6c0e8f237665c538e6a5a37872f865e92e08fb854d5fd9/opencv_python_headless-5.1.0.95-cp37-abi3-manylinux_2_28_x86_64.whl
WHEEL_SHA256=7d387d4a64abe0c737440d38b5a90822f9bbcc10c8ce06a35904d6ecf7a2fb30
mkdir -p "$1"; O="$(cd "$1" && pwd)"
mkdir -p "$O/source"
fetch "https://ffmpeg.org/releases/ffmpeg-$FFMPEG.tar.gz" "$FFMPEG_SHA256" "$O/source/ffmpeg-$FFMPEG.tar.gz"
fetch "$WHEEL" "$WHEEL_SHA256" "$O/wheel.zip"
unzip -qoj "$O/wheel.zip" '*/libavcodec-*' -d "$O/old"
rm "$O/wheel.zip"
cp "$HERE/imm5.patch" "$O/source/"

docker run --rm --user root -v "$O:/out" -e "WITHOUT_HEVC=$WITHOUT_HEVC" "$IMAGE" bash -c '
  set -euo pipefail
  # the image changed both after it had made FFmpeg: with this PATH gcc is its version 14
  unset LDFLAGS
  export PATH=/opt/Qt5.15.19/bin:/opt/clang/bin:/opt/rh/gcc-toolset-14/root/usr/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
  mkdir /work; cd /work
  tar -xf /out/source/ffmpeg-*.tar.gz --strip-components 1
  patch -p1 < /out/source/imm5.patch
  PKG_CONFIG_PATH=/ffmpeg_build/lib/pkgconfig ./configure --prefix=/ffmpeg_build \
    --extra-cflags=-I/ffmpeg_build/include --extra-ldflags=-L/ffmpeg_build/lib \
    --pkg-config-flags=--static --enable-openssl --enable-libvpx --enable-shared --enable-pic \
    --enable-libdav1d --bindir=/root/bin $WITHOUT_HEVC
  make -j"$(nproc)" V=0
  old=(/out/old/libavcodec-*)
  [ "${#old[@]}" = 1 ]
  new="/out/$(basename "${old[0]}")"
  cp -L libavcodec/libavcodec.so "$new"
  strip --strip-unneeded "$new"
  for need in $(patchelf --print-needed "$new"); do
    if ! patchelf --print-needed "${old[0]}" | grep -qxF "$need"; then
      # libavutil.so.61 is libavutil-9a3cc128.so.61.1.102 there
      named="$(patchelf --print-needed "${old[0]}" | grep -E "^${need%%.so*}-[0-9a-f]+\.so" || true)"
      [ -n "$named" ] || { echo "$need is not needed by the library of the package"; exit 1; }
      patchelf --replace-needed "$need" "$named" "$new"
    fi
  done
  patchelf --set-soname "$(patchelf --print-soname "${old[0]}")" "$new"
  patchelf --force-rpath --set-rpath "$(patchelf --print-rpath "${old[0]}")" "$new"
  diff <(patchelf --print-needed "${old[0]}" | sort) <(patchelf --print-needed "$new" | sort)
  nm -D --defined-only "${old[0]}" | cut -d" " -f3 | sort -u > names-old
  nm -D --defined-only "$new" | cut -d" " -f3 | sort -u > names-new
  grep -q "^avcodec_open2" names-old
  comm -23 names-old names-new > names-gone
  [ ! -s names-gone ] || { echo "names only the library of the package has:"; cat names-gone; exit 1; }
  # the same compiler, or the library can be slower
  gcc_of() { readelf -p .comment "$1" | grep -o "GCC: .*"; }
  gcc_of "${old[0]}" > gcc-old
  gcc_of "$new" > gcc-new
  diff gcc-old gcc-new
  chmod -R a+rwX /out
' > "$O/build.log" 2>&1 || { tail -80 "$O/build.log"; exit 1; }
