"""The Linux audio device layer (src/ears/pulse.py): pactl in, the audio devices file's shape out.

FAKES ONLY: every pactl answer here is a fixture (tests/fixtures/pactl/: ``laptop``, a made-up
laptop with built-in, Bluetooth, HDMI and USB devices; ``wslg``, the shapes WSLg's PulseAudio
gives, its RDP sink and source). Python reads them through a fake runner; the shell paths
(keeper/has-input.sh, keeper/speak's and the keeper's SwitchAudioSource, the watcher) run
tests/fixtures/fake_pactl.py as ``pactl`` on PATH, in a copy of the fixture folder. No sound
server is asked and no default is changed.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ears import mic_check, pulse

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "pactl"
FAKE = ROOT / "tests" / "fixtures" / "fake_pactl.py"
SCHEMA = json.loads((ROOT / "docs" / "audio-devices.schema.json").read_text())


def runner(name: str, *, json_ok: bool = True, calls: list | None = None):
    """A pactl stand-in reading tests/fixtures/pactl/NAME, as fake_pactl.py does."""
    d = FIX / name

    def run(args):
        if calls is not None:
            calls.append(list(args))
        if args[:2] == ["-f", "json"]:
            f = d / f"{args[3]}.json"
            return f.read_text() if json_ok and f.exists() else None
        if args[0] == "list":
            f = d / f"{args[1]}.txt"
            return f.read_text() if f.exists() else None
        if args == ["info"]:
            return (d / "info.txt").read_text()
        if args[0] == "get-sink-volume":
            return (d / "volume.txt").read_text()
        if args[0] == "get-sink-mute":
            return (d / "mute.txt").read_text()
        if args[0].startswith("set-default-"):
            return ""
        return None
    return run


def dev(name, uid, transport):
    return {"name": name, "uid": uid, "transport": transport}


BUILTIN_OUT = dev("Built-in Audio Analog Stereo", "alsa_output.pci-0000_00_1f.3.analog-stereo", "builtin")
BUILTIN_IN = dev("Built-in Audio Analog Stereo", "alsa_input.pci-0000_00_1f.3.analog-stereo", "builtin")
BUDS_OUT = dev("Test Buds", "bluez_sink.AA_BB_CC_DD_EE_FF.a2dp_sink", "bluetooth")
BUDS_IN = dev("Test Buds", "bluez_source.AA_BB_CC_DD_EE_FF.handsfree_head_unit", "bluetooth")
HDMI = dev("HDA NVidia Digital Stereo (HDMI)", "alsa_output.pci-0000_01_00.1.hdmi-stereo", "hdmi")
USB = dev("USB Podcast Mic", "usb_mic", "usb")
RDP_OUT = dev("RDP Sink", "RDPSink", "virtual")
RDP_IN = dev("RDP Source", "RDPSource", "virtual")


# --- the snapshot: the same shape input-watch writes ------------------------------------------

def test_a_laptop_reads_as_input_watch_would_write_it():
    s = pulse.snapshot(runner("laptop"))
    assert s == {"default_input": BUILTIN_IN, "default_output": BUDS_OUT,
                 "inputs": [BUILTIN_IN, BUDS_IN, USB],          # the monitor is not an input
                 "outputs": [BUILTIN_OUT, HDMI, BUDS_OUT]}


@pytest.mark.parametrize("json_ok", [True, False], ids=["json", "text"])
def test_wslg_reads_the_same_from_json_and_from_text(json_ok):
    """pactl 15 has no ``-f json``: its text form gives the same snapshot."""
    s = pulse.snapshot(runner("wslg", json_ok=json_ok))
    assert s == {"default_input": RDP_IN, "default_output": RDP_OUT,
                 "inputs": [RDP_IN], "outputs": [RDP_OUT]}


def test_no_pactl_is_unknown_not_empty():
    assert pulse.snapshot(lambda args: None) is None
    assert pulse.names("output", lambda args: None) is None
    assert pulse.current("output", lambda args: None) is None


def test_text_parser_reads_monitors_and_properties():
    raws = pulse.parse_text_list((FIX / "wslg" / "sources.txt").read_text())
    assert [r["name"] for r in raws] == ["RDPSink.monitor", "RDPSource"]
    assert raws[0]["monitor_of_sink"] == "RDPSink" and raws[1]["monitor_of_sink"] is None
    assert raws[1]["properties"]["device.class"] == "abstract"
    assert [pulse.is_monitor(r) for r in raws] == [True, False]


# --- the SwitchAudioSource questions -----------------------------------------------------------

def test_sas_names_the_current_and_every_output_and_input(capsys):
    r = runner("laptop")
    assert pulse.sas(["-c", "-t", "output"], r) == 0
    assert pulse.sas(["-a", "-t", "output"], r) == 0
    assert pulse.sas(["-c", "-t", "input"], r) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Test Buds",
        "Built-in Audio Analog Stereo", "HDA NVidia Digital Stereo (HDMI)", "Test Buds",
        "Built-in Audio Analog Stereo"]


@pytest.mark.parametrize("name", ["Built-in Audio Analog Stereo",
                                  "alsa_output.pci-0000_00_1f.3.analog-stereo"])
def test_sas_sets_by_description_or_by_pactl_name(name):
    calls = []
    assert pulse.sas(["-t", "output", "-s", name], runner("laptop", calls=calls)) == 0
    assert ["set-default-sink", "alsa_output.pci-0000_00_1f.3.analog-stereo"] in calls


def test_sas_refuses_a_device_that_is_not_there():
    calls = []
    assert pulse.sas(["-t", "output", "-s", "AirPods"], runner("laptop", calls=calls)) == 1
    assert not [c for c in calls if c[0].startswith("set-default")]


def test_has_input_never_counts_a_monitor():
    r = runner("laptop")
    assert pulse.has_input("USB Podcast Mic", r)
    assert pulse.has_input("usb_mic", r)
    assert not pulse.has_input("Monitor of Built-in Audio Analog Stereo", r)
    assert not pulse.has_input("HDA NVidia Digital Stereo (HDMI)", r)   # an output only


# --- volume and mute for `mouth devices` -----------------------------------------------------------

def test_volume_is_the_mean_of_the_channels_and_mute_is_read():
    assert pulse.output_volume(runner("laptop")) == pytest.approx(0.63)
    assert pulse.output_muted(runner("laptop")) is False
    assert pulse.output_volume(runner("wslg")) == 1.0
    assert pulse.output_muted(runner("wslg")) is True
    assert pulse.output_volume(lambda a: None) is None and pulse.output_muted(lambda a: None) is None


def test_mouth_coreaudio_asks_pactl_on_linux(monkeypatch):
    from mouth import coreaudio
    monkeypatch.setenv("EARS_AUDIO_OS", "Linux")
    monkeypatch.setattr(pulse, "run_pactl", runner("laptop"))
    assert coreaudio.default_output_name() == "Test Buds"
    assert coreaudio.default_input_name() == "Built-in Audio Analog Stereo"
    assert coreaudio.output_volume() == pytest.approx(0.63)
    assert coreaudio.output_muted() is False


def test_mouth_coreaudio_off_both_is_unknown(monkeypatch):
    from mouth import coreaudio
    monkeypatch.setenv("EARS_AUDIO_OS", "Plan9")
    assert coreaudio.default_output_name() is None and coreaudio.output_volume() is None


def test_mouth_coreaudio_override_wins_on_a_mac(monkeypatch):
    """On a Mac, EARS_AUDIO_OS=Plan9 must keep CoreAudio unasked too, not only off darwin.

    The Mac found this (CHECK 3, cause D): the switch chose the path for pactl only, so
    CoreAudio was still loaded there and answered with the Mac's real speakers."""
    from mouth import coreaudio
    monkeypatch.setenv("EARS_AUDIO_OS", "Plan9")
    monkeypatch.setattr(coreaudio.sys, "platform", "darwin")
    monkeypatch.setattr(coreaudio, "_libs", None)
    loaded = []
    monkeypatch.setattr(coreaudio.ctypes, "CDLL", lambda *a, **k: loaded.append(a) or (_ for _ in ()).throw(OSError("no")))
    assert coreaudio.default_output_name() is None and coreaudio.output_volume() is None
    assert loaded == []


