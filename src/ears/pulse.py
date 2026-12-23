"""pulse - the Linux audio device layer: PulseAudio (or PipeWire's pulse server) via ``pactl``.

On macOS the keeper and its readers ask Core Audio: ``keeper/input-watch.swift`` writes the
audio devices file (docs/audio-devices.md), and ``SwitchAudioSource`` names and sets the
default output. On Linux this module stands in for both, with nothing but ``pactl``:

- :func:`snapshot` reads the devices and the defaults, in the SAME shape input-watch writes
  (``default_input``, ``default_output``, ``inputs``, ``outputs``; each device
  ``{"name", "uid", "transport"}``). ``name`` is pactl's description (what a person reads,
  as Core Audio's device name is), ``uid`` pactl's sink or source name (stable, as a Core
  Audio UID is). Monitor sources (a sink's loopback) are not inputs.
- ``python -m ears.pulse watch [STATE_FILE] [--json JSON_FILE]`` is the watcher: input-watch's
  modes (``--once``, ``--fixture``), its files, its write-on-change, its 30 s backstop and
  re-assert, and its refusal (exit 3) to let a one-shot replace a live writer's file. It
  listens with ``pactl subscribe`` instead of Core Audio listeners.
- ``python -m ears.pulse sas ...`` answers the three ``SwitchAudioSource`` calls the keeper
  makes (``-c``, ``-a``, ``-s NAME``, each with ``-t input|output``), so the keeper's shell
  keeps one shape on both systems.
- ``has-input NAME`` (``keeper/has-input.sh``), and the default output's name, volume and
  mute for ``mouth devices`` (:mod:`mouth.coreaudio`).

``pactl -f json`` (PulseAudio 16, and 15.99 as Ubuntu 22.04 ships it) is asked first; a pactl
without it is read in its text form. Every reader returns None on any failure: unknown,
never an error. Read-only, except ``sas -s`` and ``set_default``, which set the default.
"""

from __future__ import annotations

import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional
from sessionplatform import procs

PACTL_TIMEOUT_S = 5.0
COALESCE_S = 0.1     # one burst of pactl events becomes one read, 100 ms after the last of it
BACKSTOP_S = 30.0    # a missed event is at most this wrong; the own-file check runs as often

Runner = Callable[[list], Optional[str]]


def audio_os(environ=None) -> str:
    """``Darwin``, ``Linux`` or ``Windows`` (or another ``uname -s``): which audio path to take.
    ``EARS_AUDIO_OS`` wins; else this Python's platform, as ``uname -s`` names it."""
    v = str((os.environ if environ is None else environ).get("EARS_AUDIO_OS") or "").strip()
    if v:
        return v
    return {"darwin": "Darwin", "linux": "Linux", "win32": "Windows"}.get(sys.platform, sys.platform)


def run_pactl(args: list, timeout: float = PACTL_TIMEOUT_S) -> Optional[str]:
    """pactl's stdout, or None: no pactl, no server, a non-zero exit, or no answer in time."""
    try:
        r = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


# --- parsing ---------------------------------------------------------------------------------

_BLOCK = re.compile(r"^(Sink|Source) #(\d+)\s*$")
_PROP = re.compile(r'^\s+([\w.\-]+) = "(.*)"\s*$')


def parse_text_list(text: str) -> list:
    """``pactl list sinks|sources`` in its text form, as the JSON form's dicts: ``name``,
    ``description``, ``monitor_of_sink`` (None when none), ``mute``, ``properties``.
    Only what this module reads."""
    out, cur, in_props = [], None, False
    for ln in text.splitlines():
        m = _BLOCK.match(ln)
        if m:
            cur = {"index": int(m.group(2)), "properties": {}}
            out.append(cur)
            in_props = False
            continue
        if cur is None:
            continue
        s = ln.strip()
        if ln.startswith("\t") and not ln.startswith("\t\t"):
            in_props = s == "Properties:"
            key, _, val = s.partition(": ")
            if key == "Name":
                cur["name"] = val
            elif key == "Description":
                cur["description"] = val
            elif key == "Monitor of Sink":
                cur["monitor_of_sink"] = None if val in ("n/a", "") else val
            elif key == "Mute":
                cur["mute"] = val == "yes"
            continue
        if in_props:
            p = _PROP.match(ln)
            if p:
                cur["properties"][p.group(1)] = p.group(2)
    return [d for d in out if d.get("name")]


