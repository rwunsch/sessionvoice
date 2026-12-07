"""heard.py's lock and sessionplatform.locks exclude each other on every OS.

heard.py is copied standalone into guests, so it cannot import sessionplatform
and carries the Windows lock inline (fcntl on POSIX). Both must take the same
lock, or a guest and the package could both write the heard log at once.
"""
import os
import subprocess
import sys
import textwrap

from ears import heard
from sessionplatform import locks

_CHILD = textwrap.dedent(
    """
    import os, sys
    from sessionplatform import locks
    fd = os.open(sys.argv[1], os.O_RDWR)
    try:
        locks.flock(fd, locks.LOCK_EX | locks.LOCK_NB)
    except BlockingIOError:
        sys.exit(11)
    sys.exit(0)
    """
)


def test_heard_holds_the_lock_sessionplatform_takes(tmp_path):
    path = tmp_path / "heard.lock"
    path.write_bytes(b"")
    fd = os.open(path, os.O_RDWR)
    try:
        heard.fcntl.flock(fd, heard.fcntl.LOCK_EX)
        rc = subprocess.run([sys.executable, "-c", _CHILD, str(path)], timeout=30).returncode
        assert rc == 11
        heard.fcntl.flock(fd, heard.fcntl.LOCK_UN)
        rc = subprocess.run([sys.executable, "-c", _CHILD, str(path)], timeout=30).returncode
        assert rc == 0
    finally:
        os.close(fd)

