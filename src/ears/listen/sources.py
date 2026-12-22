"""Audio sources for ``listen``: fixed-size 16 kHz mono int16 frames.

A source is opened, names itself (``name``: ``mic`` or ``file``) and its
``device``, and yields frames of exactly ``FRAME_SAMPLES`` samples until it
ends or is closed. The loop's clock is the audio itself (frames consumed x
frame length), so a source paced at real time runs the loop at wall time,
and an unpaced source runs a test in milliseconds.

This is listen's OWN capture. It does not use ``converse``'s recording path
(``tools/converse.py``); only ``sounddevice``, which both happen to use.
"""

from __future__ import annotations

import glob
import json
import os
import queue
import socket
import struct
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Iterator, Optional, Protocol

import numpy as np

from sessionplatform import localsock

from .. import envnames, portdev

SAMPLE_RATE = 16000
FRAME_MS = 30  # webrtcvad accepts 10, 20 or 30 ms frames
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480
FRAME_S = FRAME_MS / 1000.0
# A mic's close() waits this long for PortAudio, then the capture goes on.
CLOSE_WAIT_S = 2.0


class SourceError(RuntimeError):
    """The source cannot deliver audio (device gone, file unreadable)."""


class Source(Protocol):
    name: str  # "mic" or "file" (the line's `source`)
    device: str  # the line's `device`

    def frames(self) -> Iterator[np.ndarray]:
        ...

    def close(self) -> None:
        ...


class ArraySource:
    """Frames from an in-memory int16 array.

    ``realtime`` paces frame ``i`` to ``start + i * FRAME_S`` on the wall
    clock (catching up without sleeping if the consumer fell behind).
    ``tail_silence_s`` pads the end with silence frames (``None`` pads
    forever, as a quiet room would; ``0`` ends the source when the audio
    ends).
    """

    def __init__(
        self,
        samples: np.ndarray,
        *,
        name: str = "file",
        device: str = "array",
        realtime: bool = True,
        tail_silence_s: Optional[float] = None,
    ) -> None:
        samples = np.asarray(samples, dtype=np.int16).reshape(-1)
        pad = (-len(samples)) % FRAME_SAMPLES
        if pad:
            samples = np.concatenate([samples, np.zeros(pad, dtype=np.int16)])
        self._samples = samples
        self.name = name
        self.device = device
        self.realtime = realtime
        self.tail_silence_s = tail_silence_s
        self._closed = False

    @property
    def duration_s(self) -> float:
        return len(self._samples) / SAMPLE_RATE

    def frames(self) -> Iterator[np.ndarray]:
        start = time.monotonic()
        n_audio = len(self._samples) // FRAME_SAMPLES
        if self.tail_silence_s is None:
            n_total: Optional[int] = None
        else:
            n_total = n_audio + int(round(self.tail_silence_s / FRAME_S))
        silence = np.zeros(FRAME_SAMPLES, dtype=np.int16)
        i = 0
        while not self._closed and (n_total is None or i < n_total):
            if self.realtime:
                delay = start + i * FRAME_S - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            if i < n_audio:
                yield self._samples[i * FRAME_SAMPLES:(i + 1) * FRAME_SAMPLES]
            else:
                yield silence
            i += 1

    def close(self) -> None:
        self._closed = True


def load_wav(path: str | Path) -> np.ndarray:
    """Read a WAV as 16 kHz mono int16, converting channels/rate if needed."""
    path = Path(path).expanduser()
    try:
        with wave.open(str(path), "rb") as w:
            channels = w.getnchannels()
            width = w.getsampwidth()
            rate = w.getframerate()
            raw = w.readframes(w.getnframes())
    except (OSError, wave.Error) as exc:
        raise SourceError(f"cannot read WAV {path}: {exc}") from exc
    if width != 2:
        raise SourceError(f"{path}: only 16-bit PCM WAV is supported (got {8 * width}-bit)")
    data = np.frombuffer(raw, dtype=np.int16)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.int16)
    if rate != SAMPLE_RATE:
        data = _resample(data, rate)
    return data


