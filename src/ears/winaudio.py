"""winaudio - the Windows audio device layer: Core Audio's MMDevice API, through ctypes.

What :mod:`ears.pulse` is on Linux: :func:`snapshot` gives the devices and the defaults in the
audio devices file's shape (docs/audio-devices.md), and the same questions have the same names
(``names``, ``current``, ``has_input``, ``default_output_name``, ``output_volume``, ...).
``name`` is the friendly name, the one PortAudio's WASAPI devices carry; ``uid`` is the endpoint
id, stable across restarts. Only active endpoints are listed: not one unplugged or disabled.

Standard library only, no process started, read-only. Every reader returns None on any failure:
unknown, never an error. ``set_default`` always answers False: Windows has no public call to
change the default device, so that stays the user's, in Settings > System > Sound.
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

INPUT, OUTPUT = "input", "output"
_FLOW = {OUTPUT: 0, INPUT: 1}      # EDataFlow: eRender, eCapture
_CONSOLE = 0                       # ERole: eConsole, the default most programs open
_ACTIVE = 1                        # DEVICE_STATE_ACTIVE
_HDMI_FORM = 9                     # EndpointFormFactor: DigitalAudioDisplayDevice

#: the bus Windows found the device on (its enumerator's name) -> the schema's transport
_BUS = {"USB": "usb", "HDAUDIO": "builtin", "INTELAUDIO": "builtin", "SOUNDWIRE": "builtin",
        "ACPI": "builtin", "BTHENUM": "bluetooth", "BTHHFENUM": "bluetooth",
        "BTHLEENUM": "bluetooth", "ROOT": "virtual", "SWD": "virtual"}

Reader = Callable[[], dict]


# --- pure: what Windows said -> the audio devices file's shape ---------------------------------

def transport(raw: dict) -> str:
    """The schema's transport for one endpoint. A monitor's audio is ``hdmi`` whatever its bus."""
    if raw.get("form") == _HDMI_FORM:
        return "hdmi"
    return _BUS.get(str(raw.get("bus") or "").upper(), "unknown")


def device(raw: dict) -> dict:
    """One device as the audio devices file has it."""
    return {"name": str(raw.get("name") or raw.get("id")), "uid": raw.get("id"),
            "transport": transport(raw)}


def _key(d: dict) -> tuple:
    return (d["name"], d["uid"] or "")


def snapshot(read: Optional[Reader] = None) -> Optional[dict]:
    """The devices file's content (no stamps), or None when Windows cannot be asked."""
    try:
        said = (read or read_endpoints)()
        lists = {k: [device(r) for r in said[k]] for k in (INPUT, OUTPUT)}

        def default(kind: str) -> Optional[dict]:
            uid = said["default"][kind]
            return next((d for d in lists[kind] if d["uid"] == uid), None) if uid else None

        return {"default_input": default(INPUT), "default_output": default(OUTPUT),
                "inputs": sorted(lists[INPUT], key=_key), "outputs": sorted(lists[OUTPUT], key=_key)}
    except Exception:
        return None


def names(kind: str, read: Optional[Reader] = None) -> Optional[list]:
    """Every output (KIND ``output``) or input (``input``) name, sorted, unique; None: unknown."""
    s = snapshot(read)
    return None if s is None else sorted({d["name"] for d in s[kind + "s"]})


def current(kind: str, read: Optional[Reader] = None) -> Optional[str]:
    """The default output's (or input's) name, or None."""
    s = snapshot(read)
    d = s and s["default_" + kind]
    return d["name"] if d else None


def has_input(name: str, read: Optional[Reader] = None) -> bool:
    """Is there an input called NAME? Name or endpoint id, exact."""
    s = snapshot(read)
    return bool(s) and any(name in (d["name"], d["uid"]) for d in s["inputs"])


def set_default(kind: str, name: str) -> bool:
    """Always False: see the module's docstring."""
    return False


def default_output_name() -> Optional[str]:
    return current(OUTPUT)


def default_input_name() -> Optional[str]:
    return current(INPUT)


def output_volume() -> Optional[float]:
    """The default output's volume, 0.0 to 1.0, or None."""
    level = _quiet_level(OUTPUT)
    return None if level is None else level[0]


def output_muted() -> Optional[bool]:
    """True if the default output is muted, False if not, None if unknown."""
    level = _quiet_level(OUTPUT)
    return None if level is None else level[1]


def _quiet_level(kind: str, uid: Optional[str] = None) -> Optional[tuple[float, bool]]:
    try:
        return level(kind, uid)
    except Exception:
        return None


# --- COM, by hand: each call is a slot in the interface's method table --------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> "_GUID":
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PropVariant(ctypes.Structure):
    class _Value(ctypes.Union):
        _fields_ = [("text", ctypes.c_wchar_p), ("uint", ctypes.c_uint32), ("room", ctypes.c_void_p * 2)]

    _anonymous_ = ("value",)
    _fields_ = [("vt", ctypes.c_uint16), ("reserved", ctypes.c_uint16 * 3), ("value", _Value)]