def parse_info(text: str) -> dict:
    """``pactl info`` (text form) -> {"sink": default sink name, "source": default source name}."""
    got = {}
    for ln in text.splitlines():
        k, _, v = ln.partition(": ")
        if k.strip() == "Default Sink":
            got["sink"] = v.strip()
        elif k.strip() == "Default Source":
            got["source"] = v.strip()
    return got


def list_raw(kind: str, pactl: Optional[Runner] = None) -> Optional[list]:
    """pactl's sinks (KIND ``sinks``) or sources (``sources``), JSON form first. None: unknown."""
    pactl = pactl or run_pactl
    text = pactl(["-f", "json", "list", kind])
    if text is not None:
        try:
            got = json.loads(text)
            if isinstance(got, list):
                return [d for d in got if isinstance(d, dict) and isinstance(d.get("name"), str)]
        except ValueError:
            pass
    text = pactl(["list", kind])
    return None if text is None else parse_text_list(text)


def is_monitor(raw: dict) -> bool:
    """A SOURCE that is a sink's monitor: what the sink plays, looped back, never a microphone.
    The text form says ``Monitor of Sink: NAME``; the JSON form puts the sink's name in the
    source's ``monitor_source`` (empty on a real input); both say ``device.class`` monitor."""
    props = raw.get("properties") or {}
    return (props.get("device.class") == "monitor"
            or any(isinstance(raw.get(k), str) and raw[k] not in ("", "n/a")
                   for k in ("monitor_of_sink", "monitor_source"))
            or str(raw.get("name", "")).endswith(".monitor"))


_BUS = {"usb": "usb", "bluetooth": "bluetooth", "pci": "pci", "firewire": "firewire",
        "thunderbolt": "thunderbolt", "hdmi": "hdmi"}
_VIRTUAL_DRIVERS = ("null", "rdp", "virtual", "remap", "loopback", "combine", "tunnel")


def transport(raw: dict) -> str:
    """The schema's transport for a pactl device. ``builtin`` = form factor internal (a
    laptop's own mic and speakers); then the bus; a null, RDP (WSLg) or remap device, or one
    of class ``abstract``, is ``virtual``; else ``unknown``."""
    props = raw.get("properties") or {}
    if props.get("device.form_factor") == "internal":
        return "builtin"
    port = " ".join(str(props.get(k, "")) for k in ("device.profile.name", "device.profile.description"))
    if "hdmi" in port.lower():
        return "hdmi"
    bus = str(props.get("device.bus", "")).lower()
    if bus in _BUS:
        return _BUS[bus]
    if props.get("device.api") == "bluez5" or str(raw.get("name", "")).startswith("bluez_"):
        return "bluetooth"
    driver = str(raw.get("driver", "")).lower()
    if props.get("device.class") == "abstract" or any(v in driver for v in _VIRTUAL_DRIVERS):
        return "virtual"
    return "unknown"


def device(raw: dict) -> dict:
    """One device as the audio devices file has it."""
    name = raw.get("description") or (raw.get("properties") or {}).get("device.description") \
        or raw.get("name")
    return {"name": str(name), "uid": raw.get("name"), "transport": transport(raw)}


def _key(d: dict) -> tuple:
    return (d["name"], d["uid"] or "")


def snapshot(pactl: Optional[Runner] = None) -> Optional[dict]:
    """The devices file's content (no stamps), or None when pactl cannot be asked."""
    pactl = pactl or run_pactl
    sinks, sources = list_raw("sinks", pactl), list_raw("sources", pactl)
    info = pactl(["info"])
    if sinks is None or sources is None or info is None:
        return None
    defaults = parse_info(info)

    def default(raws: list, name: Optional[str]) -> Optional[dict]:
        hit = next((r for r in raws if r.get("name") == name), None) if name else None
        return device(hit) if hit else None

    return {"default_input": default(sources, defaults.get("source")),
            "default_output": default(sinks, defaults.get("sink")),
            "inputs": sorted((device(r) for r in sources if not is_monitor(r)), key=_key),
            "outputs": sorted((device(r) for r in sinks), key=_key)}


# --- the questions SwitchAudioSource and system_profiler answer on a Mac ---------------------

