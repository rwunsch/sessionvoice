"""ears_dot: the on-screen dot, a silent companion to ears-sounds' ticks.

ears-sounds.py imports this from beside itself and feeds it the heard log it already follows.
`dot` in ears-sounds.json shows it; off (the default) starts nothing. It says one of four things:

    off        grey             no sound reaches the ears: no heartbeat for ALIVE_S, only
                                zeros from the mic, or the keeper says the room is DEAF
    listening  small dim green  the capture is alive
    hearing    blinking green   speech now (the VAD, or a partial)
    speaking   blue             the mouth is saying a line

The state is worked out here, where the tests reach it. The window is ears-dot.swift: it draws
the word it last read on stdin and quits at end of file, so it never outlives ears-sounds.
It is built once with swiftc, as the keeper builds input-watch. With no Command Line Tools
there is no dot, one line in the log says so, and the sounds play on.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

ALIVE_S = 40.0      # a heartbeat comes every 15 s: two missed, and the ears are not listening
HEARING_S = 6.0     # a partial comes about every 2 s while someone talks
SPEAKING_S = 120.0  # a player that died mid-line never writes its `said`
MAX_FAILS = 3       # in a row, then no dot until it is switched off and on
STEADY_S = 60.0     # a window up this long is no failure, whatever ends it
SRC = Path(__file__).resolve().parent / "ears-dot.swift"


class DotState:
    """The heard log's lines in, one of the four words out. Times are the caller's clock."""

    def __init__(self) -> None:
        self.alive: float | None = None
        self.heard: float | None = None
        self.deaf = False                   # the keeper's word on the room
        self.lines: dict[str, float] = {}   # utt -> when it started

    def feed(self, e: dict, now: float) -> None:
        kind, event = e.get("kind"), e.get("event")
        if kind == "saying":
            if e.get("lane") != "file":     # a song is not speech
                self.lines[str(e.get("utt"))] = now
        elif kind == "said":
            self.lines.pop(str(e.get("utt")), None)
        elif e.get("source") != "mic":      # a call's ears say nothing about this Mac's mic
            return
        elif kind == "event" and event == "listen-stopped":
            self.alive = self.heard = None
        elif kind == "event" and event in ("ears-deaf", "ears-hearing"):
            if str(e.get("text")).startswith("room:"):   # `speakers:` is who spoke, not whether
                self.deaf = event == "ears-deaf"
        elif kind == "event" and event == "heartbeat":
            if e.get("peak") != 0:          # all zeros: a muted mic, or one not allowed
                self.alive = now
        elif kind == "event" and event == "listen-started":
            self.alive = now
        elif kind == "event" and event == "vad":
            self.alive, self.heard = now, now if e.get("speech") else None
        elif kind == "partial":
            self.alive = self.heard = now
            self.deaf = False
        elif kind == "turn":
            self.alive, self.heard = now, None
            self.deaf = False

    def catch_up(self, log: Path, now: float) -> None:
        """Feed the end of LOG at its own times: the state at a start, not grey until the next beat."""
        try:
            with open(log, "rb") as f:
                f.seek(max(0, log.stat().st_size - 65536))
                rows = f.read().splitlines()
        except OSError:
            return
        wall = time.time()
        for row in rows:
            try:
                e = json.loads(row)
                age = wall - datetime.fromisoformat(e["ts"]).timestamp()
            except (ValueError, KeyError, TypeError):   # the first may be half a line
                continue
            self.feed(e, now - max(0.0, age))

    def word(self, now: float) -> str:
        self.lines = {u: t for u, t in self.lines.items() if now - t < SPEAKING_S}
        if self.lines:
            return "speaking"
        if self.deaf or self.alive is None or now - self.alive >= ALIVE_S:
            return "off"
        if self.heard is not None and now - self.heard < HEARING_S:
            return "hearing"
        return "listening"


def _tools_here() -> bool:
    """The Command Line Tools, asked without swiftc: with none, the stub opens an install dialog."""
    try:
        r = subprocess.run(["xcode-select", "-p"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip()) and Path(r.stdout.strip()).is_dir()


class Dot:
    """The window's process: built, started, told each new state, stopped. Never raises: a
    dot that fails must not cost a sound."""

    def __init__(self, folder, log=print) -> None:
        self._folder = folder               # () -> Path, asked only once the dot is switched on
        self._log = log
        self.state = DotState()
        self._child: subprocess.Popen | None = None
        self._build: subprocess.Popen | None = None
        self._sent: str | None = None
        self._since = 0.0
        self._fails = 0

    def tick(self, on: bool) -> None:
        """Call often: starts or stops the window as `on` says, and sends a changed state."""
        try:
            if not on:
                self.close()
                self._fails = 0
            elif self._up():
                word = self.state.word(time.monotonic())
                if word != self._sent:
                    self._child.stdin.write(word + "\n")
                    self._child.stdin.flush()
                    self._sent = word
        except (OSError, ValueError, subprocess.SubprocessError) as x:
            self._failed(f"{type(x).__name__}: {x}")

    def close(self) -> None:
        for p in (self._child, self._build):
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        if self._child is not None:
            try:
                self._child.stdin.close()
            except OSError:
                pass
        self._child = self._build = self._sent = None

    def _failed(self, why: str) -> None:
        self.close()
        self._fails += 1
        end = "; no dot until it is switched off and on" if self._fails >= MAX_FAILS else ""
        self._log(f"ears-sounds: dot: {why}{end}", flush=True)

    def _up(self) -> bool:
        if self._child is not None:
            if time.monotonic() - self._since >= STEADY_S:
                self._fails = 0
            if self._child.poll() is None:
                return True
            self._failed(f"the window exited {self._child.returncode}")
        if self._fails >= MAX_FAILS:
            return False
        given = os.environ.get("EARS_DOT_BIN")
        folder = Path(self._folder())
        exe = Path(given) if given else folder / "ears-dot"
        if not given and not self._built(exe):
            return False
        self._child = subprocess.Popen([str(exe), str(folder / "ears-dot.position")],
                                       stdin=subprocess.PIPE, text=True)
        self._since = time.monotonic()
        self._log(f"ears-sounds: dot: up, pid {self._child.pid}", flush=True)
        return True

    def _built(self, exe: Path) -> bool:
        """True once EXE is current. The build runs beside the loop, so no sound waits for it."""
        new = exe.with_name(exe.name + ".new")
        if self._build is not None:
            code = self._build.poll()
            if code is None:
                return False
            self._build = None
            if code:
                self._fails = MAX_FAILS
                self._failed("the build failed")
                return False
            os.replace(new, exe)
            return True
        if exe.exists() and exe.stat().st_mtime >= SRC.stat().st_mtime:
            return True
        if not _tools_here():
            self._fails = MAX_FAILS
            self._failed("it needs the Command Line Tools (xcode-select --install)")
            return False
        exe.parent.mkdir(parents=True, exist_ok=True)
        self._log(f"ears-sounds: dot: building {exe}", flush=True)
        self._build = subprocess.Popen(["swiftc", "-O", "-swift-version", "5", "-o", str(new), str(SRC)],
                                       stdin=subprocess.DEVNULL)
        return False
