"""A PulseAudio source by its name, on Linux, through PortAudio's `pulse` device.

On Linux PortAudio lists only ALSA's `pulse` and `default` (plus raw hw devices),
while the keeper follows the input by PulseAudio's names (pactl's description,
e.g. 'RDP Source', or the source name, e.g. 'RDPSource'). The capture then
refused every name ("no input device matches 'RDP Source'; inputs are:
'pulse', 'default'"), and the keeper relaunched it every ~11 s, mailing a
FAILED notice each time (found live on WSL, 2026-12-11). Now a name that
matches no PortAudio input but matches a Pulse source opens `pulse` with
PULSE_SOURCE set to that source, which libpulse reads when the stream opens.
"""

from __future__ import annotations

import pytest

from ears import pulse
from ears.listen import sources
from ears.listen.sources import SourceError, resolve_input_device

LINUX_DEVICES = [
    {"name": "pulse", "max_input_channels": 32, "default_samplerate": 44100},
    {"name": "default", "max_input_channels": 32, "default_samplerate": 44100},
]
RAW = [
    {"name": "RDPSink.monitor", "description": "Monitor of RDP Sink",
     "properties": {"device.class": "monitor"}},
    {"name": "RDPSource", "description": "RDP Source", "properties": {}},
    {"name": "alsa_input.usb-Mic", "description": "USB Podcast Mic", "properties": {}},
]


class FakeSD:
    def query_devices(self, device=None, kind=None):
        if device is None and kind is None:
            return LINUX_DEVICES
        if kind == "input":
            return {"name": "default", "max_input_channels": 32}
        return LINUX_DEVICES[device]


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(sources, "_sd", lambda: FakeSD())
    monkeypatch.setenv("EARS_AUDIO_OS", "Linux")
    monkeypatch.delenv("PULSE_SOURCE", raising=False)
    monkeypatch.setattr(pulse, "list_raw", lambda kind, pactl=None: RAW if kind == "sources" else [])


@pytest.mark.parametrize("want, source", [("RDP Source", "RDPSource"), ("RDPSource", "RDPSource"),
                                          ("usb podcast", "alsa_input.usb-Mic")])
def test_a_pulse_source_name_opens_pulse_with_that_source(linux, want, source):
    import os

    index, name = resolve_input_device(want)
    assert index == 0
    assert os.environ["PULSE_SOURCE"] == source
    assert name == {"RDPSource": "RDP Source", "alsa_input.usb-Mic": "USB Podcast Mic"}[source]


def test_a_monitor_is_never_taken_as_a_microphone(linux):
    with pytest.raises(SourceError, match="no input device matches"):
        resolve_input_device("RDP Sink")


def test_a_portaudio_name_still_wins(linux):
    import os

    assert resolve_input_device("pulse") == (0, "pulse")
    assert "PULSE_SOURCE" not in os.environ


def test_off_linux_a_pulse_name_is_still_refused(monkeypatch):
    monkeypatch.setattr(sources, "_sd", lambda: FakeSD())
    monkeypatch.setenv("EARS_AUDIO_OS", "Darwin")
    monkeypatch.setattr(pulse, "list_raw", lambda kind, pactl=None: RAW)
    with pytest.raises(SourceError, match="no input device matches"):
        resolve_input_device("RDP Source")