def _resample(data: np.ndarray, rate: int) -> np.ndarray:
    from math import gcd

    from ..extras import need

    resample_poly = need("scipy.signal", "capture", "Resampling to 16 kHz").resample_poly

    g = gcd(rate, SAMPLE_RATE)
    out = resample_poly(data.astype(np.float32), SAMPLE_RATE // g, rate // g)
    return np.clip(out, -32768, 32767).astype(np.int16)


class FileSource(ArraySource):
    """``file:PATH.wav`` -- a WAV fed at real time (or unpaced, for tests).

    It ends when the WAV does (capture then stops with reason ``eof``).
    ``tail_silence_s`` pads that many seconds of silence after it first, as
    a room going quiet would; ``None`` pads forever.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        realtime: bool = True,
        tail_silence_s: Optional[float] = 0.0,
    ) -> None:
        self.path = Path(path).expanduser()
        super().__init__(
            load_wav(self.path),
            name="file",
            device=self.path.name,
            realtime=realtime,
            tail_silence_s=tail_silence_s,
        )


def _sd():
    """The ``sounddevice`` module, imported late: the one seam tests patch."""
    import sounddevice

    return sounddevice


def resolve_input_device(device: Optional[int | str] = None) -> tuple[Optional[int], str]:
    """``(index, name)`` of an input device, the name as ``sounddevice`` reports it.

    ``None`` is the system's default input (index ``None``: PortAudio's own
    default). An ``int`` (or all-digit string) is a device index. Any other
    string is a case-insensitive SUBSTRING of an input device's name
    (``--device C930e``); an exact name wins over a substring, and more than
    one substring match is an error that names them.
    """
    sd = _sd()
    try:
        if device is None:
            index = portdev.default(sd, "input")
            if index is None:
                return None, str(sd.query_devices(kind="input")["name"])
            if index < 0:
                raise SourceError("no default input device")
            return index, str(sd.query_devices(index)["name"])
        if isinstance(device, int) or (isinstance(device, str) and device.isdigit()):
            index = int(device)
            info = sd.query_devices(index)
            if int(info.get("max_input_channels", 1)) < 1:
                raise SourceError(f"device {index} ({info['name']!r}) has no input channels")
            return index, str(info["name"])
        inputs = [(i, str(d["name"])) for i, d in portdev.devices(sd) if int(d.get("max_input_channels", 0)) > 0]
    except SourceError:
        raise
    except Exception as exc:  # PortAudio raises ValueError/PortAudioError
        raise SourceError(f"no input device {device!r}: {exc}") from exc
    want = str(device).lower()
    exact = [(i, n) for i, n in inputs if n.lower() == want]
    if exact:
        return exact[0]
    matches = [(i, n) for i, n in inputs if want in n.lower()]
    if len(matches) == 1:
        return matches[0]
    names = ", ".join(repr(n) for _, n in (matches or inputs))
    if not matches:
        via_pulse = _pulse_source(want, inputs)
        if via_pulse is not None:
            return via_pulse
        raise SourceError(f"no input device matches {device!r}; inputs are: {names}")
    raise SourceError(f"{device!r} matches more than one input device: {names}")


def _pulse_source(want: str, inputs: list) -> Optional[tuple[int, str]]:
    """On Linux, a PulseAudio source WANT names (its description or its name, exact,
    else one substring; never a monitor), opened through PortAudio's ``pulse``
    device with PULSE_SOURCE set (libpulse reads it when the stream opens).
    ``(pulse's index, the source's description)``, or None."""
    pulse_index = next((i for i, n in inputs if n == "pulse"), None)
    if pulse_index is None:
        return None
    try:
        from ears import pulse

        if pulse.audio_os() != "Linux":
            return None
        raws = [r for r in (pulse.list_raw("sources") or []) if not pulse.is_monitor(r)]
    except Exception:  # no pactl, no server: PortAudio's own answer stands
        return None
    found = [(str(r.get("name")), pulse.device(r)["name"]) for r in raws]
    exact = [f for f in found if want in (f[0].lower(), f[1].lower())]
    hits = exact or [f for f in found if want in f[0].lower() or want in f[1].lower()]
    if len(hits) != 1:
        return None
    source, description = hits[0]
    os.environ["PULSE_SOURCE"] = source
    return pulse_index, description


def resolve_input_device_name(device: Optional[int | str] = None) -> str:
    """The input device's name as ``sounddevice`` reports it (e.g. ``airpods``)."""
    return resolve_input_device(device)[1]


