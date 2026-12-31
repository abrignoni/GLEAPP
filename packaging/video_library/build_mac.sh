#!/bin/bash
# The video library of the two macOS downloads: conda-forge's FFmpeg package built again from
# the recipe inside that package, which names every tool and library it was built with.
#
#   build_mac.sh <work folder> <out folder>       on a Mac of the kind the library is for
#
# conda-build comes from conda-forge, the macOS SDK from Apple. conda-forge used the SDK 11.0,
# which Apple does not offer; 11.1 is the nearest one.
set -euo pipefail
. "$(dirname "$0")/options.sh"
mkdir -p "$1" "$2"
W="$(cd "$1" && pwd)"; O="$(cd "$2" && pwd)"
LIB=libavcodec.63.dylib
case "$(uname -m)" in
  arm64) KIND=osx-arm64; PACKAGE=ffmpeg-9.0.2-lgpl_ha6b1e4b_7
         PACKAGE_SHA256=3f34c3ed4aa59142fc124533b0b16ed13e3d4886a4816293f3343b61a2ee84ce
         MAMBA_SHA256=acef4eaab19ec2174ad5a449e5aad981ca326270db819502ff096a92fc31caa6 ;;
  *)     KIND=osx-64; PACKAGE=ffmpeg-9.0.2-lgpl_h2734629_7
         PACKAGE_SHA256=8c994958548afa8d64c88e8cebdc85f7ce03d88ca51bb48c4b9316f717cd3209
         MAMBA_SHA256=17b20c4271d65c030a5c86788f5ca86eb575187209f626edabdb8c6a875c6838 ;;
esac

fetch "https://conda.anaconda.org/conda-forge/$KIND/micromamba-2.10.0-0.tar.bz2" "$MAMBA_SHA256" "$W/mamba.tar.bz2"
tar -xjf "$W/mamba.tar.bz2" -C "$W" --strip-components 1 bin/micromamba
fetch "https://conda.anaconda.org/conda-forge/$KIND/$PACKAGE.conda" "$PACKAGE_SHA256" "$W/package.conda"
fetch "https://swcdn.apple.com/content/downloads/46/21/001-89745-A_56FM390IW5/v1um2qppgfdnam2e9cdqcqu2r6k8aa3lis/CLTools_macOSNMOS_SDK.pkg" \
  4e73e80b858430840417031b83f05adfbb21c6b4fc3ba4feea3b6022ab2e8258 "$W/sdk.pkg"

# A macOS library also hands on what it uses of libavutil, and libavfilter looks for some of
# that here. These are what only the HEVC decoder used.
KEEP=""
for name in av_container_fifo_alloc_avframe av_container_fifo_can_read av_container_fifo_free \
            av_container_fifo_read av_container_fifo_write av_frame_get_plane_buffer av_tdrdi_alloc; do
  KEEP="$KEEP,-u,_$name"
done

export MAMBA_ROOT_PREFIX="$W/mamba"
"$W/micromamba" create -y -q -p "$W/tools" --no-rc --override-channels -c conda-forge \
  python=3.14 conda-build=26.9.1
"$W/micromamba" package extract "$W/package.conda" "$W/package"
pkgutil --expand-full "$W/sdk.pkg" "$W/sdk"
export CONDA_BUILD_SYSROOT="$W/sdk/Payload/Library/Developer/CommandLineTools/SDKs/MacOSX11.1.sdk"
[ -d "$CONDA_BUILD_SYSROOT" ] || { echo "no SDK 11.1 in Apple's package"; exit 1; }

cp -R "$W/package/info/recipe" "$W/recipe"
cp "$HERE/imm5.patch" "$W/recipe/patches/"
"$W/tools/bin/python" - "$W/recipe" "$CONDA_BUILD_SYSROOT" "$FFMPEG_SHA256" "$WITHOUT_HEVC --extra-ldsoflags=-Wl$KEEP" <<'PY'
import sys
from pathlib import Path
recipe, sysroot, sha256, options = Path(sys.argv[1]), *sys.argv[2:]


def change(name, old, new):
    text = (recipe / name).read_text()
    assert text.count(old) == 1, (name, old, text.count(old))
    (recipe / name).write_text(text.replace(old, new))


assert f"  sha256: {sha256}\n" in (recipe / "meta.yaml").read_text(), "another FFmpeg"
change("meta.yaml", "\nbuild:\n", "\n    - patches/imm5.patch\nbuild:\n")
change("build.sh", "        --enable-vulkan \\\n", f"        --enable-vulkan \\\n        {options} \\\n")
change("conda_build_config.yaml", "/opt/conda-sdks/MacOSX11.0.sdk", sysroot)
PY

export CONDA_BLD_PATH="$W/bld" CONDA_PKGS_DIRS="$W/pkgs" CONDARC="$W/condarc"
printf 'channels: [conda-forge]\nchannel_priority: strict\n' > "$CONDARC"
"$W/tools/bin/conda-build" "$W/recipe" -m "$W/recipe/conda_build_config.yaml" --no-test \
  --no-anaconda-upload > "$O/build.log" 2>&1 || { tail -80 "$O/build.log"; exit 1; }
"$W/micromamba" package extract "$W"/bld/"$KIND"/ffmpeg-9.0.2-*.conda "$W/built"
cp -L "$W/built/lib/$LIB" "$O/$LIB"
mkdir -p "$O/old"
cp -L "$W/package/lib/$LIB" "$O/old/$LIB"
nm -gUj "$O/old/$LIB" | sort -u > "$W/names-old"
nm -gUj "$O/$LIB" | sort -u > "$W/names-new"
grep -q '^_avcodec_open2' "$W/names-old"
comm -23 "$W/names-old" "$W/names-new" > "$W/names-gone"
[ ! -s "$W/names-gone" ] || { echo "names only the library of the package has:"; cat "$W/names-gone"; exit 1; }
mkdir -p "$O/source"
cp -R "$W/recipe" "$O/source/recipe-$KIND"