def names(kind: str, pactl: Optional[Runner] = None) -> Optional[list]:
    """Every output (KIND ``output``) or input (``input``) name, sorted, unique; None: unknown."""
    s = snapshot(pactl)
    if s is None:
        return None
    return sorted({d["name"] for d in s["outputs" if kind == "output" else "inputs"]})


def current(kind: str, pactl: Optional[Runner] = None) -> Optional[str]:
    """The default output's (or input's) name, or None."""
    s = snapshot(pactl)
    d = s and s["default_output" if kind == "output" else "default_input"]
    return d["name"] if d else None


def set_default(kind: str, name: str, pactl: Optional[Runner] = None) -> bool:
    """Make NAME (a description, or a pactl name) the default output (or input). False when no
    such device, or pactl says no."""
    pactl = pactl or run_pactl
    raws = list_raw("sinks" if kind == "output" else "sources", pactl) or []
    hit = next((r for r in raws if device(r)["name"] == name), None) \
        or next((r for r in raws if r.get("name") == name), None)
    if hit is None:
        return False
    verb = "set-default-sink" if kind == "output" else "set-default-source"
    return pactl([verb, hit["name"]]) is not None


def has_input(name: str, pactl: Optional[Runner] = None) -> bool:
    """Is there an input (not a monitor) called NAME? Description or pactl name, exact."""
    raws = list_raw("sources", pactl) or []
    return any(not is_monitor(r) and name in (device(r)["name"], r.get("name")) for r in raws)


def default_output_name(pactl: Optional[Runner] = None) -> Optional[str]:
    try:
        return current("output", pactl)
    except Exception:
        return None


def default_input_name(pactl: Optional[Runner] = None) -> Optional[str]:
    try:
        return current("input", pactl)
    except Exception:
        return None


_PERCENT = re.compile(r"(\d+)%")


def output_volume(pactl: Optional[Runner] = None) -> Optional[float]:
    """The default sink's volume, 0.0 to 1.0 (the mean of its channels, clamped), or None."""
    pactl = pactl or run_pactl
    try:
        text = pactl(["get-sink-volume", "@DEFAULT_SINK@"])
        if text is None:
            return None
        first = text.split("balance")[0]
        vals = [int(p) for p in _PERCENT.findall(first)]
        if not vals:
            return None
        return max(0.0, min(1.0, sum(vals) / len(vals) / 100.0))
    except Exception:
        return None


def output_muted(pactl: Optional[Runner] = None) -> Optional[bool]:
    """True if the default sink is muted, False if not, None if unknown."""
    pactl = pactl or run_pactl
    try:
        text = pactl(["get-sink-mute", "@DEFAULT_SINK@"])
        if text is None:
            return None
        v = text.strip().rpartition(":")[2].strip().lower()
        return True if v == "yes" else False if v == "no" else None
    except Exception:
        return None


# --- the watcher: input-watch's contract, from pactl -----------------------------------------

def _ms(t: float) -> float:
    return round(t, 3)


