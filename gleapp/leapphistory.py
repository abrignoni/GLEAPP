"""The recent-reports list the LEAPPs share.

iLEAPP, ALEAPP, RLEAPP, VLEAPP and DLEAPP record each finished run in ``history.json``
in one per-user folder, and LAVA lists those runs on its welcome page. Each entry names
the ``.lava`` file LAVA opens. A GLEAPP case is not one, but its LAVA report is, so
``record_report`` adds that report's manifest to the same list.

The format belongs to the five (``leapp_functions/app/history.py``, the same in each;
read at abrignoni/ALEAPP e71ceb54e629b17dcc2c1e23ac82a37c55cb2e3a). What is kept the same
here: the folder, the fields, how a path is spelled (which is how one report is told from
another) and the limit. It is opt-in: nothing is written unless ``history_enabled`` is
true in ``settings.json`` there, which GLEAPP reads and never writes.

One thing is stricter. A ``history.json`` that cannot be read, or does not hold what the
five write, is left exactly as it is and the report is not recorded.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import platform
from pathlib import Path

from . import __version__

SCHEMA_VERSION = 1
RUN_LIMIT = 20                  # the five's default for run_history_limit

_EXTENDED = "\\\\?\\"
_EXTENDED_UNC = "\\\\?\\UNC\\"

logger = logging.getLogger(__name__)


def shared_dir() -> Path:
    """The folder the LEAPPs share. ``$GLEAPP_LEAPP_DIR`` replaces it, for tests."""
    override = os.environ.get("GLEAPP_LEAPP_DIR")
    if override:
        return Path(override)
    home = Path.home()
    system = platform.system()
    if system == "Windows":
        appdata = os.environ.get("APPDATA")
        return (Path(appdata) if appdata else home / "AppData" / "Roaming") / "LEAPP"
    if system == "Darwin":
        return home / "Library" / "Application Support" / "LEAPP"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else home / ".config") / "LEAPP"


def _read(path: Path) -> dict:
    """The object in a JSON file, empty when there is no file. Anything else raises."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} does not hold an object")
    return data


def _write(path: Path, data: dict) -> None:
    """Write beside the file, then move over it, so a reader never sees half a file."""
    temp = path.with_suffix(f".tmp.{os.getpid()}")
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _key(path: str) -> str:
    """A path as the five compare it: no extended-length prefix, normalized."""
    if path.startswith(_EXTENDED_UNC):
        path = "\\\\" + path[len(_EXTENDED_UNC):]
    elif path.startswith(_EXTENDED):
        path = path[len(_EXTENDED):]
    path = os.path.normpath(path)
    return os.path.normcase(path) if platform.system() == "Windows" else path


def _stored(path: str) -> str:
    """A path as the five store it: on a Windows drive, with the extended-length prefix."""
    path = _key(path)
    if platform.system() == "Windows" and path[1:2] == ":":
        return _EXTENDED + path
    return path


def _record(manifest: Path) -> None:
    folder = shared_dir()
    settings = _read(folder / "settings.json")
    if settings.get("history_enabled") is not True or not manifest.is_file():
        return
    history_path = folder / "history.json"
    history = _read(history_path)
    runs = history.get("runs", [])
    if not isinstance(runs, list):
        raise ValueError("history.json: runs is not a list")

    stored = _stored(os.path.abspath(manifest))
    key = _key(stored)

    def same(run) -> bool:
        path = run.get("lava_file_path") if isinstance(run, dict) else None
        return isinstance(path, str) and _key(path) == key

    now = _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z")
    runs = [{"leapp_id": "gleapp", "leapp_version": str(__version__),
             "recorded_at": now, "lava_file_path": stored},
            *(run for run in runs if not same(run))]
    limit = settings.get("run_history_limit", RUN_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        limit = RUN_LIMIT
    history["schema_version"] = SCHEMA_VERSION
    history["runs"] = runs[:limit]
    _write(history_path, history)


def record_report(manifest: str | Path) -> None:
    """Add a finished LAVA report to the shared list, when the list is turned on.

    ``manifest`` is the path ``lava.export_lava`` returned. Never raises: the report is
    already written, and this list is a convenience beside it.
    """
    try:
        _record(Path(manifest))
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-exception-caught
        logger.warning("the report was not added to the LEAPPs' recent reports (%s)",
                       type(exc).__name__)