# --- mic_check on Linux: the devices file, else pactl, never system_profiler -------------------

def test_mic_check_falls_back_to_pactl_on_linux(tmp_path, monkeypatch):
    monkeypatch.setenv("EARS_AUDIO_OS", "Linux")
    monkeypatch.setattr(pulse, "run_pactl", runner("laptop"))

    def no_profiler(timeout):
        raise AssertionError("system_profiler asked on Linux")
    got = mic_check.inputs(path=tmp_path / "absent.json", profiler=no_profiler)
    assert got == ["Built-in Audio Analog Stereo", "Test Buds", "USB Podcast Mic"]


# --- the watcher: input-watch's files and rules ----------------------------------------------

def _schema_ok(obj: dict) -> None:
    """The schema's required keys, no others, and each device's three fields (no jsonschema dep)."""
    assert set(obj) == set(SCHEMA["required"])
    assert obj["version"] == 1 and obj["writer"] == "input-watch"
    devs = [obj["default_input"], obj["default_output"], *obj["inputs"], *obj["outputs"]]
    enum = SCHEMA["$defs"]["device"]["properties"]["transport"]["enum"]
    for d in devs:
        if d is not None:
            assert set(d) == {"name", "uid", "transport"} and d["transport"] in enum


def _py_env(tmp_path: Path, fixture: str) -> dict:
    d = tmp_path / "pactl"
    shutil.copytree(FIX / fixture, d)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "pactl").write_text(f'#!/bin/sh\nexec {sys.executable!s} {str(FAKE)!r} "$@"\n')
    (bindir / "pactl").chmod(0o755)
    return dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", FAKE_PACTL_DIR=str(d),
                PYTHONPATH=str(ROOT / "src"))


