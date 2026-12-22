"""The ears and the mouth reach a bot's call leg through sessionplatform.localsock, so the
same code finds a Unix socket on macOS and Linux and the port file on Windows."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import threading
from pathlib import Path

import pytest

from ears.listen import sources
from mouth import output
from sessionplatform import localsock


@pytest.fixture
def leg(tmp_path, monkeypatch):
    """A bot's leg over the kind Windows uses: answers each header line with its live calls."""
    monkeypatch.setenv("SESSIONPLATFORM_LOCALSOCK", "tcp")
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    async def one(reader, writer):
        header = json.loads(await reader.readline())
        writer.write((json.dumps({"calls": [7], "agent": "a", "got": header}) + "\n").encode())
        await writer.drain()
        writer.close()

    def run(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(5)

    path = tmp_path / "leg.sock"
    server = run(localsock.start_server(one, path))
    yield str(path)

    async def stop():
        server.close()
        await asyncio.sleep(0.05)

    run(stop())
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


def test_the_ears_ask_a_leg_over_the_windows_kind(leg):
    s, reply, rest = sources._ask(leg, {"probe": True})
    s.close()
    assert reply["calls"] == [7] and reply["got"] == {"probe": True} and rest == b""
    assert sources.CallSource(socks=[leg]).device == "call:7"


def test_the_mouth_asks_a_leg_over_the_windows_kind(leg, monkeypatch):
    s, reply = output._ask(leg, {"probe": True})
    s.close()
    assert reply["calls"] == [7]
    monkeypatch.setenv("MOUTH_CALL_SOCKS", leg)
    assert output._look() == ([(7, "a", leg)], [])


def test_the_socket_lists_split_as_the_host_splits_paths(monkeypatch):
    two = [os.path.abspath("one.sock"), os.path.abspath("two.sock")]   # C:\... on Windows
    monkeypatch.setenv("EARS_CALL_SOCKS", os.pathsep.join(two))
    monkeypatch.setenv("MOUTH_CALL_SOCKS", os.pathsep.join(two))
    assert sources.call_socks() == two
    assert output.call_socks() == two


KEEPER = Path(__file__).resolve().parents[1] / "keeper"


def _keeper(name, monkeypatch):
    monkeypatch.syspath_prepend(str(KEEPER))
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_").removesuffix(".py"), str(KEEPER / name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def test_the_keepers_scripts_ask_a_leg_over_the_windows_kind(leg, monkeypatch, tmp_path):
    gone = str(tmp_path / "gone.sock")
    bad = tmp_path / "bad.sock"
    bad.write_text("not a port")
    monkeypatch.setenv("CALL_EARS_DIR", str(tmp_path / "calls"))
    monkeypatch.setenv("EARS_CALL_SOCKS", os.pathsep.join([gone, str(bad), leg]))
    mail, calls = _keeper("ears-mail.py", monkeypatch), _keeper("call-ears", monkeypatch)
    assert mail.call_socks() == calls.socks() == [gone, str(bad), leg]
    assert mail.probe(leg)["agent"] == "a"
    assert mail.probe(gone) == mail.probe(str(bad)) == {}
    assert calls.live_calls() == {7}
    assert isinstance(calls.captured(), set)
