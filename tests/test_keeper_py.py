"""ears.keeper, the keeper in Python, held to keeper/ears-keeper.sh.

A :class:`World` stands in for the computer: a clock, a process table, the audio devices and a
heard log in a tmp folder. The keeper's own loop (``tick``) runs in it. No microphone is opened,
nothing is mailed, and the only processes started are the small stand-ins at the end.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from ears.keeper import deaf, loop, rows
from sessionplatform import procs

SH = Path(__file__).resolve().parents[1] / "keeper" / "ears-keeper.sh"
bash_only = pytest.mark.skipif(os.name == "nt", reason="the shell keeper needs bash")
ARRAY, JABRA, CABLE = "Microphone Array", "Jabra Evolve2 65", "CABLE Output (VB-Audio Virtual Cable)"
KIND = {ARRAY: "builtin", JABRA: "usb", CABLE: "virtual"}


class World:
    def __init__(self, tmp: Path, monkeypatch, device="default", conf=None, **env):
        self.tmp, self.now, self.table, self.code = tmp, 1_900_000_000.0, [], "v1"
        self.mails, self.notes, self.started, self.ended = [], [], [], []
        self.inputs, self.default = [ARRAY, JABRA], JABRA
        self.deaf_to_stop = self.dies = False      # a wedged capture; one that dies at once
        self.next_pid = 100
        (tmp / "silero").write_text("model")
        self.conf = tmp / "ears.json"
        self.set(conf or {})
        self.env = {"EARS_CONF": str(self.conf), "EARS_RUN": str(tmp / "run"), "EARS_LOG_DIR": str(tmp / "log"),
                    "EARS_HEARD_DIR": str(tmp / "heard"), "AUDIO_DEVICES_FILE": str(tmp / "state" / "devices.json"),
                    "CALL_EARS_DIR": str(tmp / "calls"), "EARS_SILERO_ONNX": str(tmp / "silero"),
                    "EARS_NOTIFY": "agent@host", "EARS_CALLS": "0", **env}
        monkeypatch.setattr(loop.procs, "end", self._end)
        monkeypatch.setattr(loop.codestamp, "compute", lambda: self.code)
        self.k = self.keeper(device)

    def keeper(self, device="default"):
        w = self

        class Keeper(loop.Keeper):             # before __init__: the deaf reports take these too
            def mail(self, subject):
                w.mails.append(subject)

            def note(self, text):
                w.notes.append(text)

            def spawn(self, argv, log):
                return w._spawn(argv, log)
        return Keeper(device, env=self.env, snapshot=self._devices, clock=lambda: self.now,
                      sleep=self._sleep, table=self._running)

    def set(self, conf):
        self.conf.write_text(json.dumps(conf))

    def _sleep(self, s):
        self.now += s

    def _devices(self):
        if self.inputs is None:
            return None
        d = [{"name": n, "uid": n, "transport": KIND.get(n, "usb")} for n in self.inputs]
        return {"inputs": d, "outputs": [], "default_output": None,
                "default_input": next((x for x in d if x["name"] == self.default), None)}

    def _running(self):
        if not self.deaf_to_stop:
            self.table = [p for p in self.table if not os.path.exists(loop.flag(p.argv, "--stop-file") or " ")]
        return list(self.table)

    def _end(self, pid, hard=False):
        self.ended.append((pid, hard))
        if hard or not self.deaf_to_stop:
            self.table = [p for p in self.table if p.pid != pid]
        return True

    def _spawn(self, argv, log):
        self.started.append(loop.flag(argv, "--device") or argv[-1])
        if not self.dies:
            self.run(*argv)

        class Child:
            pid = self.next_pid
            returncode = 1
            poll = staticmethod(lambda: 1 if self.dies else None)
        return Child()

    def run(self, *argv, age=0.0):
        self.next_pid += 1
        self.table.append(procs.Proc(self.next_pid, 1, tuple(argv), self.now - age))
        return self.next_pid

    def capture(self, device=JABRA, age=0.0, stop="STOP-capture-keeper-010203", source="mic"):
        return self.run("python", "-m", "ears.listen", "capture", "--source", source, "--device", device,
                        "--session", "ears-keeper", "--stop-file", str(self.tmp / stop), age=age)

    def row(self, log="heard", at=None, **kw):
        d = self.tmp / "heard"
        d.mkdir(exist_ok=True)
        ts = datetime.fromtimestamp(at or self.now).astimezone().isoformat()
        with open(d / f"{log}_{datetime.now().date().isoformat()}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ts, "source": "mic", "session": "ears-keeper", "device": JABRA, **kw}) + "\n")

    def beat(self, peak=500, **kw):
        self.row(kind="event", event="heartbeat", peak=peak,
                 **{"pid": self.table[-1].pid, "code": self.code, **kw})

    def stopped(self, **kw):
        self.table.clear()
        self.row(kind="event", event="listen-stopped", **{"reason": "error", **kw})

    def up(self):
        """The keeper started, and its capture running and heard."""
        self.k.start()
        self.ticks(2)
        assert len(self.table) == 1
        self.mails.clear()
        return self

    def ticks(self, n=1):
        for _ in range(n):
            self.now += 1
            self.k.tick()

    def events(self):
        return [r["event"] for f in (self.tmp / "heard").glob("heard_*") for r in rows._rows(f.read_bytes())
                if r.get("event") not in ("heartbeat", "listen-stopped", None)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    return lambda **kw: World(tmp_path, monkeypatch, **kw)


# -- which input ------------------------------------------------------------------------------

def test_it_starts_on_the_default_input_after_two_looks(world):
    w = world()
    w.k.start()
    w.ticks(1)
    assert w.started == []
    w.ticks(3)
    assert w.started == [JABRA]
    assert len(w.mails) == 1 and w.mails[0].startswith(f"ears: capture restarted on {JABRA}")


def test_it_follows_the_default_input(world):
    w = world().up()
    w.default = ARRAY
    w.ticks(4)
    assert w.started == [JABRA, ARRAY] and len(w.table) == 1 and w.ended == []
    assert [m.split(" at ")[0] for m in w.mails] == [f"ears: mic -> {ARRAY}", f"ears: capture restarted on {ARRAY}"]


def test_a_short_flap_of_the_default_cuts_nothing(world):
    w = world().up()
    w.default = ARRAY
    w.ticks(1)
    w.default = JABRA
    w.ticks(4)
    assert w.started == [JABRA]


def test_a_name_in_ears_json_wins(world):
    w = world(conf={"input": ARRAY})
    w.k.start()
    w.ticks(3)
    assert w.started == [ARRAY]


def test_a_virtual_cable_as_the_default_is_never_the_room(world):
    w = world()
    w.inputs, w.default = [ARRAY, CABLE], CABLE
    w.k.start()
    w.ticks(3)
    assert w.started == [ARRAY]


def test_an_input_that_is_not_there_starts_nothing(world):
    w = world(conf={"input": "AirPods"})
    w.k.start()
    w.ticks(5)
    assert w.started == []


def test_a_pinned_input_leaving_and_coming_back_is_told(world):
    w = world(device=JABRA).up()
    w.inputs = [ARRAY]
    w.stopped(reason="no-audio")
    w.ticks(3)
    w.inputs = [ARRAY, JABRA]
    w.now += 60
    w.ticks(3)
    assert "gone" in w.mails[0] and "back" in w.mails[1] and w.started == [JABRA, JABRA]
    assert w.events().count("device-change") == 2


def test_devices_that_cannot_be_read_change_nothing(world):
    w = world().up()
    inputs, w.inputs = w.inputs, None
    w.ticks(5)
    w.inputs = inputs
    w.ticks(2)
    assert w.started == [JABRA] and w.mails == []
    assert sum("cannot be read" in n for n in w.notes) == 1


def test_the_devices_are_written_for_the_other_programs(world):
    w = world().up()
    d = json.loads((w.tmp / "state" / "devices.json").read_text(encoding="utf-8"))
    assert d["version"] == 1 and d["pid"] == os.getpid() and d["default_input"]["name"] == JABRA
    w.default = ARRAY                          # and again, over the old file
    w.ticks(1)
    d = json.loads((w.tmp / "state" / "devices.json").read_text(encoding="utf-8"))
    assert d["default_input"]["name"] == ARRAY


# -- whose capture ----------------------------------------------------------------------------

def test_other_captures_are_left_alone(world):
    w = world()
    tap = w.capture(stop="STOP-ear")
    leg = w.capture(device="call:7", source="file:x.wav", stop="S")
    w.k.start()
    w.ticks(3)
    assert w.started == [JABRA] and {tap, leg} < {p.pid for p in w.table}


def test_listen_false_stops_every_ear_and_true_starts_again(world):
    w = world().up()
    w.capture(source="call:3", stop="")
    w.set({"listen": False})
    w.ticks(3)
    assert w.table == [] and len(w.mails) == 1 and "listening OFF" in w.mails[0]
    w.set({"listen": True})
    w.ticks(3)
    assert w.started == [JABRA, JABRA] and "listening ON" in w.mails[1]


def test_started_with_listen_false_nothing_runs(world):
    w = world(conf={"listen": False})
    w.capture()
    w.k.start()
    w.ticks(3)
    assert w.table == [] and w.started == []


# -- calls ------------------------------------------------------------------------------------

def test_the_room_is_off_during_a_call(world):
    w = world().up()
    leg = w.capture(source="call:5", stop="x")
    w.ticks(3)
    assert [p.pid for p in w.table] == [leg] and "call:5" in w.mails[0]
    w.table.clear()
    w.ticks(3)
    assert w.started == [JABRA, JABRA] and "room mic back on" in w.mails[1]
    assert [e for e in w.events() if e.startswith("room")] == ["room-off", "room-on"]


def test_a_published_call_counts_only_while_it_is_fresh(world):
    w = world().up()
    live = w.tmp / "calls" / "live"
    live.parent.mkdir()
    live.write_text("call:9\n")
    os.utime(live, (w.now, w.now))
    w.ticks(1)
    assert w.table == []
    w.ticks(9)
    assert len(w.table) == 1


@pytest.mark.parametrize("value,off", [(True, False), ("yes", True), (False, True)])
def test_only_room_on_call_true_keeps_the_room_on(world, value, off):
    w = world(conf={"room_on_call": value}).up()
    w.capture(source="call:5", stop="x")
    w.ticks(2)
    assert (len(w.table) == 1) is off


def test_call_ears_are_kept_running_with_a_growing_wait(world):
    w = world(EARS_CALLS="1", conf={"input": "none here"})
    w.dies = True
    w.k.start()
    w.ticks(60)
    assert 3 <= len(w.started) <= 5            # at 0, then 4, 8, 16, 32 s after each end
    assert w.started[0].endswith("call-ears")


def test_call_ears_of_another_job_are_not_doubled(world):
    w = world(EARS_CALLS="1", conf={"input": "none here"})
    w.run("/usr/bin/python3", "/x/keeper/call-ears")
    w.k.start()
    w.ticks(25)
    assert w.started == [] and sum("another job" in n for n in w.notes) == 1


# -- deaf -------------------------------------------------------------------------------------

def test_no_model_starts_nothing_and_says_so_once(world):
    w = world()
    (w.tmp / "silero").write_text("")
    w.k.start()
    w.ticks(20)
    assert w.started == [] and w.mails == ["ears: DEAF, no Silero model: run ears install EOM"]
    (w.tmp / "silero").write_text("model")
    w.ticks(30)
    assert w.started == [JABRA] and len(w.mails) == 2 and "hearing again" in w.mails[1]


def test_two_failed_stt_stops_are_one_mail_and_the_restarts_wait(world):
    w = world().up()
    for _ in range(4):
        w.stopped(error="RuntimeError: STT failed 3 times in a row: http://h:443/v1 500 oops")
        n = len(w.started)
        while len(w.started) == n:
            w.ticks(1)
    assert [m for m in w.mails if "DEAF" in m][0].startswith("ears: DEAF, STT failing (500) at")
    assert sum("DEAF" in m for m in w.mails) == 1
    assert [n.rsplit(" ", 1)[1] for n in w.notes if "next start in" in n] == ["30s", "60s", "120s", "240s"]
    w.row(kind="turn", text="hello")
    w.ticks(1)
    assert "hearing again" in w.mails[-1]


def test_a_new_input_does_not_wait_for_the_old_ones_failure(world):
    w = world().up()
    w.default, w.inputs = ARRAY, [ARRAY]
    w.stopped(reason="no-audio")
    w.ticks(3)
    assert w.started == [JABRA, ARRAY]


def _failed_twice(w):
    """The capture failed until the next start waits 60 s."""
    w.stopped(reason="error")
    w.ticks(31)
    w.stopped(reason="error")
    w.ticks(1)
    assert "next start in 60s" in w.notes[-1]
    return len(w.started)


def test_an_input_that_went_away_and_came_back_does_not_wait(world):
    """A mic unplugged for seconds held its own return back for minutes: a quiet room heard
    nothing before it, so its capture's end armed the wait of a broken one."""
    w = world(conf={"input": JABRA}).up()
    n = _failed_twice(w)
    w.inputs = [ARRAY]
    w.ticks(3)
    w.inputs = [ARRAY, JABRA]
    w.ticks(2)
    assert w.started[n:] == [JABRA]