#: How much audio the mic's callback takes at once. It is Python, so it waits for the interpreter
#: lock, and audio it is late for is lost with no overflow flagged. At one frame (30 ms) a busy
#: process lost 0.5 s in 3; at 100 ms almost none, for about 25 ms more delay (on a Mac).
MIC_BLOCK_MS = 100


class MicSource:
    """The microphone, through ``sounddevice``; input only, never output.

    Opens a 16 kHz mono int16 input stream if the device takes it, else the
    device's own rate, resampled to 16 kHz. A mic that delivers nothing for
    ``stall_s`` raises :class:`SourceError`, so a dead device ends the
    listen with reason ``error`` instead of looking like a silent room.
    """

    name = "mic"
    realtime = True  # stream time is wall time: the capture stamps audio_ts

    def __init__(self, device: Optional[int | str] = None, *, stall_s: float = 5.0,
                 close_wait_s: float = CLOSE_WAIT_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._device_arg, self.device = resolve_input_device(device)
        self.stall_s = stall_s
        self.close_wait_s = close_wait_s
        self.close_timed_out = False
        # Blocks PortAudio dropped because its callback ran late. Dropped audio does
        # not advance stream time, so after one every audio_ts reads early: the capture puts the
        # count on each heartbeat, so the lag it shows can be distrusted.
        self.input_overflows = 0
        # Audio can also be lost before PortAudio, with no overflow flagged. So the callback
        # compares what arrived with the time that passed: (first block's end, latest block's
        # end, samples since the first). One tuple, replaced whole: read from another thread.
        self._clock = clock
        self._tally: Optional[tuple[float, float, int]] = None
        self._q: "queue.Queue[np.ndarray]" = queue.Queue()
        self._stream = None
        self._rate = SAMPLE_RATE
        self._block_s = MIC_BLOCK_MS / 1000     # one queue item: a callback block, whatever its length
        self._closed = False

    def _open(self) -> None:
        sd = _sd()

        def callback(indata, frames, time_info, status):  # noqa: ARG001
            now, tally = self._clock(), self._tally
            self._tally = (now, now, 0) if tally is None else (tally[0], now, tally[2] + len(indata))
            if status and status.input_overflow:
                self.input_overflows += 1
            self._q.put(indata[:, 0].copy())

        last_exc: Optional[Exception] = None
        default_rate = int(sd.query_devices(self._device_arg, kind="input")["default_samplerate"])
        for rate in (SAMPLE_RATE, default_rate):
            blocksize = int(rate * MIC_BLOCK_MS / 1000)
            self._block_s = blocksize / rate
            self._rate, self._tally = rate, None  # each try counts its own blocks, at its own rate
            try:
                self._stream = sd.InputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    blocksize=blocksize,
                    device=self._device_arg,
                    callback=callback,
                    **portdev.stream_args(sd),
                )
                self._stream.start()
                return
            except Exception as exc:
                last_exc = exc
        raise SourceError(f"cannot open input device {self.device!r}: {last_exc}")

    @property
    def input_missing_s(self) -> Optional[float]:
        """Seconds of audio that should have arrived by the latest block and did not; None
        before the first block. Late audio counts until it comes, so one reading may be
        high: audio is lost when the readings stay up. The clock is monotonic, so a change
        of the wall clock or a sleep (both move ``lag_s``) does not show here."""
        tally = self._tally
        return None if tally is None else (tally[1] - tally[0]) - tally[2] / self._rate

    @property
    def input_queued_s(self) -> float:
        """Seconds of audio that arrived and wait for the frame loop: late, not missing."""
        return self._q.qsize() * self._block_s

    def frames(self) -> Iterator[np.ndarray]:
        self._open()
        buf = np.zeros(0, dtype=np.int16)
        while not self._closed:
            try:
                block = self._q.get(timeout=self.stall_s)
            except queue.Empty:
                if self._closed:
                    return
                raise SourceError(f"input device {self.device!r} delivered no audio for {self.stall_s:.0f}s")
            if self._rate != SAMPLE_RATE:
                block = _resample(block, self._rate)
            buf = np.concatenate([buf, block])
            while len(buf) >= FRAME_SAMPLES:
                yield buf[:FRAME_SAMPLES]
                buf = buf[FRAME_SAMPLES:]

    def close(self) -> None:
        """Abort the stream, not stop it, and wait at most ``close_wait_s``.

        ``stop()`` (``Pa_StopStream``) drains the stream, which an input does not need,
        and it can hang in PortAudio on a device that has gone. ``abort()``
        (``Pa_AbortStream``) drops what is buffered. Both run on a daemon thread. If they
        have not returned by ``close_wait_s``, the capture goes on without them, so its
        ``listen-stopped`` row is still written; the thread is left to PortAudio."""
        self._closed = True
        stream, self._stream = self._stream, None
        if stream is None:
            return

        def shut() -> None:
            # each step looked up inside its own try: a stream with no abort() still stops,
            # and still reaches close()
            for step in (lambda: (getattr(stream, "abort", None) or stream.stop)(), lambda: stream.close()):
                try:
                    step()
                except Exception:
                    pass

        t = threading.Thread(target=shut, name="mic-close", daemon=True)
        t.start()
        t.join(self.close_wait_s)
        if t.is_alive():
            self.close_timed_out = True
            print(f"ears capture: input device {self.device!r} did not close in {self.close_wait_s:.0f}s;"
                  " going on without it", file=sys.stderr, flush=True)


