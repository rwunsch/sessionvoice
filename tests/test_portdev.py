"""On Windows the ears and the mouth use PortAudio's WASAPI devices only (ears.portdev)."""

import sys

import pytest

from ears import mic_check, portdev, pulse, winaudio
from ears.listen import sources
from mouth import coreaudio, output


def dev(name, api, i=0, o=0, rate=48000):
    return {"name": name, "hostapi": api, "max_input_channels": i, "max_output_channels": o,
            "default_samplerate": rate}


class WinSD:
    """This laptop's shape: each device under MME (name cut) and under WASAPI."""
    DEVICES = [dev("Microphone (2- Aukey-PC-LM1E Au", 0, i=2, rate=44100), dev("Speakers (Realtek(R) Audio)", 0, o=2),
               dev("Speakers (Realtek(R) Audio)", 1, o=2), dev("Microphone (2- Aukey-PC-LM1E Audio)", 1, i=2),
               dev("Microphone (USB MIC)", 1, i=2)]

    class default:
        device = (0, 1)

    def __init__(self):
        self.opened = []

    def query_hostapis(self):
        return ({"name": "MME", "default_input_device": 0, "default_output_device": 1},
                {"name": "Windows WASAPI", "default_input_device": 3, "default_output_device": 2})

    def query_devices(self, device=None, kind=None):
        if device is None:
            return self.DEVICES[self.default.device[kind == "output"]] if kind else list(self.DEVICES)
        return self.DEVICES[device]

    def WasapiSettings(self, exclusive=False, auto_convert=False):
        return ("wasapi", exclusive, auto_convert)

    def InputStream(self, **kw):
        self.opened.append(kw)

        class S:
            def start(self): pass
            def abort(self): pass
            def close(self): pass
        return S()

    def _terminate(self): pass
    def _initialize(self): pass


@pytest.fixture
def win(monkeypatch):
    sd = WinSD()
    monkeypatch.setenv("EARS_AUDIO_OS", "Windows")
    monkeypatch.setattr(sources, "_sd", lambda: sd)
    monkeypatch.setattr(output, "_sd", lambda: sd)
    return sd


def test_a_microphone_is_named_once(win):
    assert sources.resolve_input_device("aukey") == (3, "Microphone (2- Aukey-PC-LM1E Audio)")
    assert sources.resolve_input_device("usb mic") == (4, "Microphone (USB MIC)")


def test_the_default_is_wasapis_with_its_whole_name(win):
    assert sources.resolve_input_device(None) == (3, "Microphone (2- Aukey-PC-LM1E Audio)")
    assert output.resolve("default") == (2, "Speakers (Realtek(R) Audio)")
    assert output.resolve("speakers (realtek(r) audio)")[0] == 2
    assert output.output_names() == ["Speakers (Realtek(R) Audio)"]


def test_no_default_device_is_said(win, monkeypatch):
    monkeypatch.setattr(win, "query_hostapis", lambda: (
        {"name": "Windows WASAPI", "default_input_device": -1, "default_output_device": -1},))
    with pytest.raises(sources.SourceError, match="no default input"):
        sources.resolve_input_device(None)
    with pytest.raises(output.DeviceAbsent, match="no default output"):
        output.resolve("default")


def test_the_microphone_opens_shared_and_converting(win):
    m = sources.MicSource("usb mic")
    m._open()
    m.close()
    kw = win.opened[0]
    assert kw["device"] == 4 and kw["samplerate"] == 16000
    assert kw["extra_settings"] == ("wasapi", False, True)


def test_elsewhere_nothing_changes(win, monkeypatch):
    monkeypatch.setenv("EARS_AUDIO_OS", "Linux")
    assert portdev.stream_args(win) == {} and portdev.default(win, "input") is None
    assert len(portdev.devices(win)) == len(WinSD.DEVICES)
    monkeypatch.setattr(win, "query_hostapis", None)      # and PortAudio is asked nothing more
    portdev.devices(win), portdev.default(win, "output"), portdev.stream_args(win)


def test_the_os_is_called_windows(monkeypatch):
    monkeypatch.delenv("EARS_AUDIO_OS", raising=False)
    monkeypatch.setattr(pulse.sys, "platform", "win32")
    assert pulse.audio_os() == "Windows"


def test_the_mouth_and_the_mic_check_ask_winaudio(win, monkeypatch, tmp_path):
    monkeypatch.setattr(winaudio, "default_output_name", lambda: "Speakers")
    monkeypatch.setattr(winaudio, "default_input_name", lambda: "Mic")
    monkeypatch.setattr(winaudio, "output_volume", lambda: 0.5)
    monkeypatch.setattr(winaudio, "output_muted", lambda: True)
    monkeypatch.setattr(winaudio, "names", lambda kind: [kind])
    assert (coreaudio.default_output_name(), coreaudio.default_input_name()) == ("Speakers", "Mic")
    assert coreaudio.output_volume() == 0.5 and coreaudio.output_muted() is True
    assert mic_check.inputs(path=tmp_path / "none.json", profiler=lambda t: pytest.fail("Mac only")) == ["input"]


def test_an_output_is_found_once_by_its_full_name_and_the_default_is_windows_own(win):
    assert portdev.output(win) == (2, win.DEVICES[2])
    assert portdev.output(win, "Speakers (Realtek(R) Audio)") == (2, win.DEVICES[2])
    with pytest.raises(LookupError, match="no output device 'AirPods'"):
        portdev.output(win, "AirPods")


def test_every_reader_of_the_default_device_asks_the_one_that_is_opened(win, monkeypatch):
    """MME is PortAudio's own default there: another endpoint maybe, its name cut at 31."""
    from ears import heard
    from mouth import canplay, devices
    monkeypatch.setitem(sys.modules, "sounddevice", win)
    monkeypatch.setattr(canplay, "_sd", lambda: win)
    assert heard.input_device_name() == win.query_devices(portdev.default(win, "input"))["name"]
    assert devices._portaudio_default() == win.query_devices(portdev.default(win, "output"))["name"]
    canplay.check("default")
