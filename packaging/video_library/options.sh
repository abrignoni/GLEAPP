# What the video library of the downloads is built with, read by the three build scripts:
# FFmpeg as OpenCV's package has it, without the HEVC decoders and encoders. What reads an
# HEVC file and hands out its packets stays, the computer's own decoder gets them from GLEAPP.
FFMPEG=9.0.2
FFMPEG_SHA256=84960df915059e8754fef2cd7c9afeb614062b1b5458ec471eecee619ee04e98
WITHOUT_HEVC="--disable-decoder=hevc* --disable-encoder=hevc* --enable-bsf=hevc_mp4toannexb,h264_mp4toannexb"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

fetch() { # url sha256 file
  curl -fsSL --retry 3 -o "$3" "$1"
  local got
  got="$( (sha256sum "$3" 2>/dev/null || shasum -a 256 "$3") | cut -c1-64)"
  [ "$got" = "$2" ] || { echo "$1 is $got, not $2"; exit 1; }
}
