"""Thumbnail generation and video key-frame extraction (OpenCV)."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import imaging
from .workers import worker_command

THUMB_SIZE = (320, 320)


def _flatten(im: Image.Image) -> Image.Image:
    """RGB copy of ``im``, compositing any transparency onto white so a mostly
    transparent asset (an app icon, a CgBI PNG) doesn't thumbnail to black."""
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def _thumb_name(path: str, suffix: str = "") -> str:
    h = hashlib.sha1(f"{path}{suffix}".encode("utf-8", "replace")).hexdigest()
    return f"{h}.jpg"


def make_image_thumb(src: str | Path, thumb_dir: Path, img: Image.Image | None = None,
                     *, replace: bool = False) -> str | None:
    """Write a JPEG thumbnail for an image; return its filename (relative).

    The name comes from ``src``, so an existing thumbnail is kept unless ``replace``:
    a forced pass after a decoder fix must not keep the picture the old decode made.
    A replacement is written beside it first, so a failed one leaves the old in place."""
    thumb_dir.mkdir(parents=True, exist_ok=True)
    name = _thumb_name(str(src))
    dest = thumb_dir / name
    if dest.exists() and not replace:
        return name
    part = dest.with_name(dest.name + ".part")
    try:
        im = img if img is not None else imaging.load_any(src)
        im = _flatten(im)                  # load_any has already turned it
        im.thumbnail(THUMB_SIZE, Image.LANCZOS)
        im.save(part, "JPEG", quality=82)
        os.replace(part, dest)
        return name
    except Exception:
        part.unlink(missing_ok=True)
        return name if dest.exists() else None


def _frame_to_pil(frame: np.ndarray) -> Image.Image:
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


def _reading_time(paths: list) -> int:
    """Seconds to allow on top of a timeout: a video is read from start to end, a
    long one twice, and a slow drive gives about 20 MB a second."""
    size = 0
    for p in paths:
        try:
            size += os.path.getsize(p)
        except OSError:
            pass
    return size // 10_000_000


def _tell_of_crash(r) -> None:
    """What a child process wrote before it crashed, for whoever looks for the reason."""
    if r.returncode:
        print(f"video worker ended with {r.returncode}: {(r.stderr or '')[-2000:]}", file=sys.stderr)


def extract_video_isolated(path: str | Path, thumb_dir: Path, *,
                           count: int, screen: bool, timeout: int = 120) -> dict | None:
    """Probe + key frames in a child process; None if it crashes/hangs/times out."""
    import json as _json
    import subprocess

    thumb_dir.mkdir(parents=True, exist_ok=True)
    cmd = worker_command("vidworker") + [str(path), str(thumb_dir), str(count),
                                         "1" if screen else "0"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout + _reading_time([path]))
    except (subprocess.TimeoutExpired, OSError):
        return None
    _tell_of_crash(r)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        return _json.loads(r.stdout)
    except _json.JSONDecodeError:
        return None


def extract_videos_batch(paths: list[str], thumb_dir: Path, *, count: int,
                         screen: bool, timeout: int = 900, _depth: int = 0
                         ) -> dict[str, dict | None]:
    """Process a batch of videos in one child process.

    Returns {path: result | None}.  A native decoder abort ends the child
    process; whatever it didn't emit a verdict for is bisected and re-run so one
    poison-pill file can't fail its whole batch.
    """
    import json as _json
    import subprocess
    import tempfile

    if not paths:
        return {}
    thumb_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict | None] = {p: None for p in paths}
    lf = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8")
    try:
        _json.dump(paths, lf)
        lf.close()
        cmd = worker_command("vidworker") + ["--batch", lf.name, str(thumb_dir),
                                             str(count), "1" if screen else "0"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=timeout + _reading_time(paths))
            _tell_of_crash(r)
            lines = (r.stdout or "").splitlines()
        except (subprocess.TimeoutExpired, OSError):
            lines = []
        emitted: set[str] = set()
        for line in lines:
            try:
                rec = _json.loads(line)
            except _json.JSONDecodeError:
                continue
            emitted.add(rec["path"])
            out[rec["path"]] = rec.get("result") if rec.get("ok") else None

        missing = [p for p in paths if p not in emitted]
        if missing:
            if len(missing) == 1 or _depth >= 10:
                for p in missing:
                    out[p] = extract_video_isolated(p, thumb_dir, count=count,
                                                    screen=screen)
            else:
                mid = len(missing) // 2
                for half in (missing[:mid], missing[mid:]):
                    out.update(extract_videos_batch(
                        half, thumb_dir, count=count, screen=screen,
                        timeout=timeout, _depth=_depth + 1))
        return out
    finally:
        try:
            Path(lf.name).unlink()
        except OSError:
            pass