def test_the_end_of_a_capture_that_lost_its_input_arms_no_wait(world):
    # its last row comes after the input went (or even after it is back)
    for back_first in (False, True):
        w = world(conf={"input": JABRA}).up()
        n = len(w.started)
        w.inputs = [ARRAY]
        w.ticks(2)
        if back_first:
            w.inputs = [ARRAY, JABRA]
        w.stopped(error="SourceError: input device delivered no audio for 5s")
        w.ticks(1)
        w.inputs = [ARRAY, JABRA]
        w.ticks(2)
        assert w.started[n:] == [JABRA], back_first
        assert not any("next start in" in x for x in w.notes)


def test_an_input_that_is_back_but_still_fails_waits_again(world):
    w = world(conf={"input": JABRA}).up()
    n = _failed_twice(w)
    w.inputs = [ARRAY]
    w.ticks(2)
    w.inputs = [ARRAY, JABRA]
    w.ticks(2)
    w.stopped(reason="error")
    w.ticks(29)
    assert w.started[n:] == [JABRA] and "next start in 30s" in w.notes[-1]
    w.ticks(3)
    assert w.started[n:] == [JABRA, JABRA]


def test_a_capture_that_heard_restarts_at_once(world):
    w = world().up()
    w.row(kind="partial", text="hello")
    w.ticks(1)
    w.stopped(reason="no-audio")
    w.ticks(1)
    assert w.started == [JABRA, JABRA]