def call_socks() -> list[str]:
    """Every Delta bot's ear-leg socket. ``$EARS_CALL_SOCKS`` (split as PATH is)
    overrides the search of every bot root (:func:`bot_roots`), each
    ``[/<profile>]/call-ears.sock`` - the same places the mouth looks for
    ``call-mouth.sock``, so the two halves of a call pair up."""
    env = envnames.get("EARS_CALL_SOCKS")
    if env:
        return [p for p in env.split(os.pathsep) if p]
    return bot_socks("call-ears.sock")


# sessionphone's root, new and old (it moves under ~/.sessionkit): both under ~. keeper/phone_roots.py holds
# the stdlib twin of these four functions and these constants; tests/test_call_sock_search.py holds them equal.
PHONE_NEW_ROOT = os.path.join(".sessionkit", "phone", "state")
PHONE_OLD_ROOT = ".sessionphone"
# Where sessionphone publishes every bot's sockets: run/<bot>[.<profile>]/<name>,
# each a symlink to the socket the bot bound, wherever its root is. Under ~.
PHONE_RUN_ROOT = os.path.join(".sessionkit", "phone", "run")
# sessionphone's own home under ~: never an agent's bot, so the ~/.*/phone guess skips it.
PHONE_HOME = os.path.join(".sessionkit", "phone")


def _dedupe(paths: list[str]) -> list[str]:
    """``paths`` in order, each realpath once: the first spelling of a place wins."""
    seen: set[str] = set()
    out: list[str] = []
    for p in paths:
        real = os.path.realpath(p)
        if real not in seen:
            seen.add(real)
            out.append(p)
    return out


