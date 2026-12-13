"""A finished LAVA report joins the recent reports the LEAPPs share, only when asked.

The list is another program's file: five LEAPPs write it and LAVA reads it. So these
check what is left alone as much as what is written. Every test has a shared folder of
its own (``GLEAPP_LEAPP_DIR``); none reads or writes the real one.
"""

import json
import re
import time
from pathlib import Path

import pytest
from PIL import Image

from gleapp import __version__, leapphistory
from gleapp.case import Source, open_case
from gleapp.pipeline import ingest_sources, process

# pylint: disable=redefined-outer-name,protected-access


@pytest.fixture
def shared(tmp_path, monkeypatch):
    folder = tmp_path / "LEAPP"
    folder.mkdir()
    monkeypatch.setenv("GLEAPP_LEAPP_DIR", str(folder))
    return folder


def _settings(shared, **values):
    (shared / "settings.json").write_text(json.dumps(values), encoding="utf-8")


def _history(shared):
    return json.loads((shared / "history.json").read_text(encoding="utf-8"))


def _manifest(tmp_path, name="lava"):
    path = tmp_path / name / "_lava_data.lava"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")
    return path


@pytest.mark.parametrize("settings", [None, {}, {"history_enabled": False}])
def test_nothing_is_written_unless_the_history_is_on(shared, tmp_path, settings):
    if settings is not None:
        _settings(shared, **settings)
    before = sorted(p.name for p in shared.iterdir())
    leapphistory.record_report(_manifest(tmp_path))
    assert sorted(p.name for p in shared.iterdir()) == before


def test_an_entry_has_the_fields_the_leapps_write(shared, tmp_path):
    _settings(shared, history_enabled=True)
    manifest = _manifest(tmp_path)
    leapphistory.record_report(manifest)
    history = _history(shared)
    assert history["schema_version"] == 1
    [run] = history["runs"]
    assert list(run) == ["leapp_id", "leapp_version", "recorded_at", "lava_file_path"]
    assert run["leapp_id"] == "gleapp" and run["leapp_version"] == __version__
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z", run["recorded_at"])
    assert Path(run["lava_file_path"]).samefile(manifest)
    assert sorted(p.name for p in shared.iterdir()) == ["history.json", "settings.json"]


def test_what_the_others_wrote_is_kept(shared, tmp_path):
    _settings(shared, history_enabled=True)
    other = {"leapp_id": "ileapp", "lava_file_path": "/r/_lava_data.lava", "later": [1]}
    stored = {"schema_version": 1, "input_paths": ["/a"], "output_paths": ["/b"],
              "input_sets": [{"paths": ["/a", "/c"]}], "unknown": {"x": 1},
              "runs": [other, "not an entry"]}
    (shared / "history.json").write_text(json.dumps(stored), encoding="utf-8")
    leapphistory.record_report(_manifest(tmp_path))
    history = _history(shared)
    assert history.pop("runs")[1:] == stored.pop("runs")
    assert history == stored


def test_a_report_written_again_moves_to_the_top(shared, tmp_path):
    _settings(shared, history_enabled=True)
    first, second = _manifest(tmp_path, "lava"), _manifest(tmp_path, "lava_flags")
    for manifest in (first, second, first.parent / ".." / "lava" / first.name):
        leapphistory.record_report(manifest)
    paths = [Path(r["lava_file_path"]) for r in _history(shared)["runs"]]
    assert len(paths) == 2
    assert paths[0].samefile(first) and paths[1].samefile(second)


@pytest.mark.parametrize("limit, kept", [(2, 2), ("many", 4), (-1, 4)])
def test_the_shared_limit_is_honored(shared, tmp_path, limit, kept):
    _settings(shared, history_enabled=True, run_history_limit=limit)
    for n in range(4):
        leapphistory.record_report(_manifest(tmp_path, f"lava{n}"))
    assert len(_history(shared)["runs"]) == kept


def test_a_report_that_is_not_there_is_not_recorded(shared, tmp_path):
    _settings(shared, history_enabled=True)
    leapphistory.record_report(tmp_path / "gone" / "_lava_data.lava")
    assert not (shared / "history.json").exists()


