"""Services installed from a separate Claude profile carry its CLAUDE_CONFIG_DIR.

Found live on Linux (2026-12-11, V121): the seats ran under
CLAUDE_CONFIG_DIR=~/.claude-sessionkit, the services had no CLAUDE_CONFIG_DIR, so
the mail drop's map generator read ~/.claude/sessions, found no live session, and
every heard turn and seat copy went nowhere. The jobs that send mail (keeper,
mail, mouth) now carry the profile install ran under; the default profile adds
nothing, so plists and units installed from it are unchanged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ears import services

SENDERS = ("keeper", "mail", "mouth")


@pytest.fixture(autouse=True)
def _home(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSIONVOICE_HOME", str(tmp_path / "sessionvoice"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))


@pytest.mark.parametrize("name", SENDERS)
def test_a_separate_profile_is_carried(monkeypatch, tmp_path, name):
    profile = tmp_path / ".claude-sessionkit"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
    assert services.spec(name)["EnvironmentVariables"]["CLAUDE_CONFIG_DIR"] == str(profile)


@pytest.mark.parametrize("value", [None, "~/.claude", "{home}/.claude", "{home}/.claude/",
                                   "relative/profile", ""])
@pytest.mark.parametrize("name", SENDERS)
def test_the_default_or_no_profile_adds_nothing(monkeypatch, tmp_path, name, value):
    if value is None:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", value.format(home=tmp_path))
    assert "CLAUDE_CONFIG_DIR" not in services.spec(name)["EnvironmentVariables"]


def test_a_job_that_sends_no_mail_carries_no_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / ".claude-sessionkit"))
    assert "CLAUDE_CONFIG_DIR" not in services.spec("mouth-sounds")["EnvironmentVariables"]