def _encode(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def _alive(pid: int) -> bool:
    try:
        procs.probe(pid)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _file_pid(path: str) -> Optional[int]:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    p = d.get("pid") if isinstance(d, dict) else None
    return p if type(p) is int and p > 0 else None


def _note(s: str) -> None:
    print(f"input-watch: {s}", file=sys.stderr, flush=True)


class Writer:
    """input-watch's writer: both files, atomically, each only on its own change."""

    def __init__(self, json_path: Optional[str], state_path: Optional[str]):
        self.json_path, self.state_path = json_path, state_path
        self.me = os.getpid()
        self.started_at = _ms(time.time())
        self.seq = 0
        self.failed = False
        self.current: Optional[dict] = None
        self.last_content: Optional[bytes] = None
        self.last_legacy: Optional[str] = None

    def _atomic(self, data: bytes, path: str) -> bool:
        tmp = f"{path}.tmp.{self.me}"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
            try:
                if hasattr(os, "fchmod"):       # not on Windows before Python 3.13
                    os.fchmod(fd, 0o644)
                os.write(fd, data)
            finally:
                os.close(fd)
            os.replace(tmp, path)            # over the old file, on Windows too
            return True
        except OSError as e:
            _note(f"cannot write {path}: {e.strerror or e}")
            try:
                os.unlink(tmp)
            except OSError:
                pass
            self.failed = True
            return False

    def _write_json(self, s: dict) -> bool:
        obj = dict(s, version=1, writer="input-watch", pid=self.me, started_at=self.started_at,
                   written_at=_ms(time.time()), seq=self.seq + 1)
        if not self._atomic(_encode(obj), self.json_path):
            return False
        self.seq += 1
        return True

    @staticmethod
    def legacy(s: dict) -> str:
        di = s["default_input"]["name"] if s["default_input"] else ""
        return "\n".join([di] + sorted({d["name"] for d in s["inputs"]})) + "\n"

    def say(self, s: dict) -> None:
        di = s["default_input"]["name"] if s["default_input"] else ""
        do = s["default_output"]["name"] if s["default_output"] else ""
        print(f"default: {di} | inputs: {', '.join(sorted({d['name'] for d in s['inputs']}))}"
              f" | default out: {do} | outputs: {', '.join(d['name'] for d in s['outputs'])}",
              flush=True)

    def apply(self, s: dict) -> None:
        s = {"default_input": s.get("default_input"), "default_output": s.get("default_output"),
             "inputs": sorted(s.get("inputs") or [], key=_key),
             "outputs": sorted(s.get("outputs") or [], key=_key)}
        self.current = s
        wrote = False
        if self.json_path:
            key = _encode(s)
            if key != self.last_content and self._write_json(s):
                self.last_content, wrote = key, True
        text = self.legacy(s)
        if text != self.last_legacy:
            if self.state_path:
                if self._atomic(text.encode(), self.state_path):
                    self.last_legacy, wrote = text, True
            else:
                self.last_legacy, wrote = text, True
        if wrote:
            self.say(s)

    def refuse_stray(self) -> None:
        if not self.json_path:
            return
        other = _file_pid(self.json_path)
        if other is not None and other != self.me and _alive(other):
            _note(f"REFUSED: {self.json_path} is written by live pid {other}; "
                  "a one-shot never replaces a live writer's file")
            sys.exit(3)

    def reassert(self) -> None:
        if not self.json_path or self.current is None or self.last_content is None:
            return
        on_disk = _file_pid(self.json_path)
        if on_disk == self.me:
            return
        if on_disk is not None and _alive(on_disk):
            _note(f"{self.json_path} names live pid {on_disk}, not this one ({self.me}); re-asserting it")
        if self._write_json(self.current):
            self.say(self.current)


def _fixture_device(v, step: int):
    if v is None:
        return None
    if not isinstance(v, dict) or not isinstance(v.get("name"), str) or not isinstance(v.get("transport"), str):
        _usage(f"fixture step {step}: a device needs a string name and transport")
    u = v.get("uid")
    if u is not None and not isinstance(u, str):
        _usage(f"fixture step {step}: uid is a string or null")
    return {"name": v["name"], "uid": u, "transport": v["transport"]}


def _usage(why: str):
    _note(why)
    _note("usage: python -m ears.pulse watch [STATE_FILE] [--json JSON_FILE]"
          " | --once --json JSON_FILE [STATE_FILE] | --fixture STEPS.json --json JSON_FILE [STATE_FILE]")
    sys.exit(2)


def _fixture(w: Writer, path: str) -> int:
    try:
        steps = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        steps = None
    if not isinstance(steps, list):
        _usage(f"--fixture {path}: not a JSON array")
    w.refuse_stray()
    for n, step in enumerate(steps):
        if not isinstance(step, dict):
            _usage(f"fixture step {n}: not an object")
        if step.get("reassert") is True:
            w.reassert()
        elif "foreign" in step:
            if step["foreign"] is not None:
                w._atomic(_encode(step["foreign"]), w.json_path)
            else:
                try:
                    os.unlink(w.json_path)
                except OSError:
                    pass
        else:
            for k in ("inputs", "outputs"):
                if not isinstance(step.get(k), list):
                    _usage(f"fixture step {n}: {k} is a list")
            w.apply({"default_input": _fixture_device(step.get("default_input"), n),
                     "default_output": _fixture_device(step.get("default_output"), n),
                     "inputs": [d for d in (_fixture_device(x, n) for x in step["inputs"]) if d],
                     "outputs": [d for d in (_fixture_device(x, n) for x in step["outputs"]) if d]})
    return 1 if w.failed else 0


def _relevant(line: str) -> bool:
    """A ``pactl subscribe`` line that can change a device or a default."""
    return any(f"on {k}" in line for k in ("sink #", "source #", "server", "card #"))


def _daemon(w: Writer, pactl: Optional[Runner] = None) -> int:
    s = snapshot(pactl)
    if s is None:
        _note("pactl answered nothing: no PulseAudio (or PipeWire pulse) server")
        return 1
    w.apply(s)
    # the keeper stops the watcher with SIGTERM: exit through `finally`, so `pactl subscribe` goes too
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    sub = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                           text=True, bufsize=1)
    pending_at: Optional[float] = None
    next_backstop = time.monotonic() + BACKSTOP_S
    try:
        while True:
            now = time.monotonic()
            wait = next_backstop - now
            if pending_at is not None:
                wait = min(wait, pending_at - now)
            r, _, _ = select.select([sub.stdout], [], [], max(0.0, wait))
            if r:
                line = sub.stdout.readline()
                if not line:
                    _note("pactl subscribe ended")
                    return 1
                if _relevant(line):
                    pending_at = time.monotonic() + COALESCE_S
                continue
            now = time.monotonic()
            if pending_at is not None and now >= pending_at:
                pending_at = None
                got = snapshot(pactl)
                if got is not None:
                    w.apply(got)
            if now >= next_backstop:
                got = snapshot(pactl)
                if got is not None:
                    w.apply(got)
                w.reassert()
                next_backstop = now + BACKSTOP_S
    finally:
        sub.kill()