def test_a_minute_of_zeros_is_deaf_and_reopened_once(world):
    w = world().up()
    for _ in range(12):
        if w.table:
            w.beat(peak=0)
        w.ticks(3)
    assert w.started == [JABRA, JABRA]
    assert len(w.mails) == 1 and w.mails[0].startswith(f"ears: DEAF, mic gives only zeros on {JABRA[:15]} at")
    w.beat(peak=9)
    w.ticks(1)
    assert len(w.mails) == 2 and "hearing again" in w.mails[1]


def test_a_quiet_room_is_not_deaf(world):
    w = world().up()
    for _ in range(12):
        w.beat(peak=2)
        w.ticks(2)
    assert w.mails == [] and w.started == [JABRA]


def test_no_beat_is_deaf_then_wedged_and_killed(world):
    w = world().up()
    w.beat()
    w.ticks(1)
    w.deaf_to_stop = True
    w.ticks(130)
    assert len(w.mails) == 1 and "no heartbeat since" in w.mails[0] and w.ended == []
    pid = w.table[0].pid
    w.ticks(172)
    assert w.ended == [(pid, False), (pid, True)]
    w.ticks(3)
    assert w.started == [JABRA, JABRA]
    w.beat()
    w.ticks(1)
    assert len(w.mails) == 2 and "hearing again" in w.mails[1]