def probe_video(path: str | Path) -> dict:
    """Duration / dimensions via OpenCV (no ffprobe dependency)."""
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return {"duration": None, "width": None, "height": None}
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or None
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or None
        dur = (frames / fps) if fps > 0 and frames > 0 else None
        return {"duration": dur, "width": w, "height": h}
    finally:
        cap.release()


def _count_frames(path: str | Path) -> int:
    """How many frames decode when the video is read in order from the start."""
    cap = cv2.VideoCapture(str(path))  # pylint: disable=no-member
    try:
        n = 0
        while cap.grab():
            n += 1
        return n
    finally:
        cap.release()


def extract_video(path: str | Path, thumb_dir: Path, *, count: int) -> dict:
    """Size, length and pictures of a video, and what is wrong with it (``error``). The
    pictures are key frames stored in it where ``keyframes`` can draw them, which is several
    times faster than decoding up to evenly spaced ones."""
    from . import keyframes

    got = keyframes.pictures(path, count)
    if got is None:
        frames = extract_keyframes(path, thumb_dir, count=count)
        cut = frames and keyframes.cut_short(path)
        return {"info": probe_video(path), "frames": frames,
                "error": f"{imaging.DAMAGED_VIDEO}the file is cut short." if cut else ""}
    thumb_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, (ts, pil) in enumerate(got["frames"]):
        name = _thumb_name(str(path), f"#kf{i}")
        thumb = pil.copy()
        thumb.thumbnail(THUMB_SIZE, Image.LANCZOS)  # pylint: disable=no-member
        thumb.save(thumb_dir / name, "JPEG", quality=82)
        frames.append((ts, name, pil))
    return {"info": got["info"], "frames": frames, "error": keyframes.trouble(got)}


def extract_keyframes(
    path: str | Path,
    thumb_dir: Path,
    *,
    count: int = 8,
) -> list[tuple[float, str, Image.Image]]:
    """Grab up to ``count`` evenly spaced frames; return (ts, filename, pil)."""
    from . import keyframes

    thumb_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(path))
    out: list[tuple[float, str, Image.Image]] = []
    try:
        if not cap.isOpened():
            return out
        # FFmpeg reads the turn but not the mirroring; other readers have their own ways
        flip = keyframes.mirror(path) if cap.getBackendName() == "FFMPEG" else None
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        if fps <= 0:
            return out
        counted = total <= 0
        if counted:
            # No usable frame count: an .flv cut off partway with no duration in its
            # header gives a negative one, although its frames decode. Count them.
            total = _count_frames(path)
            if total <= 0:
                return out
        picks = list(dict.fromkeys(
            np.linspace(0, total - 1, num=min(count, int(total)), dtype=int).tolist()))

        def keep(i: int, fno: int, frame) -> None:
            pil = _frame_to_pil(frame)
            if flip is not None:
                pil = pil.transpose(flip)
            name = _thumb_name(str(path), f"#kf{i}")
            thumb = pil.copy()
            thumb.thumbnail(THUMB_SIZE, Image.LANCZOS)
            thumb.save(thumb_dir / name, "JPEG", quality=82)
            out.append((fno / fps, name, pil))

        # with no length to go by, a seek is not relied on: read in order below
        for i, fno in enumerate([] if counted else picks):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fno))
            ok, frame = cap.read()
            if ok:
                keep(i, fno, frame)
        if out:
            return out
        # Seeking by frame number read nothing, or was not tried. OpenCV cannot seek
        # in a stream with no index, an MPEG transport stream (.ts, and every HLS
        # segment) among them, although reading it in order works. Read it in order,
        # once, and keep the frames that were asked for.
        cap.release()
        cap = cv2.VideoCapture(str(path))  # pylint: disable=no-member
        wanted = {fno: i for i, fno in enumerate(picks)}
        fno = 0
        while wanted and fno <= picks[-1]:
            ok, frame = cap.read()
            if not ok:
                break
            if fno in wanted:
                keep(wanted.pop(fno), fno, frame)
            fno += 1
        return out
    finally:
        cap.release()