def watch(argv: list, pactl: Optional[Runner] = None) -> int:
    state = json_path = fixture = None
    once, positional, i = False, [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("--json", "--fixture"):
            if i + 1 >= len(argv):
                _usage(f"{a} needs a value")
            i += 1
            if a == "--json":
                json_path = argv[i]
            else:
                fixture = argv[i]
        elif a == "--once":
            once = True
        elif a.startswith("--"):
            _usage(f"unknown option {a}")
        else:
            positional.append(a)
        i += 1
    if len(positional) > 1:
        _usage("one STATE_FILE at most")
    state = positional[0] if positional else None
    if once and fixture:
        _usage("--once and --fixture are two modes; pick one")
    if (once or fixture) and not json_path:
        _usage("--once and --fixture need --json")
    w = Writer(json_path, state)
    if fixture:
        return _fixture(w, fixture)
    if once:
        w.refuse_stray()
        s = snapshot(pactl)
        if s is None:
            _note("pactl answered nothing: no PulseAudio (or PipeWire pulse) server")
            return 1
        w.apply(s)
        return 1 if w.failed else 0
    return _daemon(w, pactl)


def sas(argv: list, pactl: Optional[Runner] = None) -> int:
    """SwitchAudioSource's ``-c``, ``-a`` and ``-s NAME``, each with ``-t input|output``
    (output when no ``-t``): the three the keeper and ``keeper/speak`` make."""
    kind, mode, name, i = "output", None, None, 0
    while i < len(argv):
        a = argv[i]
        if a == "-t" and i + 1 < len(argv):
            kind = argv[i + 1]
            i += 1
        elif a in ("-c", "-a"):
            mode = a
        elif a == "-s" and i + 1 < len(argv):
            mode, name = "-s", argv[i + 1]
            i += 1
        else:
            print(f"sas: unknown argument {a}", file=sys.stderr)
            return 2
        i += 1
    if kind not in ("input", "output") or mode is None:
        print("usage: python -m ears.pulse sas (-c | -a | -s NAME) [-t input|output]", file=sys.stderr)
        return 2
    if mode == "-c":
        got = current(kind, pactl)
        if got is None:
            return 1
        print(got)
        return 0
    if mode == "-a":
        got = names(kind, pactl)
        if got is None:
            return 1
        for n in got:
            print(n)
        return 0
    if set_default(kind, name, pactl):
        print(f'{kind} audio device set to "{name}"')
        return 0
    print(f'sas: no {kind} device called "{name}"', file=sys.stderr)
    return 1


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "watch":
        return watch(rest)
    if cmd == "sas":
        return sas(rest)
    if cmd == "has-input" and len(rest) == 1:
        return 0 if has_input(rest[0]) else 1
    if cmd == "inputs":
        got = names("input")
        if got is None:
            return 1
        print("\n".join(got))
        return 0
    if cmd == "snapshot":
        s = snapshot()
        if s is None:
            return 1
        print(json.dumps(s, indent=2, sort_keys=True))
        return 0
    print("usage: python -m ears.pulse {watch|sas|has-input NAME|inputs|snapshot} ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