def phone_roots() -> list[str]:
    """sessionphone's root(s): ``[$SESSIONPHONE_ROOT]`` when it is set, alone; else
    ``~/.sessionkit/phone/state`` (new) then ``~/.sessionphone`` (old), deduped by
    realpath: for one release the old is a symlink to the new."""
    explicit = os.environ.get("SESSIONPHONE_ROOT")
    if explicit:
        return [os.path.expanduser(explicit)]
    home = os.path.expanduser("~")
    return _dedupe([os.path.join(home, PHONE_NEW_ROOT), os.path.join(home, PHONE_OLD_ROOT)])


def bot_roots() -> list[str]:
    """The dirs a Delta bot keeps its call sockets in, in this order, no place twice:

    - sessionphone's root(s) (:func:`phone_roots`);
    - ``$DC_ROOT`` when it is set (the caller's own);
    - each agent's own ``~/.<agent>/delta-chat``;
    - ``~/.sessionkit/phone/run``, where sessionphone publishes every bot's sockets as
      ``run/<bot>[.<profile>]/<name>``, each a symlink to the socket the bot bound,
      so it reaches a bot at any root;
    - the fallback guess until every bot runs a phone that publishes: each agent's
      ``~/.<agent>/phone`` (sessionphone's own ``~/.sessionkit/phone`` is not one).

    A socket reached by two of these (a ``run/`` symlink and its target) is counted
    once by :func:`bot_socks`, named by the earlier root."""
    home = os.path.expanduser("~")
    roots = phone_roots()
    dc = os.environ.get("DC_ROOT")
    if dc:
        roots.append(os.path.expanduser(dc))
    roots += sorted(glob.glob(os.path.join(glob.escape(home), ".*", "delta-chat")))
    roots.append(os.path.join(home, PHONE_RUN_ROOT))
    phone_home = os.path.realpath(os.path.join(home, PHONE_HOME))
    roots += sorted(p for p in glob.glob(os.path.join(glob.escape(home), ".*", "phone"))
                    if os.path.realpath(p) != phone_home)
    return _dedupe(roots)


def bot_socks(name: str) -> list[str]:
    """``name`` in every bot root and every profile dir under one, sorted; a socket
    reached by two spellings (the old root a symlink to the new) is counted once."""
    found: list[str] = []
    for root in bot_roots():
        found += sorted(glob.glob(os.path.join(glob.escape(root), name)))
        found += sorted(glob.glob(os.path.join(glob.escape(root), "*", name)))
    return sorted(_dedupe(found))


