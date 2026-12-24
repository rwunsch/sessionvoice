"""A line held for the user's turn says how long it waited (hold_wait_s, hold_wait_why) on its
saying/said rows; a line never held carries neither (V280)."""

from __future__ import annotations

from mouth import hold as _hold
from mouth import player


def test_a_held_line_carries_its_wait_and_reason_then_forgets_it(monkeypatch):
    clock = iter([100.0, 103.25, 103.25])
    monkeypatch.setattr(player.time, "time", lambda: next(clock))
    player._HELD_SINCE.clear()
    player._note_held({"utt": "u1"}, _hold._why("wait", "the room is still talking"))
    row = player._common({"utt": "u1"})
    assert row["hold_wait_s"] == 3.25 and row["hold_wait_why"] == "the room is still talking"
    assert player._held({"utt": "u1"}, final=True)["hold_wait_s"] == 3.25
    assert "u1" not in player._HELD_SINCE


def test_the_first_hold_counts_not_the_latest(monkeypatch):
    clock = iter([10.0, 15.0])   # the second note reads no clock: the start is kept
    monkeypatch.setattr(player.time, "time", lambda: next(clock))
    player._HELD_SINCE.clear()
    player._note_held({"utt": "u2"}, "wait")
    player._note_held({"utt": "u2"}, "wait")   # polled again: its start stays 10.0
    assert player._common({"utt": "u2"})["hold_wait_s"] == 5.0


def test_a_line_never_held_has_no_held_fields():
    player._HELD_SINCE.clear()
    assert "hold_wait_s" not in player._common({"utt": "u3"})
