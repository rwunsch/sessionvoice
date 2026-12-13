"""Close a socket another thread is blocked on, so that thread returns on every OS.

``socket.close()`` from one thread wakes an ``accept()`` or ``recv()`` blocked in another on
macOS (it raises there) but NOT on Linux, where the blocked call sleeps on until a peer
arrives: the fake servers' ``_serve`` / ``_accept`` threads then ran on past their test, and
the thread fence (tests/conftest.py) failed each at teardown after 60 s. ``shutdown`` wakes
the blocked call on both.
"""
from __future__ import annotations

import socket


def wake_and_close(sock: socket.socket) -> None:
    """Shut SOCK down (waking any thread blocked in accept/recv on it), then close it."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass                      # never connected, or the peer is gone: close is all that is left
    sock.close()