def test_a_call_legs_beats_are_not_the_rooms(world):
    w = world().up()
    for _ in range(4):
        w.beat(pid=9999, peak=0, source="call:3")
    w.ticks(130)
    assert "no heartbeat" in w.mails[0]


def test_a_late_recogniser_is_mailed_once_in_ten_minutes(world):
    w = world().up()
    for _ in range(3):
        w.row(kind="event", event="recogniser-lag", lag_s=64.4)
        w.ticks(1)
    assert len(w.mails) == 1 and "recogniser 64 s behind" in w.mails[0]


@pytest.mark.parametrize("why,n,subject", [
    ("no audio from 'X' (0% of the line covered)", 20, "ears: speakers DEAF, 0% of 20 lines"),
    ("words in the line, no speech found (80% of the line covered)", 6, "ears: speakers DEAF, no speech in 6 turns"),
])
def test_a_side_car_that_hears_nothing(world, why, n, subject):
    w = world().up()
    for i in range(n):
        assert w.mails == []
        w.row("speakers", kind="turn", text="two words", why=why)
        w.ticks(1)
    assert len(w.mails) == 1 and w.mails[0].startswith(subject)
    w.row("speakers", kind="turn", text="two words", speaker="robert")
    w.ticks(1)
    assert len(w.mails) == 2 and "speakers hearing again" in w.mails[1]


