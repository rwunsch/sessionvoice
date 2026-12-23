"""The mouth's directory: ``$MOUTH_DIR``, else ``<sessionvoice home>/mouth``."""

from __future__ import annotations

import os
import time
from pathlib import Path

from ears import envnames
from ears.home import sessionvoice_home

WINDOWS = os.name == "nt"
#: What an ``os.open`` of a file another process may have put there adds: never through a
#: symlink, and (OPEN_SAFE) never waiting on a FIFO. Windows has neither flag.
OPEN_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
OPEN_SAFE = OPEN_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
#: What an ``os.open`` adds when ``os.write`` or ``os.read`` follows: the bytes as they are.
#: Windows otherwise writes each 0x0A as two bytes (a random key was 33 long once in nine).
OPEN_BINARY = getattr(os, "O_BINARY", 0)


def default_mouth_dir() -> Path:
    """``<sessionvoice home>/mouth`` (``ears.home``): the live mouth's, whatever $MOUTH_DIR says."""
    return sessionvoice_home() / "mouth"


def mouth_dir() -> Path:
    env = envnames.get("MOUTH_DIR")
    if env:
        return Path(env).expanduser()
    return default_mouth_dir()


#: How long a Windows rename waits for whoever has the file open.
SWAP_WAIT_S = 1.0


def swap(tmp: Path, dest: Path) -> None:
    """TMP becomes DEST, over whatever is there: POSIX's rename, on Windows too. There a
    rename is refused while any process has either file open (a reader of playing.json, the
    verifier on a mail), so it is tried again for up to SWAP_WAIT_S. A TMP that is gone
    raises FileNotFoundError at once."""
    end = time.monotonic() + SWAP_WAIT_S
    while True:
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if not WINDOWS or time.monotonic() >= end:
                raise
        time.sleep(0.01)
