"""A runnable stand-in for a console program (``message``), on POSIX and Windows.

On POSIX a two-line shell script. On Windows a real ``.exe``, as uv and pip install a console
script: the launcher in CPython's own bundled pip, a shebang line, and a zipped
``__main__.py``. A ``.cmd`` would not do: what the kit looks for in uv's folders is
``message.exe``."""
from __future__ import annotations

import glob
import io
import os
import shlex
import sys
import zipfile
from pathlib import Path

WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""


def program(path: Path, script: Path | None = None) -> Path:
    """An executable at PATH (``.exe`` added on Windows) that runs SCRIPT on this python with
    its arguments, or with no SCRIPT exits 0. Folders are made. Returns the path made."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        run = f'exec {shlex.quote(sys.executable)} {shlex.quote(str(script))} "$@"' if script else "exit 0"
        path.write_text(f"#!/bin/sh\n{run}\n")
        path.chmod(0o755)
        return path
    path = path if path.suffix.lower() == EXE else path.with_name(path.name + EXE)
    main = (f"import runpy, sys\nsys.argv[0] = {str(script)!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"
            if script else "")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("__main__.py", main)
    path.write_bytes(_launcher() + f'#!"{sys.executable}"\r\n'.encode() + packed.getvalue())
    return path


def _launcher() -> bytes:
    import ensurepip
    wheel = glob.glob(os.path.join(os.path.dirname(ensurepip.__file__), "_bundled", "pip-*.whl"))[0]
    with zipfile.ZipFile(wheel) as z:
        return z.read("pip/_vendor/distlib/t64.exe")


def same(found, *want) -> bool:
    """FOUND, an argv, is WANT; on Windows whatever the case (shutil.which answers ``.EXE``)."""
    return found is not None and [os.path.normcase(x) for x in found] == [os.path.normcase(str(x)) for x in want]