@pytest.mark.parametrize("content", [b"{ damaged", b"[]", b'{"runs": {}}', b"\xff\xfe"])
def test_a_history_it_cannot_read_is_left_as_it_is(shared, tmp_path, content):
    _settings(shared, history_enabled=True)
    (shared / "history.json").write_bytes(content)
    leapphistory.record_report(_manifest(tmp_path))
    assert (shared / "history.json").read_bytes() == content
    assert sorted(p.name for p in shared.iterdir()) == ["history.json", "settings.json"]


def test_a_failed_write_keeps_the_old_list_and_no_temporary(shared, tmp_path, monkeypatch):
    _settings(shared, history_enabled=True)
    (shared / "history.json").write_text('{"runs": []}', encoding="utf-8")

    def refuse(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr(leapphistory.os, "replace", refuse)
    leapphistory.record_report(_manifest(tmp_path))
    assert (shared / "history.json").read_text(encoding="utf-8") == '{"runs": []}'
    assert sorted(p.name for p in shared.iterdir()) == ["history.json", "settings.json"]


def test_the_shared_folder_is_the_leapps_own(tmp_path, monkeypatch):
    monkeypatch.delenv("GLEAPP_LEAPP_DIR")
    monkeypatch.setattr(leapphistory.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    expected = {"Windows": tmp_path / "Roaming" / "LEAPP",
                "Darwin": tmp_path / "Library" / "Application Support" / "LEAPP",
                "Linux": tmp_path / "xdg" / "LEAPP"}
    for system, folder in expected.items():
        monkeypatch.setattr(leapphistory.platform, "system", lambda s=system: s)
        assert leapphistory.shared_dir() == folder


def test_a_windows_path_is_spelled_as_the_leapps_spell_it(monkeypatch):
    import ntpath  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(leapphistory.platform, "system", lambda: "Windows")
    monkeypatch.setattr(leapphistory.os, "path", ntpath)
    drive = leapphistory._stored("C:/Cases/One/_lava_data.lava")
    share = leapphistory._stored(r"\\nas\Cases\_lava_data.lava")
    assert drive == r"\\?\c:\cases\one\_lava_data.lava"
    assert share == r"\\nas\cases\_lava_data.lava"
    assert leapphistory._key(drive) == r"c:\cases\one\_lava_data.lava"
    assert leapphistory._key(r"\\?\UNC\nas\Cases\_lava_data.lava") == share


# ---- the two places a report is made ---------------------------------------

@pytest.fixture
def case_dir(tmp_path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    Image.new("RGB", (32, 32), "red").save(evidence / "a.jpg")
    with open_case(tmp_path / "case", create=True, examiner="t") as case:
        ingest_sources(case, [Source(name="s", path=str(evidence))])
        process(case, workers=1)
    return tmp_path / "case"


@pytest.mark.parametrize("damaged", [False, True])
def test_the_command_line_records_its_lava_report(shared, case_dir, damaged):
    from gleapp.cli import main  # pylint: disable=import-outside-toplevel
    _settings(shared, history_enabled=True)
    if damaged:
        (shared / "history.json").write_text("{ damaged", encoding="utf-8")
    assert main(["-c", str(case_dir), "report", "--format", "csv"]) == 0
    assert (shared / "history.json").exists() is damaged
    assert main(["-c", str(case_dir), "report", "--format", "lava"]) == 0
    manifest = case_dir / "reports" / "lava" / "_lava_data.lava"
    assert manifest.is_file()
    if not damaged:
        [run] = _history(shared)["runs"]
        assert Path(run["lava_file_path"]).samefile(manifest)


def test_the_gallery_records_its_lava_report(shared, case_dir):
    from gleapp.web.app import create_app  # pylint: disable=import-outside-toplevel
    _settings(shared, history_enabled=True)
    app = create_app(str(case_dir))
    reply = app.test_client().post("/api/report", json={"format": ["lava"]})
    assert reply.status_code == 200, reply.get_data(as_text=True)
    job = app.config["STATE"]["job"]
    deadline = time.time() + 60
    while job["running"]:
        assert time.time() < deadline, "the export job did not finish"
        time.sleep(0.05)
    assert not job["error"]
    [run] = _history(shared)["runs"]
    assert Path(run["lava_file_path"]).samefile(
        case_dir / "reports" / "lava" / "_lava_data.lava")