def test_watch_once_writes_both_files(tmp_path):
    env = _py_env(tmp_path, "laptop")
    out, state = tmp_path / "devices.json", tmp_path / "input-watch.state"
    r = subprocess.run([sys.executable, "-m", "ears.pulse", "watch", str(state), "--once",
                        "--json", str(out)], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    obj = json.loads(out.read_text())
    _schema_ok(obj)
    assert obj["seq"] == 1 and obj["default_output"] == BUDS_OUT
    assert out.read_text().endswith("\n") and "\n" not in out.read_text()[:-1]
    assert state.read_text() == ("Built-in Audio Analog Stereo\n"
                                 "Built-in Audio Analog Stereo\nTest Buds\nUSB Podcast Mic\n")
    assert oct(out.stat().st_mode & 0o777) == "0o644"


def test_watch_once_refuses_a_live_writers_file(tmp_path):
    env = _py_env(tmp_path, "laptop")
    out = tmp_path / "devices.json"
    out.write_text(json.dumps({"version": 1, "pid": os.getpid()}) + "\n")   # this test: alive
    r = subprocess.run([sys.executable, "-m", "ears.pulse", "watch", "--once", "--json", str(out)],
                       env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 3 and "REFUSED" in r.stderr
    assert json.loads(out.read_text())["pid"] == os.getpid()


def test_watch_fixture_writes_on_change_only_and_reasserts(tmp_path):
    out = tmp_path / "devices.json"
    snap = {"default_input": RDP_IN, "default_output": RDP_OUT, "inputs": [RDP_IN], "outputs": [RDP_OUT]}
    steps = [snap, snap, {"foreign": None}, {"reassert": True},
             dict(snap, outputs=[RDP_OUT, BUDS_OUT])]
    (tmp_path / "steps.json").write_text(json.dumps(steps))
    r = subprocess.run([sys.executable, "-m", "ears.pulse", "watch", "--fixture",
                        str(tmp_path / "steps.json"), "--json", str(out)],
                       env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    obj = json.loads(out.read_text())
    _schema_ok(obj)
    assert obj["seq"] == 3                      # first write, the re-assert, the change: not the repeat
    assert obj["outputs"] == [RDP_OUT, BUDS_OUT]
    assert len(r.stdout.splitlines()) == 3


# --- the shell: has-input.sh, the keeper's SwitchAudioSource and inputs() on Linux ------------

def test_has_input_sh_asks_pactl_on_linux(tmp_path):
    env = dict(_py_env(tmp_path, "laptop"), EARS_AUDIO_OS="Linux", EARS_PY=sys.executable)
    sh = ROOT / "keeper" / "has-input.sh"
    assert subprocess.run(["bash", str(sh), "USB Podcast Mic"], env=env, timeout=30).returncode == 0
    assert subprocess.run(["bash", str(sh), "AirPods"], env=env, timeout=30).returncode == 1


KEEPER = ROOT / "keeper" / "ears-keeper.sh"


def _region(start: str, end: str) -> str:
    s = KEEPER.read_text()
    return s[s.index(start):s.index(end)]


def test_keeper_switchaudiosource_is_pactl_on_linux(tmp_path):
    """On Linux the keeper's three SwitchAudioSource calls go to ears.pulse (the shim region), and
    inputs() with no watcher asks pactl, never system_profiler."""
    env = _py_env(tmp_path, "laptop")
    script = "\n".join(["set -uo pipefail", f"PY={sys.executable!r}", "AUDIO_OS=Linux",
                        _region("# --- linux audio", "# --- end linux audio"),
                        "SwitchAudioSource -c -t output", "echo --",
                        "SwitchAudioSource -a -t output", "echo --",
                        "SwitchAudioSource -t output -s 'Built-in Audio Analog Stereo'; echo rc=$?",
                        "watching() { return 1; }",              # no watcher: the fallback read
                        _region("\ninputs() {", "\ndefault_input() {"), "inputs"])
    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = r.stdout.split("--\n")
    assert out[0] == "Test Buds\n"
    assert out[1] == "Built-in Audio Analog Stereo\nHDA NVidia Digital Stereo (HDMI)\nTest Buds\n"
    assert "rc=0" in out[2]
    assert out[2].splitlines()[-3:] == ["Built-in Audio Analog Stereo", "Test Buds", "USB Podcast Mic"]
    assert (tmp_path / "pactl" / "calls.log").read_text() == \
        "set-default-sink alsa_output.pci-0000_00_1f.3.analog-stereo\n"


def test_keeper_shim_stands_aside_on_a_mac(tmp_path):
    """AUDIO_OS Darwin (or unset, as every region test runs): no function shadows the real tool."""
    script = "\n".join(["set -uo pipefail", "AUDIO_OS=Darwin",
                        _region("# --- linux audio", "# --- end linux audio"),
                        "type -t SwitchAudioSource || echo none"])
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() in ("none", "file")   # a Mac's real SwitchAudioSource is a file


# --- the speech server probe on Linux: ss when there is no lsof, no launchd folders -----------

def test_port_holder_asks_ss_when_there_is_no_lsof(monkeypatch):
    from ears import speech

    def run(argv, timeout=10.0):
        if argv[0] == "lsof":
            return None                                       # not installed
        if argv[0] == "ss":
            assert argv == ["ss", "-ltnpH", "sport = :8880"]
            return subprocess.CompletedProcess(argv, 0, 'LISTEN 0 5 0.0.0.0:8880 0.0.0.0:* '
                                               'users:(("python",pid=2831,fd=26))\n', "")
        if argv[0] == "ps":
            return subprocess.CompletedProcess(argv, 0, "python -m kokoro_server\n", "")
        raise AssertionError(argv)
    monkeypatch.setattr(speech, "_run", run)
    h = speech.port_holder(8880)
    assert (h.pid, h.command, h.label) == (2831, "python -m kokoro_server", None)


def test_port_holder_with_lsof_and_no_listener_never_asks_ss(monkeypatch):
    from ears import speech
    asked = []

    def run(argv, timeout=10.0):
        asked.append(argv[0])
        return subprocess.CompletedProcess(argv, 1, "", "")
    monkeypatch.setattr(speech, "_run", run)
    assert speech.port_holder(8880) is None and asked == ["lsof"]


def test_off_macos_the_launchd_scan_finds_nothing_and_runs_no_launchctl(tmp_path, monkeypatch):
    """A Linux host has no ~/Library/LaunchAgents, /Library/LaunchAgents or LaunchDaemons: the
    scan is empty and never asks launchctl (the folders stand in at tmp paths that do not exist)."""
    from ears import speech
    monkeypatch.setattr(speech, "SYSTEM_AGENTS", tmp_path / "no-agents")
    monkeypatch.setattr(speech, "SYSTEM_DAEMONS", tmp_path / "no-daemons")

    def run(argv, timeout=10.0):
        raise AssertionError(f"ran {argv}")
    monkeypatch.setattr(speech, "_run", run)
    assert speech.loaded_jobs(tmp_path / "Library" / "LaunchAgents", {}) == ()
