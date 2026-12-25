"""A connection to the speech server that breaks before any sound is made once more, and only then."""
import socket
import struct
import threading

import httpx
import pytest

from mouth import backends
from tests.sockets import wake_and_close

HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: audio/pcm\r\nContent-Length: 8\r\n\r\n"


@pytest.fixture
def server(monkeypatch):
    """serve(*answers): one per connection; None resets it, bytes are sent, then it is closed."""
    monkeypatch.setattr(backends, "RETRY_S", 0.01)
    s = socket.create_server(("127.0.0.1", 0))
    asked = []

    def serve(*answers):
        def loop():
            for a in answers:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                c.recv(65536)
                asked.append(a)
                if a is None:
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if backends.os.name == "nt" else "ii", 1, 0))
                else:
                    c.sendall(a)
                c.close()
        threading.Thread(target=loop, daemon=True).start()
        return backends.OpenAISpeech("kokoro", f"http://127.0.0.1:{s.getsockname()[1]}/v1", "kokoro", timeout=5), asked
    yield serve
    wake_and_close(s)


def test_a_reset_before_any_sound_is_tried_once_more(server):
    tts, asked = server(None, HEAD + b"\1\0" * 4)
    assert sum(len(b) for b in tts.stream("hi", "af_sky", None)) == 4 and len(asked) == 2


def test_two_resets_are_the_error(server):
    tts, asked = server(None, None, HEAD + b"\1\0" * 4)
    with pytest.raises(httpx.TransportError):
        list(tts.stream("hi", "af_sky", None))
    assert len(asked) == 2


def test_a_break_after_the_first_sound_is_never_said_twice(server):
    tts, asked = server(HEAD + b"\1\0" * 2, HEAD + b"\1\0" * 4)
    got = []
    with pytest.raises(httpx.TransportError):
        for b in tts.stream("hi", "af_sky", None):
            got.append(len(b))
    assert sum(got) == 2 and len(asked) == 1


def test_a_refusal_is_not_tried_again(server):
    tts, asked = server(b"HTTP/1.1 400 Bad\r\nContent-Length: 2\r\n\r\nno")
    with pytest.raises(RuntimeError, match="400"):
        list(tts.stream("hi", "af_sky", None))
    assert len(asked) == 1


def test_a_server_that_is_not_there_is_asked_once(monkeypatch):
    monkeypatch.setattr(backends, "RETRY_S", 0)
    asked, real = [], httpx.stream
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: asked.append(a) or real(*a, **k))
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    with pytest.raises(httpx.ConnectError):
        list(backends.OpenAISpeech("kokoro", f"http://127.0.0.1:{port}/v1", "kokoro").stream("hi", "af_sky", None))
    assert len(asked) == 1


def test_a_shared_file_in_use_on_windows_is_read_again(tmp_path, monkeypatch):
    from pathlib import Path

    from mouth import paths
    f = tmp_path / "playing.json"
    f.write_text('{"utt": 1}', encoding="utf-8")
    refuse, real = [1, 1], Path.read_text

    def read(self, *a, **k):
        if refuse:
            refuse.pop()
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(paths, "WINDOWS", True)
    assert paths.read_shared(f) == {"utt": 1}
    refuse[:] = [1]
    assert paths.read_shared(f, wait=0) is None
    refuse[:] = [1]
    monkeypatch.setattr(paths, "WINDOWS", False)
    with pytest.raises(PermissionError):
        paths.read_shared(f)
