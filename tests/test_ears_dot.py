"""The dot on the screen: the ears' ticks, silent (`dot` in ears-sounds.json).

What it says is worked out in keeper/ears_dot.py, driven here with a made-up clock. The
running service is keeper/ears-sounds.py with the fake sounddevice (test_ears_sounds_stream's
Rig) and, for the window, a script that writes down each word it is sent: no window opens and
nothing is compiled.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.test_ears_sounds_stream import SOUNDS, Rig, wait_for

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keeper"))
import ears_dot  # noqa: E402  (keeper/ is not a package)

MIC = {"source": "mic"}
BEAT = {"kind": "event", "event": "heartbeat", **MIC}
SPEECH = {"kind": "event", "event": "vad", "speech": True, **MIC}
DEAF = {"kind": "event", "event": "ears-deaf", **MIC}
START = {"kind": "event", "event": "listen-started", **MIC}
QUIET = {"kind": "event", "event": "vad", "speech": False, **MIC}


def word(*fed, at):
    s = ears_dot.DotState()
    for t, e in fed:
        s.feed(e, t)
    return s.word(at)


@pytest.mark.parametrize("fed, at, want", [
    ([], 0, "off"),
    ([(0, BEAT)], 1, "listening"),
    ([(0, BEAT)], ears_dot.ALIVE_S - 1, "listening"),
    ([(0, BEAT)], ears_dot.ALIVE_S, "off"),                                # the capture died
    ([(0, BEAT), (5, {"kind": "event", "event": "listen-stopped", **MIC})], 5, "off"),
    ([(0, START)], 1, "off"),                                              # a start is no sound yet
    ([(0, START), (15, {**BEAT, "peak": 1})], 16, "off"),
    ([(0, START), (15, BEAT)], 16, "listening"),
    ([(0, START), (2, SPEECH)], 3, "hearing"),
    ([(0, BEAT), (5, START)], 6, "off"),                                   # the old capture's sound is no proof
    ([(0, SPEECH)], 1, "hearing"),
    ([(0, SPEECH), (2, QUIET)], 2, "listening"),
    ([(0, SPEECH), (4, {"kind": "partial", **MIC})], 9, "hearing"),        # a partial renews it
    ([(0, SPEECH)], ears_dot.HEARING_S, "listening"),
    ([(0, SPEECH), (2, {"kind": "turn", **MIC})], 2, "listening"),
    ([(0, {**SPEECH, "source": "call:1"})], 1, "off"),                     # a call is not the room
    ([(0, SPEECH), (1, {"kind": "saying", "utt": "a"})], 2, "speaking"),   # a line wins
    ([(0, BEAT), (1, {"kind": "saying", "utt": "a"}), (2, {"kind": "said", "utt": "a"})], 3, "listening"),
    ([(0, {"kind": "saying", "utt": "a"}), (1, {"kind": "saying", "utt": "b"}),
      (2, {"kind": "said", "utt": "a"})], 3, "speaking"),
    ([(0, BEAT), (15, {**BEAT, "peak": 0}), (30, {**BEAT, "peak": 0}), (45, {**BEAT, "peak": 0})], 46, "off"),
    ([(0, BEAT), (15, {**BEAT, "peak": 1}), (30, {**BEAT, "peak": 1}), (45, {**BEAT, "peak": 1})], 46, "off"),
    ([(0, BEAT), (45, {**BEAT, "peak": None})], 46, "listening"),
    ([(0, {**BEAT, "peak": 7})], 1, "listening"),
    ([(0, BEAT), (1, {**DEAF, "text": "room: model: x"}), (2, BEAT)], 3, "off"),
    ([(0, BEAT), (1, {**DEAF, "text": "room: model: x"}),
      (2, {**DEAF, "event": "ears-hearing", "text": "room: hearing again"})], 3, "listening"),
    ([(0, BEAT), (1, {**DEAF, "text": "speakers: cover: 20"})], 2, "listening"),
    ([(0, SPEECH), (1, {"kind": "saying", "utt": "a", "lane": "file"})], 2, "hearing"),    # a song
    ([(0, {"kind": "saying", "utt": "a"})], ears_dot.SPEAKING_S, "off"),   # its `said` never came
])
def test_the_word(fed, at, want):
    assert word(*fed, at=at) == want


@pytest.fixture
def dot_rig(tmp_path):
    """ears-sounds running, with a window that only writes down what it is told."""
    told = tmp_path / "told"
    fake = tmp_path / "fake-dot"
    fake.write_text(f"#!{sys.executable}\nimport sys\nout = open({str(told)!r}, 'a')\n"
                    "print('up', file=out, flush=True)\n"
                    "for line in sys.stdin:\n    print(line.strip(), file=out, flush=True)\n"
                    "print('eof', file=out, flush=True)\n")
    fake.chmod(0o755)
    made = []

    def go(settings, exe=fake):
        r = Rig(tmp_path, settings=settings, env={"EARS_DOT_BIN": str(exe), "HOME": str(tmp_path)})
        made.append(r)
        r.told = lambda: told.read_text().split() if told.exists() else []
        r.write = lambda e: r.log.open("a").write(json.dumps(e) + "\n")
        return r.start()

    yield go
    for r in made:
        if r.p.poll() is None:
            r.stop()


def test_off_by_default_nothing_starts(dot_rig):
    r = dot_rig({"sounds": SOUNDS})
    r.feed("turn")                      # the loop has been round
    assert r.told() == []
    assert "dot" not in json.loads((ROOT / "keeper/defaults/ears-sounds.json").read_text())


def test_it_follows_the_log_with_every_sound_off(dot_rig):
    r = dot_rig({"dot": True, "allow": False, "sounds": {}})
    assert wait_for(lambda: r.told() == ["up", "off"]), r.stdout()
    for e, w in ((BEAT, "listening"), (SPEECH, "hearing"), ({"kind": "saying", "utt": "a"}, "speaking"),
                 ({"kind": "said", "utt": "a"}, "hearing"), (QUIET, "listening")):
        r.write(e)
        assert wait_for(lambda w=w: r.told()[-1] == w), (w, r.told())
    assert r.records() == [] and r.sd() == []       # not one sound
    assert r.stop() == 0


def test_a_killed_service_takes_the_window_with_it(dot_rig):
    r = dot_rig({"dot": True, "sounds": {}})
    assert wait_for(lambda: r.told() == ["up", "off"])
    r.p.kill()                          # no close() runs: the pipe ends, and that is enough
    r.p.wait()
    r.out.close()
    assert wait_for(lambda: r.told()[-1] == "eof")


def test_a_start_reads_the_state_from_the_log(tmp_path):
    log = tmp_path / "heard.jsonl"
    now = datetime.now().astimezone()
    old, new = ({**BEAT, "ts": (now - timedelta(seconds=s)).isoformat()} for s in (300, 5))
    s = ears_dot.DotState()
    s.catch_up(tmp_path / "none", 1000.0)
    log.write_text('alf a line"}\n' + json.dumps(old) + "\n")
    s.catch_up(log, 1000.0)
    assert s.word(1000.0) == "off"
    log.write_text(json.dumps(new) + "\n")
    s.catch_up(log, 1000.0)
    assert s.word(1000.0) == "listening"
    assert s.word(995.0 + ears_dot.ALIVE_S) == "off"      # at its own time, not the start's


def test_a_window_that_was_steady_is_no_failure(tmp_path, monkeypatch):
    exe = tmp_path / "w"
    _script(exe, "read -r w\n")         # takes one word, then exits
    monkeypatch.setenv("EARS_DOT_BIN", str(exe))
    monkeypatch.setattr(ears_dot, "STEADY_S", 0.0)
    said = []
    d = ears_dot.Dot(lambda: tmp_path, log=lambda m, **_: said.append(m))
    ups = ears_dot.MAX_FAILS + 2
    try:
        assert wait_for(lambda: d.tick(True) or sum(": up" in s for s in said) >= ups), said
    finally:
        d.close()


def test_the_switch_is_live(dot_rig):
    r = dot_rig({"sounds": SOUNDS})
    r.set({"dot": True, "sounds": SOUNDS})
    assert wait_for(lambda: r.told()[:1] == ["up"])
    pid = int(r.stdout().split("dot: up, pid ")[1].split()[0])
    r.set({"dot": False, "sounds": SOUNDS})

    def gone():
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False
    assert wait_for(gone)
    r.feed("turn")                      # and the sounds play on


def test_a_window_that_dies_never_costs_a_sound(dot_rig, tmp_path):
    bad = tmp_path / "bad-dot"
    bad.write_text("#!/bin/sh\nexit 3\n")
    bad.chmod(0o755)
    r = dot_rig({"dot": True, "sounds": SOUNDS}, exe=bad)
    assert wait_for(lambda: "no dot until" in r.stdout()), r.stdout()
    r.feed("turn", n=2)
    assert r.stdout().count("dot: up") == ears_dot.MAX_FAILS     # it gave up; no restart loop


def _built_dot(tmp_path, monkeypatch, path_dir):
    monkeypatch.delenv("EARS_DOT_BIN", raising=False)
    monkeypatch.setenv("PATH", str(path_dir))
    monkeypatch.setattr(ears_dot.sys, "platform", "darwin")     # the one system that builds it
    said = []
    d = ears_dot.Dot(lambda: tmp_path / "state", log=lambda m, **_: said.append(m))
    return d, said


def _script(p, body):
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)


def test_no_command_line_tools_no_compiler_run(tmp_path, monkeypatch):
    _script(tmp_path / "xcode-select", "exit 2\n")
    _script(tmp_path / "swiftc", f": > {tmp_path}/ran\n")     # the stub that opens a dialog
    d, said = _built_dot(tmp_path, monkeypatch, tmp_path)
    for _ in range(3):
        d.tick(True)
    assert len(said) == 1 and "Command Line Tools" in said[0]
    assert not (tmp_path / "ran").exists()


def test_built_once_then_run(tmp_path, monkeypatch):
    _script(tmp_path / "xcode-select", f"echo {tmp_path}\n")
    _script(tmp_path / "window", "while read -r w; do :; done\n")
    # swiftc -O -swift-version 5 -o OUT SRC
    _script(tmp_path / "swiftc", f"echo x >> {tmp_path}/builds\n"
            f"/bin/cp {tmp_path}/window \"$5\"\n/bin/chmod 755 \"$5\"\n")
    d, said = _built_dot(tmp_path, monkeypatch, tmp_path)
    try:
        assert wait_for(lambda: d.tick(True) or d._child is not None), said
        d.tick(False)
        assert d._child is None
        assert wait_for(lambda: d.tick(True) or d._child is not None), said
    finally:
        d.close()
    assert (tmp_path / "builds").read_text() == "x\n"


def test_a_failed_build_is_said_once(tmp_path, monkeypatch):
    _script(tmp_path / "xcode-select", f"echo {tmp_path}\n")
    _script(tmp_path / "swiftc", "exit 1\n")
    d, said = _built_dot(tmp_path, monkeypatch, tmp_path)
    assert wait_for(lambda: d.tick(True) or any("build failed" in s for s in said)), said
    for _ in range(3):
        d.tick(True)
    assert len(said) == 2                                      # building, failed


def _told(monkeypatch, tmp_path, *, system="linux", wsl=False, shell=None):
    """(the window's command, what the log says) on SYSTEM."""
    monkeypatch.delenv("EARS_DOT_BIN", raising=False)
    monkeypatch.setattr(ears_dot.sys, "platform", system)
    monkeypatch.setattr(ears_dot, "_wsl", lambda: wsl)
    monkeypatch.setattr(ears_dot, "_powershell", lambda: shell)
    monkeypatch.setattr(ears_dot, "_windows_path", lambda p: f"W:{p.name}")
    said = []
    d = ears_dot.Dot(lambda: tmp_path, log=lambda m, **_: said.append(m))
    return d._window(tmp_path, tmp_path / "ears-dot.position"), said


@pytest.mark.parametrize("system, wsl", [("win32", False), ("linux", True)])
def test_windows_and_wsl_run_the_powershell_window(monkeypatch, tmp_path, system, wsl):
    cmd, said = _told(monkeypatch, tmp_path, system=system, wsl=wsl, shell="ps.exe")
    assert cmd[0] == "ps.exe" and "-STA" in cmd
    assert cmd[-3:] == ["-File", "W:ears-dot.ps1", "W:ears-dot.position"]
    assert said == [] and ears_dot.PS1.is_file()


@pytest.mark.parametrize("wsl, why", [(True, "powershell.exe"), (False, "no window for this system")])
def test_no_window_is_one_log_line(monkeypatch, tmp_path, wsl, why):
    cmd, said = _told(monkeypatch, tmp_path, wsl=wsl)
    assert cmd is None and len(said) == 1 and why in said[0]


def test_both_windows_know_every_word():
    for src in (ears_dot.SRC, ears_dot.PS1):
        text = src.read_text(encoding="utf-8")
        assert all(w in text for w in ("off", "listening", "hearing", "speaking")), src.name
