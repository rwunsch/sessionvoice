"""With no sessionmail on the host a line cannot be queued. The commands say so in one line and
exit 2, as they do for every other refusal; they used to end in a traceback."""
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def _mouth(tmp_path, *args):
    import os

    import sessionplatform
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    keep = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "COMSPEC", "PATHEXT")}
    env = {**keep, "HOME": str(home), "USERPROFILE": str(home), "TMPDIR": str(home), "TEMP": str(home),
           "XDG_RUNTIME_DIR": str(home), "PATH": str(tmp_path / "no-programs"),
           "PYTHONPATH": os.pathsep.join([str(SRC), str(Path(sessionplatform.__file__).parents[1])])}
    return subprocess.run([sys.executable, "-m", "mouth", *args], capture_output=True, encoding="utf-8",
                          errors="replace", env=env, stdin=subprocess.DEVNULL, timeout=60)


@pytest.mark.parametrize("args", [
    ("say", "--device", "null", "--backend", "silence", "one two"),
    ("say", "--wait", "--device", "null", "--backend", "silence", "one two"),
    ("play", "--device", "null", "SOUND"),
])
def test_no_message_is_one_line_and_exit_2(tmp_path, args):
    sound = tmp_path / "a.wav"
    import wave
    with wave.open(str(sound), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000), w.writeframes(b"\0\0" * 800)
    r = _mouth(tmp_path, *[str(sound) if a == "SOUND" else a for a in args])
    assert "Traceback" not in r.stderr, r.stderr
    assert r.returncode == 2 and r.stdout == ""
    assert "no `message` on PATH (install sessionmail" in r.stderr.splitlines()[-1]
