"""EARS-388: sessionmail's ``message`` is found where uv installs it, not on PATH alone.

On a host whose ears-mail plist predates the wider PATH, launchd ran ears-mail with
``/usr/bin:/bin:/usr/sbin:/sbin``. ``message`` is a uv tool
(``~/.local/share/uv/tools/sessionmail/bin/message``, linked into ``~/.local/bin``),
so a PATH-only lookup failed every send with 127 and every heard turn was dropped.

``ears.message_bin`` is the rule: PATH, then each of ``KNOWN`` under HOME. Its copies
(``keeper/ears-mail.py``'s ``resolve_message``, ``keeper/ears-keeper.sh``'s
``mail_me``) are held to it here, over the same fake HOMEs. The launchd-PATH
regressions themselves sit beside the code they guard, importing nothing new, so they
fail at d4dc5e5 on the bug and not on an import: ``tests/test_ears_mail.py`` and
``tests/mouth/test_mouth_sendmail_fence.py``. HOME is always a tmp dir
and is passed in: a lookup that read the real ``~`` would find this machine's real
``message`` (rca-001's test-fence pitfall). The mouth's two callers are tested in
``tests/mouth/test_mouth_message_bin.py``.
"""
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ears import message_bin
from fake_program import WINDOWS, program, same
from test_ears_mail import FAKE, em_module, turn

ROOT = Path(__file__).resolve().parents[1]
KEEPER = ROOT / "keeper" / "ears-keeper.sh"
BASH = shutil.which("bash") or "/bin/bash"
#: launchd's PATH when a plist names none: neither uv directory is on it
LAUNCHD_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
LINK, UV = ((".local/bin/message.exe", "AppData/Roaming/uv/tools/sessionmail/Scripts/message.exe") if WINDOWS else
            (".local/bin/message", ".local/share/uv/tools/sessionmail/bin/message"))
bash_only = pytest.mark.skipif(WINDOWS, reason="the shell keeper: Windows runs ears.keeper")


def install(home: Path, link: bool = True, script: str | None = None) -> Path:
    """sessionmail's ``message`` as uv lays it out under HOME: the program in uv's tool
    dir (by default a stand-in that runs the fake ``message send``), linked into
    ~/.local/bin."""
    prog = home / UV
    program(prog, FAKE)
    if script is not None:
        prog.write_text(script)
    if link:
        (home / LINK).parent.mkdir(parents=True)
        if WINDOWS:
            shutil.copy(prog, home / LINK)      # as uv does there
        else:
            (home / LINK).symlink_to(prog)
    return prog


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def empty_path(tmp_path):
    """A PATH with nothing on it: no host's own `message` can answer."""
    d = tmp_path / "empty-bin"
    d.mkdir()
    return str(d)


# -- the rule: ears.message_bin ------------------------------------------------------

def test_the_known_locations_are_uvs_link_then_its_tool_dir():
    assert message_bin.NAME == "message"
    assert message_bin.KNOWN == (LINK, UV)


def test_a_launchd_path_finds_the_uv_link(home):
    install(home)
    assert message_bin.find({"PATH": LAUNCHD_PATH, "HOME": str(home)}) == str(home / LINK)


def test_with_no_link_the_uv_tool_dir_answers(home):
    prog = install(home, link=False)
    assert message_bin.find({"PATH": LAUNCHD_PATH, "HOME": str(home)}) == str(prog)


def test_path_is_looked_at_first(home, tmp_path):
    install(home)
    first = program(tmp_path / "bin" / "message")
    assert same([message_bin.find({"PATH": str(first.parent), "HOME": str(home)})], first)


@pytest.mark.skipif(WINDOWS, reason="no execute bit there")
def test_a_file_that_is_not_executable_is_not_message(home, empty_path):
    prog = install(home, link=False)
    prog.chmod(0o644)
    assert message_bin.find({"PATH": empty_path, "HOME": str(home)}) is None


def test_home_is_the_environs_and_none_is_looked_for_without_one(home, empty_path):
    install(home)
    assert message_bin.find({"PATH": empty_path}) is None
    assert message_bin.where_looked({"PATH": empty_path}) == "PATH (no HOME)"
    assert message_bin.where_looked({"HOME": str(home)}) == f"PATH, ~/{LINK}, ~/{UV}"


def test_a_named_command_is_split_as_ears_mail_splits_it():
    em = em_module()
    for text in ("message send", "'/a b/message' --x", r"C:\\kit\\message.exe --x", ""):
        assert message_bin.split(text) == em.split_command(text), text


def _windows_copy(text: str, name: str):
    """What the KNOWN tuple of TEXT is on Windows, read there or here."""
    m = re.search(rf"^{name} = (\(.*?\)\))\n", text, re.S | re.M)
    assert m, name

    class nt:
        name = "nt"
    return eval(m.group(1), {"os": nt})  # noqa: S307 - this repo's own source