# -- a keeper that starts beside a running capture ----------------------------------------------

def test_a_beating_capture_is_adopted(world):
    w = world()
    w.capture(age=3600)
    w.beat()
    w.k.start()
    w.ticks(5)
    assert w.started == [] and w.mails == [] and any("adopting" in n for n in w.notes)


def test_a_wedged_capture_is_not_adopted(world):
    w = world()
    w.capture(age=3600)
    w.beat(at=w.now - 400)
    w.k.start()
    w.ticks(3)
    assert w.started == [JABRA] and len(w.mails) == 1 and "no heartbeat since" in w.mails[0]


def test_a_beat_older_than_the_capture_is_not_its_own(world):
    w = world()
    w.capture(age=5)
    w.beat(at=w.now - 400)
    w.k.start()
    w.ticks(3)
    assert w.started == [] and w.mails == []


def test_other_code_is_restarted_once_never_in_a_loop(world):
    w = world()
    w.capture(age=60)
    w.beat(code="v0")
    w.k.start()
    w.ticks(3)
    assert w.started == [JABRA]
    w.beat(code="v0")                          # still other code: kept, and said
    w.ticks(5)
    assert w.started == [JABRA] and any("STILL RUNS OTHER CODE" in n for n in w.notes)


def test_a_young_capture_is_judged_by_its_first_beat(world):
    w = world()
    w.capture(age=5)
    w.k.start()
    w.ticks(2)
    assert w.started == []
    w.beat(code="v0")
    w.ticks(3)
    assert w.started == [JABRA]


# -- one keeper -------------------------------------------------------------------------------

@pytest.mark.parametrize("argv,ended", [
    (("python.exe", "-m", "ears.keeper"), True), (("/bin/bash", "/x/keeper/ears-keeper.sh", "default"), True),
    (("less", "/x/keeper/ears-keeper.sh"), False)])
def test_the_last_keeper_is_ended_and_nothing_else(world, argv, ended):
    w = world()
    old = w.run(*argv)
    w.k.pidfile.parent.mkdir()
    w.k.pidfile.write_text(f"{old}\n")
    w.k.start()
    assert bool(w.ended) is ended and w.k.pidfile.read_text() == str(os.getpid())
    w.k.release()
    assert not w.k.pidfile.exists()


def test_the_last_keepers_call_ears_are_ended_and_replaced(world):
    """Found on Windows: a keeper ended by force left its call-ears, and the next stood aside for it."""
    w = world(EARS_CALLS="1", conf={"input": "none here"})
    old = w.run("python.exe", "C:\\x\\keeper\\call-ears")
    w.k.calls_pidfile.parent.mkdir()
    w.k.calls_pidfile.write_text(str(old))
    w.k.start()
    w.ticks(2)
    assert w.ended == [(old, False)] and len(w.started) == 1


# -- the same answers as the shell keeper -------------------------------------------------------

def _region(name: str) -> str:
    s = SH.read_text(encoding="utf-8")
    return s[s.index(f"# --- {name}:"):s.index(f"# --- end {name} ---")]


@bash_only
def test_every_subject_is_the_shell_keepers():
    now = int(time.time())
    cases = [(ch, c, d, dev) for ch in ("room", "speakers")
             for c, d in (("model", "/x"), ("stt", "500"), ("stt", "?"), ("beat", "since 17:02"), ("beat", ""),
                          ("zeros", "4 beats of peak 0"), ("cover", "20"), ("speech", "6"),
                          ("probe", "a long detail that has to be cut: somewhere"), ("probe", ""))
             for dev in ("", "Mic", "A Microphone With A Very Long Name")]
    script = _region("deaf") + "\n" + "\n".join(
        f"deaf_subject '{ch}' '{c}' '{d}' '{dev}'; deaf_recovered_subject '{ch}' '{dev}'" for ch, c, d, dev in cases)
    script = f'date() {{ command date -d "@{now}" "$@"; }}\n' + script
    got = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60).stdout.splitlines()
    want = [x for ch, c, d, dev in cases
            for x in (deaf.subject(ch, c, d, dev, now), deaf.recovered_subject(ch, dev, now))]
    assert got == want and all(len(s) <= 64 and s.endswith("EOM") for s in want)