def _ask(path: str, header: dict, timeout: float = 2.0) -> tuple[socket.socket, dict, bytes]:
    """Connect, send one header line, read the reply line: (socket, reply, bytes after it)."""
    s = localsock.connect(path, timeout)
    s.sendall((json.dumps(header) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    line, _, rest = buf.partition(b"\n")
    return s, json.loads(line or b"{}"), rest


class CallSource:
    """``call`` or ``call:N`` -- a live Delta call, heard as a microphone.

    A call is a device that appears and disappears like AirPods, or like a
    new USB microphone: another ear.
    The Delta bot decodes the user's audio and serves it on its ear
    leg (``call-ears.sock``): 16 kHz mono int16, the same PCM a
    mic gives. This reads it into the same frames, so a call gets the same VAD,
    STT, rows (``source: call``, ``device: call:N``) and gates as the room.

    ``call`` takes the newest live call on any bot; ``call:N`` that call. It
    ends when the call does (the capture stops with reason ``eof``), and a call
    that sends nothing for ``stall_s`` raises :class:`SourceError`. The bot
    fills Opus silence (DTX) with silence frames, so a quiet caller is not a stall.
    """

    name = "call"
    realtime = True  # the bot sends frames as heard, DTX filled: stream time is wall time

    def __init__(self, call: Optional[int] = None, *, stall_s: float = 10.0,
                 socks: Optional[list[str]] = None) -> None:
        self.stall_s = stall_s
        self._sock: Optional[socket.socket] = None
        self._rest = b""
        self._closed = False
        self.ended: Optional[str] = None
        errors = []
        for path in (socks if socks is not None else call_socks()):
            try:
                s, probe, _ = _ask(path, {"probe": True})
                s.close()
            except (OSError, ValueError) as exc:
                errors.append(f"{path}: {exc}")
                continue
            calls = probe.get("calls") or []
            if (call is None and calls) or (call is not None and int(call) in calls):
                self.path = path
                self.call = int(call) if call is not None else int(calls[-1])
                self.device = f"call:{self.call}"
                return
            errors.append(f"{path}: live calls {calls}")
        want = f"call {call}" if call is not None else "a live call"
        raise SourceError(f"no ear leg has {want}" + (f" ({'; '.join(errors)})" if errors else " (no call-ears.sock found)"))

    def _open(self) -> None:
        s, reply, rest = _ask(self.path, {"call": self.call}, timeout=self.stall_s)
        if not reply.get("ok"):
            s.close()
            raise SourceError(f"{self.device}: {reply.get('error') or 'refused'}")
        if int(reply.get("rate", SAMPLE_RATE)) != SAMPLE_RATE:
            s.close()
            raise SourceError(f"{self.device}: rate {reply.get('rate')}, not {SAMPLE_RATE}")
        self._sock, self._rest = s, rest

    def _read(self, n: int) -> bytes:
        while len(self._rest) < n:
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                if self._closed:
                    return b""
                raise SourceError(f"{self.device} delivered no audio for {self.stall_s:.0f}s")
            except OSError:
                return b""
            if not chunk:
                return b""
            self._rest += chunk
        out, self._rest = self._rest[:n], self._rest[n:]
        return out

    def frames(self) -> Iterator[np.ndarray]:
        self._open()
        buf = np.zeros(0, dtype=np.int16)
        while not self._closed:
            head = self._read(5)
            if len(head) < 5:
                self.ended = self.ended or "eof"
                return
            kind, n = head[:1], struct.unpack(">I", head[1:])[0]
            payload = self._read(n) if n else b""
            if n and len(payload) < n:
                self.ended = self.ended or "eof"
                return
            if kind == b"E":
                self.ended = payload.decode(errors="replace") or "call-ended"
                return
            if kind != b"A" or n % 2:
                raise SourceError(f"{self.device}: bad frame {kind!r} of {n} bytes")
            buf = np.concatenate([buf, np.frombuffer(payload, dtype="<i2").astype(np.int16)])
            while len(buf) >= FRAME_SAMPLES:
                yield buf[:FRAME_SAMPLES]
                buf = buf[FRAME_SAMPLES:]

    def close(self) -> None:
        self._closed = True
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


def open_source(
    spec: str,
    *,
    realtime: bool = True,
    device: Optional[int | str] = None,
    tail_silence_s: Optional[float] = 0.0,
) -> Source:
    """``mic`` (``device``: index or name substring), ``file:PATH.wav``, or ``call`` /
    ``call:N`` (a live Delta call, through the bot's ear leg)."""
    if spec == "mic":
        return MicSource(device)
    if spec == "call" or spec.startswith("call:"):
        n = spec[len("call:"):] if spec.startswith("call:") else ""
        try:
            return CallSource(int(n) if n else None)
        except ValueError as exc:
            raise SourceError(f"bad call spec {spec!r}: expected call or call:N") from exc
    if spec.startswith("file:"):
        return FileSource(spec[len("file:"):], realtime=realtime, tail_silence_s=tail_silence_s)
    raise SourceError(f"unknown source {spec!r}: expected 'mic', 'file:PATH.wav', 'call' or 'call:N'")
