"""A line's name falls back to the caller's session name.

``mouth say`` names a line after ``VOICEMODE_AGENT``, else ``CLAUDE_CODE_AGENT``.
With neither set, it takes the session's name from the ``session settings
--json <sid> mouth`` run it already makes for the line's settings
(sessiontools after 0.4.0 writes ``name`` there), so Talk shows who spoke
instead of ``mouth``, and ``session`` still runs ONCE per line. A name the
caller set always wins. With no ``session``, one that fails, or an older one
that writes no name, the line is ``mouth``, as before (the box writes ``mouth``
for a line with no name).

The CLI is driven with ``spawn=False`` so no player starts: the box's ``new/``
is the receipt of what was queued, and its ``X-Mouth-Agent`` header the name.
"""
from __future__ import annotations

import email
import email.policy
import json
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from mouth import __main__ as cli
from tests import env_fence


@pytest.fixture
def box(tmp_path, monkeypatch):
    d, logs = tmp_path / "mouth", tmp_path / "logs"
    monkeypatch.setenv("MOUTH_DIR", str(d))
    monkeypatch.setenv("MOUTH_LOG_DIR", str(logs))
    for k in ("VOICEMODE_AGENT", "CLAUDE_CODE_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("VOICEMODE_SESSION_ID", "s-test")
    monkeypatch.setenv("MOUTH_SESSION_BIN", "")      # no session unless a test fakes one
    for k in ("MOUTH_SETTINGS", "MOUTH_MAILBOX", "MOUTH_MAIL_LOG"):
        env_fence.delenv(monkeypatch, k)
    real = cli.say
    monkeypatch.setattr(cli, "say", lambda text, **kw: real(text, spawn=False, **kw))
    return SimpleNamespace(d=d, tmp=tmp_path)


def fake_session(box, monkeypatch, out: str, rc: int = 0) -> Path:
    """A `session` that prints OUT and exits RC for any verb, and records each run."""
    calls = box.tmp / "session-calls"
    p = box.tmp / "session"
    p.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{calls}"\n'
        f"cat <<'EOF'\n{out}\nEOF\n"
        f"exit {rc}\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("MOUTH_SESSION_BIN", str(p))
    return calls


def settings_out(**top) -> str:
    """`session settings --json`'s answer with no mouth settings, plus TOP."""
    doc = {"session": "s-test", "agent": None, "seat": None,
           "tools": {"mouth": {"values": {}, "origins": {}, "sources": []}}}
    doc.update(top)
    return json.dumps(doc)


def say_agent(box, capsys) -> str:
    """Queue one line through the CLI; the name its mail carries."""
    rc = cli.main(["say", "--device", "null", "--backend", "silence", "hello"])
    capsys.readouterr()
    assert rc == 0
    (f,) = sorted((box.d / "box" / "new").iterdir())
    msg = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
    return msg["X-Mouth-Agent"]


def runs(calls: Path) -> list[list[str]]:
    return [line.split() for line in calls.read_text().splitlines()] if calls.exists() else []


def test_a_line_with_no_name_set_takes_the_session_name_from_its_one_run(box, monkeypatch, capsys):
    calls = fake_session(box, monkeypatch, settings_out(name="Theodore"))
    assert say_agent(box, capsys) == "Theodore"
    assert runs(calls) == [["settings", "--json", "s-test", "mouth"]]


def test_a_name_with_spaces_round_it_is_trimmed(box, monkeypatch, capsys):
    fake_session(box, monkeypatch, settings_out(name="  SessionKit-MAC "))
    assert say_agent(box, capsys) == "SessionKit-MAC"


def test_voicemode_agent_wins(box, monkeypatch, capsys):
    fake_session(box, monkeypatch, settings_out(name="Theodore"))
    monkeypatch.setenv("VOICEMODE_AGENT", "simon")
    assert say_agent(box, capsys) == "simon"


def test_claude_code_agent_wins_too(box, monkeypatch, capsys):
    fake_session(box, monkeypatch, settings_out(name="Theodore"))
    monkeypatch.setenv("CLAUDE_CODE_AGENT", "alvin")
    assert say_agent(box, capsys) == "alvin"


def test_an_older_sessiontools_with_no_name_leaves_the_line_mouth(box, monkeypatch, capsys):
    calls = fake_session(box, monkeypatch, settings_out())
    assert say_agent(box, capsys) == "mouth"
    assert len(runs(calls)) == 1


def test_with_sessiontools_off_a_line_is_mouth_as_before(box, capsys):
    assert say_agent(box, capsys) == "mouth"


@pytest.mark.parametrize("out, rc", [
    ("not json", 0),
    (settings_out(name="   "), 0),
    (settings_out(name=7), 0),
    (json.dumps(["a list"]), 0),
    ("", 3),
])
def test_a_session_that_fails_leaves_the_line_mouth_and_still_queues_it(box, monkeypatch, capsys, out, rc):
    fake_session(box, monkeypatch, out, rc)
    assert say_agent(box, capsys) == "mouth"


def test_no_session_id_means_sessiontools_is_not_asked(box, monkeypatch, capsys):
    calls = fake_session(box, monkeypatch, settings_out(name="Theodore"))
    for k in ("VOICEMODE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"):
        monkeypatch.delenv(k, raising=False)
    assert say_agent(box, capsys) == "mouth"
    assert runs(calls) == []