def test_on_windows_both_copies_look_for_the_exe_in_uvs_windows_folders():
    want = (".local/bin/message.exe", "AppData/Roaming/uv/tools/sessionmail/Scripts/message.exe")
    assert _windows_copy(Path(message_bin.__file__).read_text(), "KNOWN") == want
    assert _windows_copy((ROOT / "keeper" / "ears-mail.py").read_text(),
                         "KNOWN_MESSAGE") == want


# -- ears-mail's copy -----------------------------------------------------------------

def test_ears_mails_copy_is_the_rules():
    assert em_module().KNOWN_MESSAGE == message_bin.KNOWN


def test_ears_mail_message_still_wins(home, tmp_path):
    """An explicit $EARS_MAIL_MESSAGE is what runs, even with `message` installed."""
    install(home)
    fake = program(tmp_path / "bin" / "fake")
    em = em_module()
    env = {"PATH": LAUNCHD_PATH, "HOME": str(home), "EARS_MAIL_MESSAGE": f"{fake} --x"}
    assert em.resolve_message(env) == ([str(fake), "--x"], "")
    # named but not there: refused, never swapped for the installed one
    cmd, why = em.resolve_message(dict(env, EARS_MAIL_MESSAGE=str(tmp_path / "gone")))
    assert cmd is None
    assert why == (f"no message binary ($EARS_MAIL_MESSAGE: {tmp_path / 'gone'} is not an "
                   f"executable on PATH; it is sessionmail's)")


def test_ears_mail_with_no_message_anywhere_is_127_and_says_where_it_looked(
        home, empty_path, monkeypatch):
    em = em_module()
    monkeypatch.delenv("EARS_MAIL_MESSAGE", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", empty_path)
    monkeypatch.setattr(em, "_MESSAGE", None)
    m = em.mail_for(turn(1, "Hey Ivy.", seq=1), ["ivy"], {"ivy": "call"})
    code, mid, why = em.send(m, "ears", "host1")
    assert (code, mid) == (127, None)
    assert why == (f"no message binary (message is not an executable on PATH, "
                   f"~/{LINK}, ~/{UV}; it is sessionmail's)")
    assert why == (f"no message binary (message is not an executable on "
                   f"{message_bin.where_looked({'HOME': str(home)})}; it is sessionmail's)")


# -- the keeper's shell copy ------------------------------------------------------------

def _mail_me() -> str:
    m = re.search(r"^mail_me\(\) \{.*?^\}\n", KEEPER.read_text(), re.S | re.M)
    assert m, "mail_me() not found"
    return m.group(0)


def _keeper_mail(home: Path, path: str, tmp_path: Path) -> tuple:
    rec = tmp_path / "calls.jsonl"
    env = {"PATH": path, "HOME": str(home), "EARS_FAKE_MESSAGE_LOG": str(rec)}
    # mail_me's sender (ears-mail.py keeper-send) on this python, its run in tmp_path
    helper = (f"PY={shlex.quote(sys.executable)}\n"
              f"MAIL_HELPER={shlex.quote(str(ROOT / 'keeper' / 'ears-mail.py'))}\n"
              f"MAIL_STATE={shlex.quote(str(tmp_path / 'keeper-mail.json'))}\n"
              f"CONF={shlex.quote(str(tmp_path / 'ears.json'))}")
    script = "\n".join(['note() { echo "NOTE $*"; }', helper, "NOTIFY=someone", _mail_me(),
                        'mail_me "ears: capture restarted on x at 12:00 EOM"'])
    out = subprocess.run([BASH, "-c", script], env=env, capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip(), rec


@bash_only
def test_keepers_copy_looks_in_the_rules_places():
    body = _mail_me()
    for rel in message_bin.KNOWN:
        assert f'"$HOME/{rel}"' in body, rel
    assert body.index("command -v message") < body.index(f'"$HOME/{message_bin.KNOWN[0]}"') \
        < body.index(f'"$HOME/{message_bin.KNOWN[1]}"')


@bash_only
def test_keeper_mails_under_a_launchd_path(home, tmp_path):
    install(home, script='#!/bin/sh\necho "$0 $*" >> "$EARS_FAKE_MESSAGE_LOG"\n')
    out, rec = _keeper_mail(home, LAUNCHD_PATH, tmp_path)
    assert out == ""
    assert rec.read_text() == (f"{home / LINK} send someone -s "
                               "ears: capture restarted on x at 12:00 EOM --no-body\n")


@bash_only
def test_keeper_with_no_message_anywhere_says_so(home, empty_path, tmp_path):
    out, rec = _keeper_mail(home, empty_path, tmp_path)
    assert out == ("NOTE mail FAILED (no message binary on PATH, "
                   "~/.local/bin or ~/.local/share/uv/tools/sessionmail/bin): "
                   "ears: capture restarted on x at 12:00 EOM")
    assert not rec.exists()
