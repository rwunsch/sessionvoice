"""A stand-in for ``pactl``: answers from the fixture folder $FAKE_PACTL_DIR, never a real
sound server. ``-f json list KIND`` -> KIND.json (exit 1 when absent: a pactl without JSON),
``list KIND`` -> KIND.txt, ``info`` -> info.txt, ``get-sink-volume``/``get-sink-mute`` ->
volume.txt/mute.txt. Every ``set-default-*`` is appended to $FAKE_PACTL_DIR/calls.log and
changes nothing. Anything else: exit 1."""
import os
import sys
from pathlib import Path

d = Path(os.environ["FAKE_PACTL_DIR"])
a = sys.argv[1:]


def serve(name: str) -> None:
    f = d / name
    if not f.exists():
        sys.exit(1)
    sys.stdout.write(f.read_text())
    sys.exit(0)


if a[:2] == ["-f", "json"] and len(a) == 4 and a[2] == "list":
    serve(f"{a[3]}.json")
if len(a) == 2 and a[0] == "list":
    serve(f"{a[1]}.txt")
if a == ["info"]:
    serve("info.txt")
if a == ["get-sink-volume", "@DEFAULT_SINK@"]:
    serve("volume.txt")
if a == ["get-sink-mute", "@DEFAULT_SINK@"]:
    serve("mute.txt")
if len(a) == 2 and a[0] in ("set-default-sink", "set-default-source"):
    with open(d / "calls.log", "a") as f:
        f.write(" ".join(a) + "\n")
    sys.exit(0)
sys.exit(1)
