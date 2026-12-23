"""mouth.paths.swap: POSIX's rename on Windows too, where an open file refuses one; and a
waiter's lock file, which Windows cannot unlink while it is open."""
import os
import threading
import time

import pytest

import mouth
from mouth import paths


def _refusing(monkeypatch, times: int) -> list:
    asked, real = [], os.replace

    def replace(a, b):
        asked.append((a, b))
        if len(asked) <= times:
            raise PermissionError(13, "in use")
        return real(a, b)
    monkeypatch.setattr(paths.os, "replace", replace)
    return asked


def test_it_goes_over_what_is_there(tmp_path):
    (tmp_path / "a").write_text("new")
    (tmp_path / "b").write_text("old")
    paths.swap(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_text() == "new" and not (tmp_path / "a").exists()


def test_a_file_in_use_is_tried_again_on_windows_alone(tmp_path, monkeypatch):
    (tmp_path / "a").write_text("new")
    asked = _refusing(monkeypatch, 3)
    monkeypatch.setattr(paths, "WINDOWS", False)
    with pytest.raises(PermissionError):
        paths.swap(tmp_path / "a", tmp_path / "b")
    assert len(asked) == 1
    monkeypatch.setattr(paths, "WINDOWS", True)
    paths.swap(tmp_path / "a", tmp_path / "b")
    assert len(asked) == 4 and (tmp_path / "b").read_text() == "new"


def test_it_gives_up_in_the_end_and_never_waits_for_a_file_that_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "WINDOWS", True)
    t = time.monotonic()
    with pytest.raises(FileNotFoundError):
        paths.swap(tmp_path / "gone", tmp_path / "b")
    assert time.monotonic() - t < 0.5
    (tmp_path / "a").write_text("new")
    _refusing(monkeypatch, 10**6)
    monkeypatch.setattr(paths, "SWAP_WAIT_S", 0.05)
    with pytest.raises(PermissionError):
        paths.swap(tmp_path / "a", tmp_path / "b")


def test_a_reader_with_the_file_open_does_not_lose_the_write(tmp_path):
    """The real thing on Windows; on POSIX the rename never waits."""
    (tmp_path / "a").write_text("new")
    (tmp_path / "b").write_text("old")
    f = open(tmp_path / "b")
    threading.Timer(0.2, f.close).start()
    paths.swap(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_text() == "new"


@pytest.mark.parametrize("windows", [True, False])
def test_a_waiters_lock_file_is_gone_after_the_wait(tmp_path, monkeypatch, windows):
    if os.name == "nt" and not windows:
        pytest.skip("POSIX's order")
    monkeypatch.setattr(mouth, "WINDOWS", windows)
    lock = mouth._wait_lock(tmp_path, "u1")
    assert (tmp_path / "done" / "u1.wait").exists()
    mouth._wait_unlock(lock)
    assert not (tmp_path / "done" / "u1.wait").exists()


def test_a_key_full_of_line_feeds_is_kept_as_it_is(tmp_path, monkeypatch):
    """Windows wrote each 0x0A as two bytes: a random key was then no key, and the mouth
    refused every line for good (a chance of 1 in 9 at each first use)."""
    from mouth import box
    monkeypatch.setattr(box.secrets, "token_bytes", lambda n: b"\n\r\x1a\x00" * (n // 4))
    assert box._key(tmp_path, create=True) == b"\n\r\x1a\x00" * 8 == box._key(tmp_path)


def test_a_file_url_names_the_file_on_this_host(tmp_path):
    from mouth import fetch
    song = tmp_path / "My Söng.m4a"
    song.write_bytes(b"x")
    kind, where = fetch.classify(song.as_uri())
    assert kind == "file" and os.path.samefile(where, song)


def test_a_said_record_in_use_is_looked_at_again_on_windows(tmp_path, monkeypatch):
    done = tmp_path / "u.json"
    done.write_text('{"a": 1}')

    def busy(self, *a, **k):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(mouth, "WINDOWS", True)
    with monkeypatch.context() as m:
        m.setattr(type(done), "unlink", busy)
        assert mouth._take_done(done) is None
    assert mouth._take_done(done) == {"a": 1} and not done.exists()
