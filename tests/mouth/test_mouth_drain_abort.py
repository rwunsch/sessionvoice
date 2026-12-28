"""The stop after a played line is bounded: a device whose stop hangs (CoreAudio
waiting on its own lock, an overloaded host) never holds the player there.
No PortAudio here: a fake stream whose abort() blocks until released.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest
from test_mouth import PullingSd, kind, say

from mouth import output, player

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


# -- a stop left hanging: the player restarts before the next line ------------
#
# 2026-12-25 and 2026-12-28: the stop hung, the drain went on (above), and the
# next line's open then waited on the same CoreAudio lock until the watchdog
# killed the player; the line it had taken was lost.

@pytest.fixture
def clean_stuck(monkeypatch):
    monkeypatch.setattr(output, "_stuck_stops", [])
    yield output._stuck_stops


def test_a_hanging_stop_is_remembered_until_it_ends(hanging, clean_stuck):
    out = output.DeviceOut("MacBook Pro Speakers", RATE)
    out.write(np.zeros(2400, dtype=np.float32))
    out.drain()
    assert output.stop_stuck() is True
    hanging.release.set()
    assert output.stop_stuck(grace_s=5.0) is False   # it ended within the grace
    assert clean_stuck == []


def test_a_stop_that_returns_leaves_nothing_stuck(monkeypatch, clean_stuck):
    sd = PullingSd()
    monkeypatch.setattr(output, "_sd", lambda: sd)
    out = output.DeviceOut("MacBook Pro Speakers", RATE)
    out.write(np.zeros(2400, dtype=np.float32))
    out.drain()
    assert output.stop_stuck() is False


def test_the_player_restarts_before_taking_the_next_line(tmp_path, monkeypatch, capsys):
    d, logs = tmp_path / "mouth", tmp_path / "logs"
    monkeypatch.setenv("MOUTH_DIR", str(d))
    monkeypatch.setenv("MOUTH_LOG_DIR", str(logs))
    monkeypatch.setenv("MOUTH_RESUME_S", "0")
    exits = []
    monkeypatch.setattr(output, "stop_stuck", lambda grace_s=0.0: True)
    monkeypatch.setattr(player, "_exit_for_restart", lambda: exits.append(1))
    utt = say("the next line")["utt"]
    rc = player.serve(d=d, idle_exit_s=0.3)
    assert (rc, exits) == (player.STUCK_EXIT, [1])
    assert "restarts before the next line" in capsys.readouterr().err
    assert utt not in kind(logs, "said")        # not played, not lost
    assert [x.get("utt") for x in player._box.Queue(d).lines()] == [utt]   # still queued
    assert not (d / "player.pid").exists()      # the lock let go for the next player
