"""The NOT HEARD line on Linux names Linux's places, never macOS's System Settings.

Found live on WSL (2026-12-11): `ears services install --listen` told a Linux user to
open System Settings > Privacy & Security > Microphone.
"""

from __future__ import annotations

from ears import mic_check as mc


def test_not_heard_on_linux_points_at_pactl_and_the_capture_log(monkeypatch):
    monkeypatch.setenv("EARS_AUDIO_OS", "Linux")
    got = mc.line(mc.Verdict(kind=mc.NOTHING), 60, app_label="python3.14")
    assert "System Settings" not in got
    assert "pactl" in got and "ears-keeper-capture.log" in got and mc.REMEDY in got


def test_not_heard_on_a_mac_is_unchanged(monkeypatch):
    monkeypatch.setenv("EARS_AUDIO_OS", "Darwin")
    got = mc.line(mc.Verdict(kind=mc.NOTHING), 60, app_label="python3.14")
    assert got == mc.fail(mc.NOT_HEARD_LINE.format(bound=mc.secs(60), why=mc.WHY[mc.NOTHING],
                                                   app="python3.14"))
