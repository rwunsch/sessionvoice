"""ears.winaudio: the Windows device layer. The shapes are tested everywhere, the real calls on Windows."""

import sys

import pytest

from ears import winaudio

SAID = {
    "input": [{"id": "{i.usb}", "name": "Microphone (USB MIC)", "bus": "USB", "form": 4},
              {"id": "{i.arr}", "name": "Mikrofonarray (Intel®)", "bus": "INTELAUDIO", "form": 4}],
    "output": [{"id": "{o.spk}", "name": "Speakers (Realtek)", "bus": "HDAUDIO", "form": 1},
               {"id": "{o.dell}", "name": "DELL", "bus": "HDAUDIO", "form": 9},
               {"id": "{o.cab}", "name": "CABLE Input", "bus": "ROOT", "form": 1}],
    "default": {"input": "{i.usb}", "output": "{o.spk}"},
}


def test_snapshot_has_the_devices_files_shape():
    s = winaudio.snapshot(lambda: SAID)
    assert s["default_input"] == {"name": "Microphone (USB MIC)", "uid": "{i.usb}", "transport": "usb"}
    assert s["default_output"]["transport"] == "builtin"
    assert [(d["name"], d["transport"]) for d in s["inputs"]] == [
        ("Microphone (USB MIC)", "usb"), ("Mikrofonarray (Intel®)", "builtin")]
    assert [(d["name"], d["transport"]) for d in s["outputs"]] == [
        ("CABLE Input", "virtual"), ("DELL", "hdmi"), ("Speakers (Realtek)", "builtin")]


def test_the_questions_the_keeper_asks():
    def read():
        return SAID
    assert winaudio.names("output", read) == ["CABLE Input", "DELL", "Speakers (Realtek)"]
    assert winaudio.current("input", read) == "Microphone (USB MIC)"
    assert winaudio.has_input("Microphone (USB MIC)", read) and winaudio.has_input("{i.arr}", read)
    assert not winaudio.has_input("DELL", read)


def test_no_default_device():
    s = winaudio.snapshot(lambda: {**SAID, "default": {"input": None, "output": "{gone}"}})
    assert s["default_input"] is None and s["default_output"] is None
    assert winaudio.current("input", lambda: {**SAID, "default": {"input": None, "output": None}}) is None


def test_an_unknown_bus_is_unknown():
    assert winaudio.transport({"bus": "NEWBUS"}) == winaudio.transport({}) == "unknown"


def test_a_failure_is_unknown_never_an_error():
    def broken():
        raise OSError("no")
    assert winaudio.snapshot(broken) is None and winaudio.names("input", broken) is None
    assert winaudio.current("output", broken) is None and winaudio.has_input("x", broken) is False


@pytest.mark.skipif(sys.platform == "win32", reason="the answer elsewhere")
def test_off_windows_everything_is_unknown():
    assert winaudio.snapshot() is None and winaudio.output_volume() is None
    assert winaudio.output_muted() is None and winaudio.default_input_name() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own answer")
def test_windows_answers():
    s = winaudio.snapshot()
    assert set(s) == {"default_input", "default_output", "inputs", "outputs"}
    for d in s["inputs"] + s["outputs"]:
        assert d["name"] and d["uid"].startswith("{0.0.")
    if s["default_output"]:
        assert 0.0 <= winaudio.output_volume() <= 1.0 and winaudio.output_muted() in (True, False)
