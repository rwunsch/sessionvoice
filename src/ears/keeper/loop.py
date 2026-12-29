"""The ears keeper: keeps the room's capture on the right microphone, and says when it is deaf.

The Python form of ``keeper/ears-keeper.sh``, for Windows, where there is no bash. macOS and Linux
still run the shell keeper. Not here, because only a Mac has them: the shut-lid hold, call-tap's
far-end ear, moving the output off a virtual cable, and the input-watch binary. The reasons behind
each rule are told at length in the shell keeper; the names here are the same.

Each second (:meth:`Keeper.tick`):

1. read the audio devices, and write them to the audio devices file for the other programs;
2. ``listen: false`` in ears.json stops every ear; true starts them again;
3. read what the captures wrote: a late, deaf or wedged capture is reported, and restarted;
4. while a call is live the room's mic is off (nobody at the computer can speak into the log);
5. the capture runs on the default input, or on the one that ears.json or the command line names,
   once that input has been there for two looks.

The room's capture is known by the stop file only a keeper gives one (``STOP-capture-keeper-``);
every other capture is someone else's and is left alone.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Mapping, Optional

from sessionplatform import procs

from .. import codestamp, heard, home, message_bin, operator_config, pulse, recording
from . import rows
from .deaf import ROOM, SPEAKERS, Deaf, hhmm

STOP_NAME = "STOP-capture-keeper-"
CAPTURE_MODULES = ("ears.listen", "voice_mode.listen")
VIRTUAL = r"^(blackhole( .*)?|microsoft teams audio|.*\bvb-audio\b.*)$"
MAIL_TIMEOUT_S = 60.0          # ears-mail.py bounds its own send and alert below this


def _number(env: Mapping[str, str], name: str, default: float, least: float = 0) -> float:
    try:
        v = float(env.get(name) or default)
    except ValueError:
        return default
    return v if math.isfinite(v) and v >= least else default


class Settings:
    """The keeper's environment, read once at start."""

    def __init__(self, env: Mapping[str, str]):
        def path(name: str, default) -> Path:
            return Path(os.path.expanduser(env.get(name) or default))

        self.conf = path("EARS_CONF", home.settings_dir() / "ears.json")
        self.log_dir = home.log_dir(env)
        self.run = path("EARS_RUN", "~/.cache/ears/run")
        self.heard_dir = path("EARS_HEARD_DIR", home.state_dir(env) / "logs" / "conversations")
        self.devices_file = path("AUDIO_DEVICES_FILE", home.state_path("audio-devices", env))
        self.call_ears_dir = path("CALL_EARS_DIR", home.state_path("call-ears", env))
        self.silero = path("EARS_SILERO_ONNX", "~/.cache/ears/silero_vad.onnx")
        self.session = env.get("EARS_SESSION") or env.get("CLAUDE_CODE_SESSION_ID") or "ears-keeper"
        self.agent = env.get("EARS_AGENT") or "ears"
        self.calls = env.get("EARS_CALLS", "1") == "1"
        # set and empty: mail nobody. Unset: the operator, asked for when the keeper starts
        self.notify = env.get("EARS_NOTIFY")
        self.virtual = re.compile(env.get("EARS_VIRTUAL_PAT") or VIRTUAL, re.I)
        self.builtin_mic = env.get("EARS_BUILTIN_MIC") or ""
        self.interval = _number(env, "EARS_INTERVAL", 1)
        self.stable = int(_number(env, "EARS_STABLE", 2))
        self.model_recheck = _number(env, "EARS_MODEL_RECHECK", 30)
        self.lag_mail_gap = _number(env, "EARS_LAG_MAIL_GAP", 600)
        self.stt_deaf = int(_number(env, "EARS_STT_DEAF", 2, 1))
        self.zero_beats = int(_number(env, "EARS_ZERO_BEATS", 4, 1))
        self.speakers_lines = int(_number(env, "EARS_SPEAKERS_DEAF_LINES", 20, 1))
        self.speakers_turns = int(_number(env, "EARS_SPEAKERS_SILENT_TURNS", 6, 1))
        self.beat_stale = _number(env, "EARS_BEAT_STALE", 120)
        self.beat_kill = _number(env, "EARS_BEAT_KILL", 300)
        self.backoff = (_number(env, "EARS_BACKOFF_MIN", 30), _number(env, "EARS_BACKOFF_MAX", 300))
        self.stop_wait = _number(env, "EARS_STOP_WAIT", 15)
        self.term_wait = _number(env, "EARS_TERM_WAIT", 5)
        self.calls_live_age = _number(env, "EARS_CALLS_LIVE_AGE", 5)
        self.missed_reply = _number(env, "EARS_MISSED_REPLY_S", 30)