@bash_only
def test_every_row_means_what_it_means_to_the_shell_keeper(tmp_path):
    whys = [None, 5, "no audio (0% of the line covered)", "words in the line, no speech found (80% of the line covered)",
            "no signal: zeros (100% of the line covered)", "in the future"]
    cover = [{"kind": k, "text": t, "device": "M", **({"why": y} if y is not None else {}), **more}
             for k in ("turn", "partial") for t in ("one", "two words", "") for y in whys
             for more in ({}, {"cover": 0}, {"cover": 0.5}, {"speaker": "silent"}, {"mouth_utt": "u"}, {"leg": 1})]
    stops = [{"kind": "event", "event": "listen-stopped", "reason": r, "error": e} for r in ("error", "stop") for e in (
        "STT failed 3 times: http://h:443/x 503 no", "STT failed: http://h:500/", "STT failed", "other 500", None)]
    (tmp_path / "s").write_text("".join(json.dumps(r) + "\n" for r in cover))
    (tmp_path / "h").write_text("".join(json.dumps(r) + "\n" for r in stops))
    out = subprocess.run(["bash", "-c", _region("heard") + f"\nheard_events '{tmp_path}/h' 0 '{tmp_path}/s' 0"],
                         capture_output=True, text=True, timeout=60, env={**os.environ, "STATE_DIR": "x"}).stdout
    lines = [x.split("\t") for x in out.splitlines()]
    assert [int(x[1]) for x in lines if x[0] == "spk"] == [c for r in cover if (c := rows.coverage(r)) is not None]
    said = [(x[4], x[5]) for x in lines if x[0] == "stopped"]
    failed = [rows.stt_failed(r) for r in stops]
    assert len(said) == len(stops)
    assert [code if why == "stt" else None for why, code in said] == [f and f.replace("?", "-") for f in failed]


# -- real processes -----------------------------------------------------------------------------

STAND_IN = """import os, sys, time
stop = sys.argv[sys.argv.index("--stop-file") + 1]
end = time.time() + 60
while time.time() < end and not (os.path.exists(stop) and "obeys" in sys.argv): time.sleep(0.05)
"""


@pytest.mark.parametrize("obeys", [True, False])
def test_a_real_capture_is_found_and_stopped(tmp_path, obeys):
    """By its real command line, with spaces in the device's name; by its stop file, else by force."""
    env = {"EARS_RUN": str(tmp_path), "EARS_LOG_DIR": str(tmp_path), "EARS_HEARD_DIR": str(tmp_path),
           "EARS_STOP_WAIT": "10" if obeys else "0.5", "EARS_TERM_WAIT": "5", "AUDIO_DEVICES_FILE": str(tmp_path / "d"),
           "EARS_SESSION": f"t-{os.getpid()}-{obeys}"}
    k = loop.Keeper(env=env, snapshot=lambda: None)
    argv = k.capture_argv("Jabra Evolve2 65 (2- USB)", tmp_path / f"{loop.STOP_NAME}1")
    child = k.spawn([argv[0], "-c", STAND_IN, *argv[2:], "obeys" if obeys else "ignores"], "log")
    mine = lambda: [p for p in k.captures() if loop.flag(p.argv, "--session") == env["EARS_SESSION"]]  # noqa: E731
    try:
        for _ in range(100):
            k.look()
            if mine():
                break
            time.sleep(0.05)
        (p,) = mine()                          # one, though a venv on Windows runs two processes
        assert loop.flag(p.argv, "--device") == "Jabra Evolve2 65 (2- USB)"
        assert k.stop(p, "capture")
        child.wait(10)
        k.look()
        assert not mine()
    finally:
        child.kill()


def test_a_launcher_whose_python_has_just_started_is_not_gone(world):
    """Found on Windows: the venv's launcher was seen first, then its child took its place."""
    w = world()
    w.deaf_to_stop = True
    launcher = w.table[-1] if w.capture() and w.k.look() is None else None
    assert w.k.room() == launcher
    w.table.append(launcher._replace(pid=launcher.pid + 1, ppid=launcher.pid))
    assert not w.k.gone(launcher.pid, 1)


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac runs the shell keeper")
def test_the_module_runs():
    got = subprocess.run([sys.executable, "-m", "ears.keeper", "--help"], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0 and "default input" in got.stdout
