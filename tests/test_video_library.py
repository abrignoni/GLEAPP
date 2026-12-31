"""What packaging/video_library/check_download.py accepts in a finished download."""
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "video_library"))
sys.path.insert(0, str(ROOT / "tools"))
import check_download                                        # noqa: E402  pylint: disable=wrong-import-position
import install                                               # noqa: E402  pylint: disable=wrong-import-position
import library                                               # noqa: E402  pylint: disable=wrong-import-position
import make_notices                                          # noqa: E402  pylint: disable=wrong-import-position

OURS = b"\x7fELF" + check_download.CODECS + b" ours"


@pytest.fixture(name="download")
def _download(tmp_path, monkeypatch):
    pin = ("url", "name", "theirs", hashlib.sha256(OURS).hexdigest())
    monkeypatch.setattr(install, "kind", lambda: "linux-x64")
    monkeypatch.setattr(install, "pins", lambda: {"linux-x64": pin})
    monkeypatch.setattr(check_download.sys, "platform", "linux")
    (tmp_path / "libavcodec-1.so").write_bytes(OURS)
    (tmp_path / "libavformat-1.so").write_bytes(b"hevc_mp4toannexb")
    (tmp_path / "NOTICES.txt").write_bytes(b"H.265")
    return tmp_path


def test_our_library_and_the_files_that_only_name_hevc_pass(download):
    assert check_download.check(download) == []


@pytest.mark.parametrize("name, content, said", [
    ("sub/libavcodec-1.so", check_download.CODECS, "is not the library files.txt names"),
    ("libother.so", b"an H265 decoder", "names HEVC and is not known"),
])
def test_another_library_does_not(download, name, content, said):
    (download / name).parent.mkdir(exist_ok=True)
    (download / name).write_bytes(content)
    wrong = check_download.check(download)
    assert len(wrong) == 1 and said in wrong[0]


def test_a_download_without_the_library_does_not(download):
    (download / "libavcodec-1.so").unlink()
    assert check_download.check(download) == ["no video library was found"]


def test_the_notices_name_our_library_only_where_it_is(monkeypatch):
    monkeypatch.setattr(make_notices.md, "distributions", lambda: [])
    said = [make_notices.build_notices(root=ROOT, our_ffmpeg=x)[0] for x in (False, True)]
    assert [make_notices.FFMPEG_NOTE in x for x in said] == [False, True]


def test_every_line_of_files_txt_is_complete():
    pins = install.pins()
    assert set(pins) == {"windows-x64", "linux-x64", "macos-arm64", "macos-x64"}
    for kind, (url, name, theirs, ours) in pins.items():
        assert url.startswith("https://github.com/abrignoni/gleapp-video-library/releases/download/")
        assert name.startswith(kind) and theirs and len(ours) == 64, kind


@pytest.mark.parametrize("code, out, err, there", [
    (0, "True", "", True),
    (0, "False", "Could not find decoder for codec_id=27", False),
    (3221225477, "", "Could not open codec aac_fixed, error: -22", True),
    (3221225477, "", "", None),
    (1, "", "No module named cv2", None)])
def test_a_crash_is_no_answer_unless_opencv_said_something_first(monkeypatch, code, out, err, there):
    # pylint: disable=protected-access
    monkeypatch.setattr(library.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, code, out, err))
    if there is None:
        with pytest.raises(SystemExit, match="gave no answer"):
            library._ask_opencv("x")
    else:
        assert library._ask_opencv("x") is there


def test_windows_refuses_a_file_it_cannot_ask(monkeypatch):
    monkeypatch.setattr(library.sys, "platform", "win32")
    monkeypatch.setattr(library, "_ask_opencv", lambda name: name == "h264")
    assert library.wrong_in() == []
    with pytest.raises(SystemExit, match="other.dll was not asked"):
        library.main("hevc", "other.dll")


@pytest.mark.parametrize("code", [0, 1])
def test_a_library_that_is_ours_already_is_asked_again(monkeypatch, tmp_path, code):
    place = tmp_path / "library"
    place.write_bytes(OURS)
    asked = []

    def run(command, **_):
        asked.append(command[-1])
        return subprocess.CompletedProcess(command, code if asked[-1] == "hevc" else 0, f"{place}\n")
    monkeypatch.setattr(install.subprocess, "run", run)
    monkeypatch.setattr(install, "kind", lambda: "x")
    monkeypatch.setattr(install, "pins", lambda: {"x": ("", "", "", hashlib.sha256(OURS).hexdigest())})
    assert install.main() == code and asked == ["where", "hevc"]