def flag(argv, name: str) -> str:
    """The value after NAME in ARGV, or ""."""
    argv = list(argv)
    i = argv.index(name) + 1 if name in argv else len(argv)
    return argv[i] if i < len(argv) else ""


def is_capture(p: procs.Proc) -> bool:
    return any(p.argv[i:i + 2] == (m, "capture") for m in CAPTURE_MODULES
               for i in range(1, len(p.argv)) if p.argv[i] == m)


def is_call_ears(p: procs.Proc) -> bool:
    return (len(p.argv) > 1 and "python" in re.split(r"[\\/]", p.argv[0])[-1].lower()
            and re.split(r"[\\/]", p.argv[1])[-1] == "call-ears")


def is_keeper(p: procs.Proc) -> bool:
    """A keeper loop, this one's kind or the shell's; not an editor with the file open."""
    shell = re.split(r"[\\/]", p.argv[0])[-1].removesuffix(".exe").endswith("sh")
    return (any(p.argv[i:i + 2] == ("-m", "ears.keeper") for i in range(1, len(p.argv)))
            or (shell and len(p.argv) > 1 and re.split(r"[\\/]", p.argv[1])[-1] == "ears-keeper.sh"))


def names(devices) -> list[str]:
    return sorted({d["name"] for d in devices})