_VT_UI4, _VT_LPWSTR = 19, 31
_CLSCTX_ALL = 23
_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IVOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
_DEVICE_PROPS = "A45C254E-DF1C-4EFD-8020-67D146A850E0"
_NAME, _BUS_NAME = (_DEVICE_PROPS, 14), (_DEVICE_PROPS, 24)
_FORM = ("1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E", 0)
_NOT_FOUND = 0x80070490             # no such endpoint: no default device


class _Com:
    """One COM pointer, released on leaving its ``with``."""

    def __init__(self) -> None:
        self.ptr = ctypes.c_void_p()

    def call(self, slot: int, *typed) -> int:
        """Method SLOT with (ctype, value) pairs; its HRESULT. A failure raises OSError."""
        table = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *(t for t, _ in typed))
        hr = proto(table[slot])(self.ptr, *(v for _, v in typed)) & 0xFFFFFFFF
        if hr & 0x80000000:
            raise OSError(hr, f"HRESULT 0x{hr:08X}")
        return hr

    def __enter__(self) -> "_Com":
        return self

    def __exit__(self, *exc) -> None:
        if self.ptr:
            table = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(self.ptr)
            self.ptr = ctypes.c_void_p()


def _out(com: _Com) -> tuple:
    return (ctypes.c_void_p, ctypes.addressof(com.ptr))


def _ref(value) -> tuple:
    return (ctypes.c_void_p, ctypes.addressof(value))


@contextmanager
def _enumerator() -> Iterator[_Com]:
    if sys.platform != "win32":
        raise OSError("the MMDevice API is on Windows only")
    ole = ctypes.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                     ctypes.c_void_p, ctypes.c_void_p]
    ole.CoInitializeEx.restype = ole.CoCreateInstance.restype = ctypes.c_long
    ours = ole.CoInitializeEx(None, 0) >= 0     # else this thread has COM in another mode: fine
    try:
        with _Com() as e:
            clsid, iid = _GUID.of(_ENUMERATOR), _GUID.of(_IENUMERATOR)
            hr = ole.CoCreateInstance(ctypes.byref(clsid), None, _CLSCTX_ALL, ctypes.byref(iid),
                                      ctypes.byref(e.ptr))
            if hr < 0:
                raise OSError(hr, "no audio device enumerator")
            yield e
    finally:
        if ours:
            ole.CoUninitialize()


def _id(dev: _Com) -> str:
    text = ctypes.c_void_p()
    dev.call(5, _ref(text))
    try:
        return ctypes.wstring_at(text.value)
    finally:
        free = ctypes.WinDLL("ole32").CoTaskMemFree
        free.argtypes, free.restype = [ctypes.c_void_p], None
        free(text)


def _prop(store: _Com, key: tuple):
    k, v = _PropertyKey(_GUID.of(key[0]), key[1]), _PropVariant()
    store.call(5, _ref(k), _ref(v))
    try:
        return v.text if v.vt == _VT_LPWSTR else v.uint if v.vt == _VT_UI4 else None
    finally:
        ctypes.WinDLL("ole32").PropVariantClear(ctypes.byref(v))


def _raw(dev: _Com) -> dict:
    with _Com() as store:
        dev.call(4, (ctypes.c_uint32, 0), _out(store))
        return {"id": _id(dev), "name": _prop(store, _NAME), "bus": _prop(store, _BUS_NAME),
                "form": _prop(store, _FORM)}


def _default_id(e: _Com, kind: str) -> Optional[str]:
    with _Com() as dev:
        try:
            e.call(4, (ctypes.c_int, _FLOW[kind]), (ctypes.c_int, _CONSOLE), _out(dev))
        except OSError as exc:
            if exc.errno == _NOT_FOUND:
                return None
            raise
        return _id(dev)


def read_endpoints() -> dict:
    """What Windows says: ``{"input": [raw...], "output": [raw...], "default": {kind: id}}``."""
    with _enumerator() as e:
        said: dict = {"default": {k: _default_id(e, k) for k in _FLOW}}
        for kind, flow in _FLOW.items():
            said[kind] = []
            with _Com() as found:
                e.call(3, (ctypes.c_int, flow), (ctypes.c_uint32, _ACTIVE), _out(found))
                n = ctypes.c_uint32()
                found.call(3, _ref(n))
                for i in range(n.value):
                    with _Com() as dev:
                        found.call(4, (ctypes.c_uint32, i), _out(dev))
                        said[kind].append(_raw(dev))
        return said


def level(kind: str, uid: Optional[str] = None) -> tuple[float, bool]:
    """(volume 0.0 to 1.0, muted) of endpoint UID, or of the default KIND."""
    with _enumerator() as e, _Com() as dev, _Com() as vol:
        if uid is None:
            e.call(4, (ctypes.c_int, _FLOW[kind]), (ctypes.c_int, _CONSOLE), _out(dev))
        else:
            e.call(5, (ctypes.c_wchar_p, uid), _out(dev))
        iid = _GUID.of(_IVOLUME)
        dev.call(3, _ref(iid), (ctypes.c_ulong, _CLSCTX_ALL), (ctypes.c_void_p, None), _out(vol))
        volume, muted = ctypes.c_float(), ctypes.c_int()
        vol.call(9, _ref(volume))
        vol.call(15, _ref(muted))
        return max(0.0, min(1.0, volume.value)), bool(muted.value)
