"""How GLEAPP starts its isolated worker processes.

Decoding a video, decoding a GPU texture and reading a Windows.edb each run in a
short-lived child process, so a native crash or an endless loop costs one file
rather than the run (``_vidworker``, ``_texworker`` and ``_edbworker``). A frozen
build starts its own executable again with a flag that
``packaging/entrypoint.py`` dispatches. A source run starts the same Python with
a one-line bootstrap that imports the worker from the ``gleapp`` package this
process is running and calls its ``main``, as the frozen entry point does.

The bootstrap replaced ``python -m gleapp._vidworker`` and its two siblings,
because ``-m`` looks for the package in the current directory first. In a
source run started from anywhere but the checkout root, the child could not
import ``gleapp``, so every video, GPU texture and Windows.edb read failed.
Started from a directory holding another ``gleapp`` package, the child ran that
package's worker instead.
"""

from __future__ import annotations

import ctypes
import faulthandler
import os
import signal
import sys

# The directory that holds this ``gleapp`` package: the checkout root in a
# source run, site-packages for an installed copy.
_PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Run as ``python -c``, with that directory and the worker's module name ahead
# of the worker's own arguments. ``-c`` puts the current directory ('') first on
# sys.path. The bootstrap takes it off and puts the package's directory first
# unless it is already on the path, so the child resolves ``gleapp`` and its
# dependencies the way ``python gleapp.py`` does, never from wherever the
# examiner happened to start GLEAPP.
_BOOTSTRAP = (
    "import importlib, sys; root, name = sys.argv[1:3]; "
    "sys.path[:1] == [''] and sys.path.pop(0); "
    "root in sys.path or sys.path.insert(0, root); "
    "importlib.import_module('gleapp.workers').end_quietly(); "
    "sys.exit(importlib.import_module(name).main(sys.argv[3:]))"
)


def worker_command(name: str) -> list[str]:
    """The command that starts worker ``name`` ("vidworker", "texworker" or
    "edbworker"). The caller appends the worker's own arguments."""
    if getattr(sys, "frozen", False):
        return [sys.executable, f"--{name}"]
    return [sys.executable, "-c", _BOOTSTRAP, _PACKAGE_PARENT, f"gleapp._{name}"]


def end_quietly(signals=(signal.SIGABRT, signal.SIGSEGV, signal.SIGFPE, signal.SIGILL,
                         getattr(signal, "SIGBUS", signal.SIGABRT))) -> None:
    """Called by a worker at its start, never by GLEAPP itself: when a decoder crashes it,
    macOS shows no "quit unexpectedly" window.

    macOS shows one for every program that a signal ends, and a file that crashes its
    worker crashes one worker for each group it is tried in. So the C library's own
    ``_exit`` answers those signals: the worker ends at once with the number of the signal
    as its exit code, which its caller takes for the crash it is. ``faulthandler`` comes
    first and writes where it happened to the worker's error output, since macOS writes no
    crash report then either.
    """
    if sys.platform != "darwin":
        return
    libc = ctypes.CDLL(None)
    libc.signal.argtypes = [ctypes.c_int, ctypes.c_void_p]
    libc.signal.restype = ctypes.c_void_p
    for number in signals:
        libc.signal(number, ctypes.cast(libc._exit, ctypes.c_void_p))  # pylint: disable=protected-access
    faulthandler.enable(2)          # its error output, open or not in Python