class Keeper:
    def __init__(self, device: str = "default", *, env: Optional[Mapping[str, str]] = None,
                 snapshot: Optional[Callable[[], Optional[dict]]] = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 table: Callable[[], list] = procs.running):
        self.s = s = Settings(os.environ if env is None else env)
        self.pinned = "" if device == "default" else device
        self.clock, self.sleep, self._table = clock, sleep, table
        self._snapshot = snapshot or _platform_snapshot()
        self.deaf = Deaf(note=self.note, mail=self.mail, event=self.event, clock=clock)
        self.children: list[subprocess.Popen] = []
        self.found: list[procs.Proc] = []        # the captures and call-ears of the last look
        # devices
        self.writer = pulse.Writer(str(s.devices_file), None)
        self.inputs: list[str] = []
        self.default_input, self.builtin, self.blind = "", "", False
        self.assert_at = 0.0
        # what the last loop saw
        self.listening: Optional[bool] = None
        self.target, self.engine, self.calls_live, self.seen = "", ("", "", ""), "", 0
        # model
        self.model_missing, self.model_next = False, 0.0
        # the beats of the room's capture
        self.beat_pid: Optional[int] = None
        self.beat_session = self.beat_device = ""
        self.beat_since = self.beat_last = 0.0
        self.code_restarted, self.code_next, self.code_pid = False, False, None
        # zeros
        self.zeros_pid, self.zeros, self.zeros_due, self.zeros_reopened = None, 0, False, False
        # speech to text, and the wait before a restart
        self.stt_fails, self.room_heard, self.room_input = 0, False, ""
        self.wait, self.wait_until, self.wait_on = 0.0, 0.0, ""
        self.went = False                  # the input went away since the last start
        self.lag_mailed: Optional[float] = None
        self.speakers_none = self.speakers_silent = 0
        # call-ears
        self.call_ears: Optional[subprocess.Popen] = None
        self.call_wait, self.call_next, self.call_since, self.call_other = 2.0, 0.0, 0.0, ""

    # -- saying it -------------------------------------------------------------------------

    def note(self, text: str) -> None:
        print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)

    def event(self, name: str, device: str, text: str) -> None:
        try:
            heard.event(name, device=device or "none", text=text, directory=self.s.heard_dir)
        except (OSError, ValueError) as e:
            self.note(f"heard write FAILED: {e}")

    def mail(self, subject: str) -> None:
        """One notice, sent by ears-mail.py keeper-send, which bounds it and counts failures."""
        if not self.s.notify:
            self.note(f"not mailed (EARS_NOTIFY empty, or unset and no operator configured): {subject}")
            return
        from ..services import NoMailer, _keeper_file
        message = message_bin.find() or ""
        if not message:
            self.note(f"mail FAILED (no message binary: {message_bin.where_looked()}): {subject}")
        try:
            got = subprocess.run(
                [sys.executable, str(_keeper_file("ears-mail.py", NoMailer)), "keeper-send",
                 "--state", str(self.s.run / "keeper-mail.json"), "--conf", str(self.s.conf),
                 "--message", message, "--", self.s.notify, subject],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", timeout=MAIL_TIMEOUT_S, check=False, **procs.DETACHED)
        except (OSError, NoMailer, subprocess.TimeoutExpired) as e:
            self.note(f"mail FAILED ({type(e).__name__}: {e}): {subject}")
            return
        for line in got.stdout.splitlines():
            self.note(line)
        if got.returncode:
            self.note(f"mail FAILED (ears-mail.py keeper-send exit {got.returncode}): {subject}")

    def mail_unless_deaf(self, subject: str) -> None:
        """A restart is only a log line while the room is DEAF: that mail was the one mail."""
        if self.deaf.on():
            self.note(f"not mailed, the room is DEAF ({self.deaf.cause()}): {subject}")
        else:
            self.mail(subject)

    # -- settings and devices --------------------------------------------------------------

    def conf(self) -> dict:
        try:
            d = json.loads(self.s.conf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    @staticmethod
    def engine_of(conf: dict) -> tuple[str, str, str]:
        final = conf.get("final") or conf.get("stt")
        final = final if isinstance(final, dict) else {}
        partials = conf.get("partials")
        return (str(final.get("url") or "").strip(), str(final.get("model") or "").strip(),
                partials if partials in ("final", "nemotron") else "final")

    def look_at_devices(self) -> None:
        """Read the devices; a failed read keeps the last answer."""
        snap = self._snapshot()
        if snap is None:
            if not self.blind:
                self.note("the audio devices cannot be read; keeping the last list")
            self.blind = True
            return
        if self.blind:
            self.note("the audio devices can be read again")
        self.blind = False
        self.writer.apply(snap)
        if self.clock() >= self.assert_at:       # another writer's file: ours again
            self.writer.reassert()
            self.assert_at = self.clock() + pulse.BACKSTOP_S
        self.inputs = names(snap["inputs"])
        self.default_input = (snap["default_input"] or {}).get("name", "")
        own = names(d for d in snap["inputs"] if d.get("transport") == "builtin")
        self.builtin = self.s.builtin_mic or (own[0] if own else "")

    def wanted(self, conf: dict) -> str:
        """The input the ears should be on now, "" for none. A name in ears.json wins, virtual
        or not; a virtual cable that became the default is never the room."""
        if self.pinned:
            return self.pinned
        pin = str(conf.get("input") or "default").strip() or "default"
        if pin != "default":
            return pin
        return self.builtin if self.s.virtual.match(self.default_input) else self.default_input

    # -- the captures ----------------------------------------------------------------------

    def look(self) -> None:
        """Who is running now. Also reaps our children that have ended."""
        self.children = [c for c in self.children if c.poll() is None]
        self.found = procs.without_launchers(p for p in self._table() if is_capture(p) or is_call_ears(p))

    def captures(self) -> list[procs.Proc]:
        return [p for p in self.found if is_capture(p)]

    def room(self) -> Optional[procs.Proc]:
        return next((p for p in self.captures() if STOP_NAME in flag(p.argv, "--stop-file")
                     and not flag(p.argv, "--source").startswith("call")), None)

    def gone(self, pid: int, seconds: float) -> bool:
        """True as soon as PID no longer runs. Asked of the whole table, not of ``found``: a
        Windows venv's launcher leaves ``found`` the moment the python it started shows up."""
        end = self.clock() + seconds
        while True:
            self.look()
            if all(p.pid != pid for p in self._table()):
                return True
            if self.clock() >= end:
                return False
            self.sleep(0.2)

    def stop(self, p: procs.Proc, what: str) -> bool:
        """End P: its stop file, then SIGTERM, then SIGKILL (on Windows both end it at once)."""
        stop = flag(p.argv, "--stop-file")
        if stop:
            self.note(f"stopping {what} {p.pid} (device {flag(p.argv, '--device')}) via {stop}")
            try:
                Path(stop).touch()
            except OSError as e:
                self.note(f"cannot write {stop}: {e}")
            if self.gone(p.pid, self.s.stop_wait):
                Path(stop).unlink(missing_ok=True)
                return True
            self.note(f"{what} {p.pid} still running {self.s.stop_wait:g} s after its stop file: SIGTERM")
        else:
            self.note(f"stopping {what} {p.pid} (SIGTERM)")
        procs.end(p.pid)
        if self.gone(p.pid, self.s.term_wait):
            return True
        self.note(f"{what} {p.pid} still running {self.s.term_wait:g} s after SIGTERM: SIGKILL")
        procs.end(p.pid, hard=True)
        if self.gone(p.pid, 2):
            return True
        self.note(f"{what} {p.pid} survived SIGKILL")
        return False

    def stop_room(self) -> bool:
        p = self.room()
        return self.stop(p, "capture") if p else True

    def model_ready(self, device: str) -> bool:
        """The speech model is there. If not: said once, looked for again now and then."""
        now = self.clock()
        if self.model_missing and now < self.model_next:
            return False
        self.model_next = now + self.s.model_recheck
        try:
            there = self.s.silero.stat().st_size > 0
        except OSError:
            there = False
        if there:
            if self.model_missing:
                self.note(f"Silero model found at {self.s.silero}: the capture may start")
            self.model_missing = False
            return True
        if not self.model_missing:
            self.model_missing = True
            self.note(f"Silero model not found: {self.s.silero}. No capture until it is there (run "
                      f"`ears install`); looking again every {self.s.model_recheck:g}s, quietly")
            self.deaf.set(ROOM, "model", str(self.s.silero), device)
        return False

    def capture_argv(self, device: str, stop: Path) -> list[str]:
        return [sys.executable, "-m", "ears.listen", "capture", "--source", "mic", "--device", device,
                "--heartbeat", "15", "--agent", self.s.agent, "--session", self.s.session,
                "--stop-file", str(stop), "--turn-text", "redecode", "--detector", "silero",
                "--silero-model", str(self.s.silero),
                "--missed-reply-window", f"{self.s.missed_reply:g}"]

    def spawn(self, argv: list[str], log: str) -> subprocess.Popen:
        with open(self.s.log_dir / log, "ab") as out:
            return subprocess.Popen(argv, cwd=str(Path.home()), stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, **procs.DETACHED)

    def start_room(self, device: str) -> None:
        if not self.model_ready(device):
            return
        stop = self.s.run / f"{STOP_NAME}{time.strftime('%H%M%S')}"
        stop.unlink(missing_ok=True)       # one left from another day would end it at once
        self.note(f"starting capture on {device}, STOP={stop}")
        try:
            kept = recording.line()
        except Exception as e:             # its answer is only for the log
            kept = f"unknown ({type(e).__name__})"
        self.note(f"recording: {kept}; missed-reply clips: window {self.s.missed_reply:g}s")
        try:
            self.children.append(self.spawn(self.capture_argv(device, stop), "ears-keeper-capture.log"))
        except OSError as e:
            self.note(f"the capture did not start: {e}")
        self.room_input, self.went = device, False
        self.sleep(3)
        self.look()
        if self.room():
            self.mail_unless_deaf(f"ears: capture restarted on {device[:20]} at {hhmm(self.clock())} EOM")
            self.deaf.clear(ROOM, "model", device)
        else:
            self.mail_unless_deaf(f"ears: capture restart on {device[:20]} FAILED at {hhmm(self.clock())} EOM")

    # -- calls -----------------------------------------------------------------------------

    def live_calls(self, conf: dict) -> str:
        """``call:N[,call:M]`` while the room must be off; "" when none, or room_on_call."""
        if conf.get("room_on_call") is True:
            return ""
        calls = {flag(p.argv, "--source") for p in self.captures()}
        live = self.s.call_ears_dir / "live"      # call-ears' own probe, while it is fresh
        try:
            if self.clock() - live.stat().st_mtime <= self.s.calls_live_age:
                calls |= {c.strip() for c in live.read_text(encoding="utf-8").split(",")}
        except OSError:
            pass
        return ",".join(sorted(c for c in calls if c.startswith("call:")))

    def calls_up(self) -> None:
        """Keep one call-ears running, ours."""
        now, child = self.clock(), self.call_ears
        if not self.s.calls or (child and child.poll() is None):
            return
        if child:
            self.call_wait = 2.0 if now - self.call_since >= 60 else min(300.0, self.call_wait * 2)
            self.call_next = now + self.call_wait
            self.note(f"call ears: pid {child.pid} ended (exit {child.returncode}); again in {self.call_wait:g}s")
            self.call_ears = None
        if now < self.call_next or (self.s.call_ears_dir / "STOP").exists():
            return
        other = ", ".join(str(p.pid) for p in self.found if is_call_ears(p))
        if other:
            if other != self.call_other:
                self.note(f"call ears: another job runs them, so not starting ours: {other}")
            self.call_other, self.call_next = other, now + 10
            return
        self.call_other = ""
        from ..services import NoKeeper, _keeper_file
        try:
            self.call_ears = self.spawn([sys.executable, str(_keeper_file("call-ears", NoKeeper))],
                                        "ears-keeper-calls.log")
        except (OSError, NoKeeper) as e:
            self.call_next = now + 300
            self.note(f"call ears did not start: {e}")
            return
        self.call_since = now
        self.calls_pidfile.write_text(str(self.call_ears.pid), encoding="utf-8")
        self.note(f"call ears: up, pid {self.call_ears.pid}")

    def calls_down(self) -> None:
        """Stop our call-ears; the call captures it started run on to their hang-up."""
        child, self.call_ears = self.call_ears, None
        if child:
            self.calls_pidfile.unlink(missing_ok=True)
        if child and child.poll() is None:
            procs.end(child.pid)
            try:
                child.wait(self.s.term_wait)
            except subprocess.TimeoutExpired:
                child.kill()

    def ears_off(self) -> None:
        """``listen: false``: nothing listens. Call-ears first, or it restarts what we stop."""
        self.calls_down()
        for p in self.captures():
            if flag(p.argv, "--source").startswith("call:"):
                self.stop(p, "call leg")
        self.stop_room()

    # -- what the captures wrote -----------------------------------------------------------

    def is_room(self, row: dict) -> bool:
        """A row of the room's capture, by the session it was started with."""
        return row.get("source") == "mic" and row.get("session") == self.s.session

    def read_rows(self) -> None:
        for row in self.heard.new():
            kind, event = row.get("kind"), row.get("event")
            if kind in ("partial", "turn"):
                if self.is_room(row) and str(row.get("text") or "").strip():
                    self.room_heard, self.stt_fails = True, 0
                    self.deaf.clear(ROOM, "stt", rows.device(row))
            elif kind != "event":
                continue
            elif event == "recogniser-lag" and rows.number(row, "lag_s") is not None:
                self.lag(round(rows.number(row, "lag_s")), rows.device(row))
            elif event == "recogniser-lag-ok":
                self.note(f"recogniser caught up on {rows.device(row)}")
            elif event == "heartbeat":
                self.beat(row)
            elif event == "listen-stopped" and self.is_room(row):
                self.stopped(row)
        for row in self.speakers.new():
            self.speaker_row(rows.coverage(row), rows.device(row))

    def lag(self, seconds: int, device: str) -> None:
        now = self.clock()
        if self.lag_mailed is not None and now - self.lag_mailed < self.s.lag_mail_gap:
            self.note(f"recogniser {seconds} s behind on {device}; not mailed, one was sent "
                      f"{now - self.lag_mailed:.0f} s ago")
            return
        self.lag_mailed = now
        self.mail(f"ears: recogniser {seconds} s behind on {device} at {hhmm(now)} EOM")

    def stopped(self, row: dict) -> None:
        """The room's capture ended. Failing speech to text, twice in a row, is DEAF; and any
        end nobody asked for, after hearing nothing, makes the next start wait: 30 s, doubling.
        Not when the input itself went away: that is why it ended, and its return is news."""
        heard_any, self.room_heard = self.room_heard, False
        status, why = rows.stt_failed(row), row.get("reason")
        if status is None:
            self.stt_fails = 0
        else:
            self.stt_fails += 1
            self.note(f"capture stopped: STT failing ({status}), {self.stt_fails} in a row")
            if self.stt_fails >= self.s.stt_deaf:
                self.deaf.set(ROOM, "stt", status, rows.device(row))
        if why == "stop":
            return
        least, most = self.s.backoff
        last = self.wait if self.wait_on == self.room_input else 0
        self.wait = 0.0 if heard_any or self.went else min(most, max(least, last * 2))
        self.wait_until, self.wait_on = self.clock() + self.wait, self.room_input
        if self.wait:
            self.note(f"capture ended ({why}) and heard nothing: next start in {self.wait:g}s")

    def may_start(self, device: str) -> bool:
        """The wait belongs to the input it was armed on: a new input never waits for it."""
        return device != self.wait_on or self.clock() >= self.wait_until

    def speaker_row(self, state: Optional[int], device: str) -> None:
        """The speakers side-car's own deafness. Not counted while the room is deaf or off:
        the side-car hears nothing then, and that is no second fault."""
        if state is None:
            return
        muted = self.deaf.on() or self.beat_pid is None
        if state == rows.NONE:
            self.speakers_none = 0 if muted else self.speakers_none + 1
            if self.speakers_none >= self.s.speakers_lines:
                self.deaf.set(SPEAKERS, "cover", str(self.s.speakers_lines), device)
            return
        self.speakers_none = 0
        self.deaf.clear(SPEAKERS, "cover", device)
        if state == rows.HEARD:
            self.speakers_silent = 0
            self.deaf.clear(SPEAKERS, "speech", device)
        elif state == rows.SILENT:
            self.speakers_silent = 0 if muted else self.speakers_silent + 1
            if self.speakers_silent >= self.s.speakers_turns:
                self.deaf.set(SPEAKERS, "speech", str(self.s.speakers_turns), device)

    # -- the heartbeat ---------------------------------------------------------------------

    def track(self, p: Optional[procs.Proc], since: Optional[float] = None) -> None:
        """Watch the beats of P from now (or from its last beat, SINCE)."""
        pid = p.pid if p else None
        if pid == self.beat_pid:
            return
        self.beat_pid, self.beat_last = pid, 0.0
        self.beat_since = self.clock() if since is None else since
        self.beat_session = flag(p.argv, "--session") if p else ""
        self.beat_device = flag(p.argv, "--device") if p else ""
        if pid and self.code_next:
            self.code_pid, self.code_next = pid, False

    def beat(self, row: dict) -> None:
        pid = rows.pid(row)
        if self.beat_pid is None:
            return
        if pid is None:
            if row.get("source") != "mic" or not self.beat_session or row.get("session") != self.beat_session:
                return
        elif pid != self.beat_pid:
            return
        if self.code_pid == self.beat_pid:
            self.code_pid = None
            if not self.same_code(self.beat_pid, rows.code(row)):
                self.beat_pid = None
                return
        self.beat_last, self.beat_device = self.clock(), rows.device(row)
        self.deaf.clear(ROOM, "beat", self.beat_device)
        peak = rows.number(row, "peak")
        if peak is not None:
            self.peak(round(peak), self.beat_device)

    def peak(self, peak: int, device: str) -> None:
        """Beats whose loudest sample is exactly 0 are not a quiet room: that mic gives nothing.
        DEAF, and the capture is opened again, once per episode."""
        if self.zeros_pid != self.beat_pid:
            self.zeros_pid, self.zeros = self.beat_pid, 0
        if peak:
            self.zeros, self.zeros_due, self.zeros_reopened = 0, False, False
            self.deaf.clear(ROOM, "zeros", device)
            return
        self.zeros += 1
        if self.zeros != self.s.zero_beats:
            return
        self.deaf.set(ROOM, "zeros", f"{self.zeros} beats of peak 0", device)
        if self.zeros_reopened:
            self.note(f"capture {self.beat_pid} on {device}: still only zeros after the reopen: "
                      "holding, DEAF and reported; no second reopen")
        else:
            self.zeros_due = True

    def judge(self) -> None:
        """The room's capture by its beats: none for 2 minutes is DEAF, for 5 it is stopped."""
        if self.beat_pid is not None:
            since = self.beat_last or self.beat_since
            age = self.clock() - since
            if age > self.s.beat_stale:
                self.deaf.set(ROOM, "beat", f"since {hhmm(since)}", self.beat_device)
            if age > self.s.beat_kill:
                self.note(f"capture {self.beat_pid}: no heartbeat for {age:.0f}s: wedged, stopping it hard")
                self.stop_room()
                self.beat_pid = None
        if self.zeros_due:
            self.zeros_due, self.zeros_reopened = False, True
            p = self.room()
            if p and p.pid == self.zeros_pid:
                self.note(f"capture {p.pid}: {self.s.zero_beats} beats of peak 0: reopening it, once")
                self.stop_room()

    def same_code(self, pid: int, has: str) -> bool:
        """Does the capture run the code this keeper would start? If not it is stopped, once
        per keeper, and False: the loop starts a fresh one."""
        try:
            want = codestamp.compute()[:rows.CODE_MAX]      # the code on disk now
        except Exception:
            want = ""
        if not want or has == want:
            return True
        if self.code_restarted:
            self.note(f"capture {pid} STILL RUNS OTHER CODE after its restart: {has or 'no stamp'}, "
                      f"not {want}; keeping it")
            return True
        self.code_restarted = True
        self.note(f"capture {pid} runs other code: {has or 'no stamp'}, this keeper starts {want}: "
                  "restarting it once")
        self.code_next = self.stop_room()
        return not self.code_next

    def adopt(self) -> None:
        """At start: keep a capture an earlier keeper left running, if it still beats."""
        p = self.room()
        if not p:
            return
        now = self.clock()
        last = rows.last_beat(self.s.heard_dir, p.pid, flag(p.argv, "--session"))
        if last and p.started and last.at < p.started - 2:
            last = None                     # an earlier capture's
        since = last.at if last else (p.started or now)
        if now - since > self.s.beat_kill:
            self.note(f"not adopting wedged capture {p.pid} (no heartbeat since {hhmm(since)})")
            self.deaf.set(ROOM, "beat", f"since {hhmm(since)}", last.device if last else flag(p.argv, "--device"))
            self.stop_room()
            return
        if last:
            if not self.same_code(p.pid, last.code):
                return
        else:
            self.code_next = True           # its first beat is judged
        self.note(f"adopting running capture {p.pid}: device '{flag(p.argv, '--device')}', "
                  f"last sign of life {hhmm(since)}")
        self.room_input = flag(p.argv, "--device")
        self.track(p, since)

    # -- one keeper at a time --------------------------------------------------------------

    @property
    def pidfile(self) -> Path:
        return self.s.run / "ears-keeper.pid"

    @property
    def calls_pidfile(self) -> Path:
        return self.s.run / "call-ears.pid"

    @staticmethod
    def _named(pidfile: Path) -> Optional[int]:
        try:
            return int(pidfile.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _end_last(self, pidfile: Path, kind: Callable[[procs.Proc], bool], what: str) -> None:
        """End the process PIDFILE names, if it still is one of KIND."""
        old = self._named(pidfile)
        if not old or old == os.getpid() or not any(p.pid == old and kind(p) for p in self._table()):
            return
        self.note(f"{what} runs, pid {old}: stopping it")
        for hard in (False, True):
            procs.end(old, hard=hard)
            if self.gone(old, self.s.term_wait):
                return

    def claim(self) -> None:
        self._end_last(self.pidfile, is_keeper, "another keeper loop")
        # a keeper ended by force, as Windows always does it, leaves its call-ears running
        self._end_last(self.calls_pidfile, is_call_ears, "the last keeper's call-ears")
        me = os.getpid()
        self.pidfile.write_text(str(me), encoding="utf-8")
        (self.s.run / "input-watch.mode").write_text(f"{me} read by the keeper itself\n", encoding="utf-8")

    def release(self) -> None:
        self.calls_down()
        if self._named(self.pidfile) == os.getpid():
            self.pidfile.unlink(missing_ok=True)
            (self.s.run / "input-watch.mode").unlink(missing_ok=True)

    # -- the loop --------------------------------------------------------------------------

    def start(self) -> None:
        for d in (self.s.log_dir, self.s.run, self.s.devices_file.parent):
            d.mkdir(parents=True, exist_ok=True)
        self.claim()
        if self.s.notify is None:
            self.s.notify = operator_config.address()
        self.heard = rows.Tail(self.s.heard_dir, "heard")       # before adoption: miss no beat
        self.speakers = rows.Tail(self.s.heard_dir, "speakers")
        self.look_at_devices()
        self.look()
        conf = self.conf()
        self.listening = conf.get("listen") is not False
        self.target, self.engine = self.wanted(conf), self.engine_of(conf)
        self.note(f"ears-keeper: {'device' if self.pinned else 'FOLLOWING the default input, now'} "
                  f"'{self.target}', every {self.s.interval:g}s, stable {self.s.stable}; "
                  f"inputs: {', '.join(self.inputs)}")
        room = self.room()
        for p in self.captures():
            if p is not room:
                self.note(f"not the room's capture, left alone: {p.pid}: {' '.join(p.argv)[:160]}")
        if self.listening:
            self.adopt()
        else:
            self.note("listening OFF by ears.json: starting no ear until it is true")

    def devices_changed(self, before: list[str]) -> None:
        now = self.inputs
        added = ", ".join(n for n in now if n not in before)
        removed = ", ".join(n for n in before if n not in now)
        self.note(f"change: +[{added}] -[{removed}]")
        self.event("device-change", self.target, f"added: {added or 'none'}; removed: {removed or 'none'}")
        if self.pinned:
            pin, at = self.pinned.lower(), hhmm(self.clock())
            if pin in (n.lower() for n in before) and pin not in (n.lower() for n in now):
                self.mail(f"ears: {self.pinned[:20]} gone at {at}; capture will stop EOM")
            if pin in (n.lower() for n in now) and pin not in (n.lower() for n in before):
                self.mail(f"ears: {self.pinned[:20]} back at {at}; restart when stable EOM")

    def tick(self) -> None:
        before, at = self.inputs, hhmm(self.clock())
        self.look_at_devices()
        self.look()
        conf = self.conf()
        listen, target = conf.get("listen") is not False, self.wanted(conf)
        if listen != self.listening:
            self.note(f"listen: {self.listening} -> {listen} (ears.json)")
            self.mail(f"ears: listening {'ON' if listen else 'OFF'} by ears.json at {at} EOM")
            self.listening, self.seen = listen, 0
        if listen:
            self.calls_up()
        else:
            self.ears_off()
        self.track(self.room())
        self.read_rows()                 # before every return below: a call's capture can lag too
        self.judge()
        if self.inputs != before:
            self.devices_changed(before)
        if not listen:
            return
        calls = self.live_calls(conf)
        if calls != self.calls_live:
            if calls:
                self.note(f"call live ({calls}): room mic OFF until hang-up")
                self.event("room-off", calls, "call live: the room mic is off until hang-up")
                self.mail(f"ears: room mic OFF while {calls[:20]} is live, {at} EOM")
            else:
                self.note(f"no call live ({self.calls_live} ended): room mic back")
                self.event("room-on", target, "the call ended: the room mic is back")
                self.mail(f"ears: room mic back on, the call ended, {at} EOM")
            self.calls_live, self.seen = calls, 0
        if calls:
            self.stop_room()
            return
        if self.engine_of(conf) != self.engine:
            self.engine = self.engine_of(conf)
            self.note(f"engine: {self.engine} (ears.json); the capture follows it, no restart")
            if self.room():
                self.mail(f"ears: engine changed by ears.json at {at}; capture follows EOM")
        if target != self.target:
            self.note(f"ears input: '{self.target}' -> '{target}'")
            self.mail(f"ears: mic -> {target[:30] or 'none'} at {at} EOM")
            self.target, self.seen, self.wait, self.wait_until = target, 0, 0.0, 0.0
        there = bool(target) and target.lower() in (n.lower() for n in self.inputs)
        self.seen = self.seen + 1 if there else 0
        if not there:
            self.went, self.wait, self.wait_until = True, 0.0, 0.0
        if not there or self.seen < self.s.stable:
            return
        room = self.room()
        if room is None:
            if self.may_start(target):
                self.start_room(target)
        elif not self.pinned and flag(room.argv, "--device").lower() not in target.lower():
            if self.stop_room():
                self.start_room(target)

    def run(self) -> None:
        try:
            self.start()
            while True:
                self.sleep(self.s.interval)
                self.tick()
        finally:
            self.release()


def _platform_snapshot() -> Callable[[], Optional[dict]]:
    if pulse.audio_os() == "Windows":
        from .. import winaudio
        return winaudio.snapshot
    return pulse.snapshot


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ears.keeper",
                                 description="keep the room's capture on the right microphone")
    ap.add_argument("device", nargs="?", default=os.environ.get("EARS_DEVICE") or "default",
                    help="an input's name, or `default`: follow the system's default input")
    a = ap.parse_args(argv)
    if pulse.audio_os() == "Darwin":
        print("ears.keeper: on a Mac run keeper/ears-keeper.sh", file=sys.stderr)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # a device's name, in any code page
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        Keeper(a.device).run()
    except KeyboardInterrupt:
        pass
    return 0
