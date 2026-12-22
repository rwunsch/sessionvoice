"""portdev - which of PortAudio's devices count, and how a stream opens them, per audio path.

On Windows PortAudio lists every device once per host API (MME, DirectSound, WASAPI, WDM-KS),
MME cuts names at 31 characters, and PortAudio's own default is MME's. So there the ears and the
mouth use the WASAPI entries only: full names, the ones :mod:`ears.winaudio` gives. A stream
opens in shared mode, never taking a device from another program, and with Windows converting
the sample rate, since a shared WASAPI device otherwise takes its own rate only.

On every other system these functions change nothing: every device, PortAudio's own default
(None), and no extra arguments. ``sd`` is the caller's ``sounddevice``.
"""

from __future__ import annotations

from typing import Optional

from . import pulse


def on_windows() -> bool:
    return pulse.audio_os() == "Windows"


def _wasapi(sd) -> tuple[int, dict]:
    for i, api in enumerate(sd.query_hostapis()):
        if "WASAPI" in api["name"]:
            return i, api
    raise ValueError("PortAudio has no WASAPI here")


def devices(sd) -> list:
    """``(index, info)`` of each device that counts."""
    every = list(enumerate(sd.query_devices()))
    if not on_windows():
        return every
    api, _ = _wasapi(sd)
    return [(i, d) for i, d in every if d.get("hostapi") == api]


def default(sd, kind: str) -> Optional[int]:
    """The index to open for the default ``input`` or ``output``: None (PortAudio's own), but
    WASAPI's on Windows, or -1 there when Windows has no default of that kind."""
    return _wasapi(sd)[1][f"default_{kind}_device"] if on_windows() else None


def stream_args(sd) -> dict:
    """More keyword arguments for ``InputStream`` and ``OutputStream``."""
    if not on_windows():
        return {}
    return {"extra_settings": sd.WasapiSettings(exclusive=False, auto_convert=True)}
