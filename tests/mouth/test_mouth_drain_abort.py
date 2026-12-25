"""The stop after a played line is bounded: a device whose stop hangs (CoreAudio
waiting on its own lock, an overloaded host) never holds the player there.
No PortAudio here: a fake stream whose abort() blocks until released.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from mouth import output
from test_mouth import PullingSd

RATE = 24000


class HangingStopSd(PullingSd):
    """A PullingSd whose stream's abort() blocks until ``release`` is set."""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()
        self.abort_entered = threading.Event()

    def OutputStream(self, **kw):
        s = super().OutputStream(**kw)
        fake, plain = self, s.abort

        def abort():
            fake.abort_entered.set()
            fake.release.wait(30)
            plain()

        s.abort = abort
        return s


@pytest.fixture
def hanging(monkeypatch):
    sd = HangingStopSd()
    monkeypatch.setattr(output, "_sd", lambda: sd)
    monkeypatch.setattr(output.DeviceOut, "abort_wait_s", 0.2, raising=False)
    yield sd
    sd.release.set()


def test_a_hanging_stop_never_holds_the_drain(hanging, capsys):
    out = output.DeviceOut("MacBook Pro Speakers", RATE)
    out.write(np.zeros(2400, dtype=np.float32))
    t0 = time.monotonic()
    out.drain()
    took = time.monotonic() - t0
    assert hanging.abort_entered.is_set()
    assert took < 2.0, f"drain waited {took:.2f}s on a hanging stop"
    assert "hung past" in capsys.readouterr().err


def test_a_stop_that_returns_is_waited_for(monkeypatch):
    sd = PullingSd()
    monkeypatch.setattr(output, "_sd", lambda: sd)
    out = output.DeviceOut("MacBook Pro Speakers", RATE)
    out.write(np.zeros(2400, dtype=np.float32))
    out.drain()
    assert sd.streams and not sd.streams[-1].run   # aborted and closed, as before
