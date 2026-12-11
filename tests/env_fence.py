"""The env fence: the variables ``tests/conftest.py`` pops or sets before any test
module is imported, so the runner's own environment never reaches a test.

:data:`FENCE` is the table, ``name -> None`` (popped) or the value it is set to.
:func:`apply` does each entry to EVERY name in the variable's alias group
(``ears.envnames.group``): the NEW name wins over its OLD one (EARS-294), so a fence
that set only one of them would be bypassed by a runner that exports the other, and
a fenced sendmail would mail for real. ``tests/test_envnames.py`` holds this table
and the alias table together.
"""
import os
import shlex
import sys

from ears import envnames

_HERE = os.path.dirname(os.path.abspath(__file__))

#: The separator home every test sees: a path that never exists, under a root no test may
#: write (``tests/mouth/test_mouth_split.py`` holds it absent).
NO_SEPARATOR_HOME = "/nonexistent/sessionvoice-test/separator-home"

#: Where every mail variable points (EARS-506): a path that never exists, beside it.
MAIL_FENCE_ROOT = "/nonexistent/sessionvoice-test/mail"

FENCE: dict = {
    # ...nor take the runner's audio path: on a Linux host the keeper, has-input.sh, speak, the
    # mic check and `mouth devices` would ask pactl (docs/linux.md). Darwin keeps the macOS paths
    # the ones tested on any host; tests/test_pulse.py sets Linux where it means to.
    "EARS_AUDIO_OS": "Darwin",
    # ...nor reaches a real audio device (EARS-320): the host's choice of output device
    # never reaches a test.
    "MOUTH_DEVICE": None,
    # ...nor its settings file's `output` (EARS-361): with no --device and no env, `mouth say`
    # plays on it, so a runner that exports $MOUTH_SETTINGS would answer every
    # test that expects a refusal. The tests that want one set their own, in tmp.
    "MOUTH_SETTINGS": None,
    # ...nor a runner's talk socket mode (EARS-338 S6): TALK_UNIX_SOCKET would turn every
    # `talk serve` into socket mode and make `talk pair` refuse its 127.0.0.1 default.
    # tests/test_talk_unix.py sets it where it means to.
    "TALK_UNIX_SOCKET": None,
    # ...nor the runner's own voice (EARS-329): a caller's $MOUTH_VOICE outranks
    # the host file for `mouth say`, so a seat that exports one would answer over every
    # fixture's settings file. The env's own tests set it back with monkeypatch.
    "MOUTH_VOICE": None,
    # ...nor this machine's settings cascade (EARS-144): `mouth say` would read the
    # session, seat and agent layers of whatever seat runs the suite. "" turns it off;
    # the cascade's own tests set it back.
    "MOUTH_SESSION_BIN": "",
    # ...nor this machine's mail verifier (EARS-335): set at all, `message verify --json --trust`
    # never runs and no mail is signed. A test that wants a signed mail fakes the oracle
    # (tests/mouth/conftest.py `signed`), or puts its own `message` on PATH and unsets it.
    "MOUTH_VERIFY_BIN": "",
    # ...nor mail anyone (EARS-164): a dropped line's notice goes through this command
    # (it takes `message send`'s arguments since EARS-381), which ignores them, writes
    # nothing and exits 75. tests/mouth's fence points it at a fake `message send` that
    # delivers into the fenced HOME instead.
    "MOUTH_SENDMAIL": " ".join(shlex.quote(x) for x in (
        sys.executable, os.path.join(_HERE, "fixtures", "refuse_sendmail.py"))),
    "MOUTH_NOTICE": None,
    # ...nor speak a notice alert: outside tests/mouth every notice fails (the refusing
    # command above), so with the alert on by default the third failed notice would queue
    # an alert line in the mouth's queue. Off for every test, and no runner's count; the
    # alert's own tests (tests/mouth/test_mouth_notice_alert.py) set them where they mean to.
    "MOUTH_NOTICE_ALERT": "off",
    "MOUTH_NOTICE_ALERT_AFTER": None,
    # ...nor sign with a runner's mouth key (EARS-381): set, every notice a test sends
    # would carry it and must sign. The child env's own tests set fakes.
    "MOUTH_SIGNER_SOCK": None,
    "MOUTH_SIGNER_PUB": None,
    # ...nor mail a heard turn (EARS-381): keeper/ears-mail.py sends through this
    # command (`message send`'s arguments), so a test that runs it without --dry-run
    # reaches the refusing fixture, never the real `message`. Its own tests point it
    # at tests/fixtures/fake_message.py.
    "EARS_MAIL_MESSAGE": " ".join(shlex.quote(x) for x in (
        sys.executable, os.path.join(_HERE, "fixtures", "refuse_sendmail.py"))),
    # ...nor speak a mail alert: in tests every ears-mail send fails (the refusing fixture
    # above), so with the alert on by default the third failed send would run a real
    # `mouth say --alert` and queue a line (test_say_again_e2e asserts the queue holds one
    # replay). Off for every test, and no runner's count; the alert's own tests
    # (tests/test_ears_mail_alert.py) set them where they mean to.
    "EARS_MAIL_ALERT": "off",
    "EARS_MAIL_ALERT_AFTER": None,
    # ...nor sign with a runner's keeper key (EARS-381), as MOUTH_SIGNER_* above.
    "EARS_MAIL_SIGNER_SOCK": None,
    "EARS_MAIL_SIGNER_PUB": None,
    # ...nor the runner's own sessionvoice home (EARS-294 T7): $SESSIONVOICE_HOME outranks
    # $VOICEMODE_BASE_DIR, so a runner that exports it would send every test that sets only
    # the old name to the runner's real heard log. Tests set the one they mean.
    "SESSIONVOICE_HOME": None,
    "VOICEMODE_BASE_DIR": None,
    # ...nor the runner's recording switch (EARS-387): EARS_RECORD outranks ears.json, so a
    # runner that exports EARS_RECORD=1 would turn every default-off test on. The switch's
    # own tests set it where they mean to.
    "EARS_RECORD": None,
    "EARS_RECORD_DAYS": None,
    # ...and the call bot's two notices, which `ears recording status` reports (default on)
    "EARS_RECORD_NOTICE": None,
    "EARS_RECORD_SPOKEN_NOTICE": None,
    # ...nor the runner's heard hook settings (EARS-362): a runner that exports
    # EARS_HEARD_PARTIALS_ONLY=1 (or the hook's off switch, budget or line cap, under
    # either name) would change what every hook test is shown. Their tests set them.
    "EARS_HEARD_HOOK": None,
    "EARS_HEARD_BUDGET": None,
    "EARS_HEARD_MAX_LINES": None,
    "EARS_HEARD_PARTIALS_ONLY": None,
    # ...nor fetch the speech weights (EARS-419): `ears services install` prefetches about
    # 2.9 GB when it installs the speech server. Off for every test; the prefetch's own tests
    # (tests/test_services_prefetch.py) unset it and fake the fetch seam.
    "EARS_NO_PREFETCH": "1",
    # ...nor wait on the room's microphone: `ears services install` with listening on waits
    # up to the bound for the keeper's first beat, reading the heard log, the audio devices
    # file and system_profiler. Off for every test; test_services_install_checks' fence
    # unsets it and fakes every seam of the check.
    "EARS_MIC_CHECK_S": "0",
    # ...nor the runner's speech cache cap (EARS-478): install writes $MLX_AUDIO_CACHE_LIMIT
    # into the speech plist, so a runner that exports one (a hand-capped Mac does) would
    # change every plist a test writes. tests/test_services_speech_cache.py sets it.
    "MLX_AUDIO_CACHE_LIMIT": None,
    # ...nor the runner's room-hold switch (EARS-434): MOUTH_ROOM_HOLD=off would play every
    # room line at once, so a test of the default would pass or fail on the runner's shell.
    # tests/mouth/test_mouth_room_hold.py sets it where it means to.
    "MOUTH_ROOM_HOLD": None,
    # ...nor the runner's hold ceiling (EARS-531): $MOUTH_HOLD_MAX_S beats the settings
    # file, so a runner that exports one would release (or never release) every held line
    # a test waits on. tests/mouth/test_mouth_hold_max.py sets it where it means to.
    "MOUTH_HOLD_MAX_S": None,
    # ...nor the runner's instrumental switch: $MOUTH_MUSIC_INSTRUMENTAL beats every
    # settings layer, so a runner that exports it would decide every test of the
    # default. tests/mouth/test_mouth_instrumental_setting.py sets it where it means to.
    "MOUTH_MUSIC_INSTRUMENTAL": None,
    # ...nor the runner's separator: set at all, $MOUTH_SEPARATOR counts as a separator
    # present, so every eligible play in any test would start a split. A test that splits
    # sets it to tests/fixtures/fake_separator.py itself.
    "MOUTH_SEPARATOR": None,
    # ...nor the runner's installed one: the home is pinned to a path that never exists, so
    # no install stamp is ever found (and nothing could be written there). The install's
    # own tests set a home in tmp.
    "MOUTH_SEPARATOR_HOME": NO_SEPARATOR_HOME,
    # ...nor the fake separator's knobs (tests/fixtures/fake_separator.py): a runner that
    # exported one would fail or slow every split. Its tests set them where they mean to.
    "MOUTH_FAKE_SEPARATOR_LOG": None,
    "MOUTH_FAKE_SEPARATOR_FAIL": None,
    "MOUTH_FAKE_SEPARATOR_SLEEP": None,
    "MOUTH_FAKE_SEPARATOR_SPEECH": None,
    # ...nor the runner's log folder (EARS-483): $EARS_LOG_DIR moves every voice log
    # (ears.home.log_dir), so a runner that exports one would decide every test of the
    # default. The tests that move it set it themselves, in tmp.
    "EARS_LOG_DIR": None,
    # ...nor the live mail index (EARS-506): a test run indexed the runner's notmuch database.
    # notmuch's own variables and sessionmail's roots, home, notmuch and carrier point under
    # MAIL_FENCE_ROOT, a path that never exists; the profile and the XDG homes notmuch reads
    # a profile's config and database from are popped (they follow the session's HOME,
    # in tmp). tests/mail_fence.py pops every other SESSIONMAIL_* the runner exports, and
    # holds the rest of the fence: HOME, the refusing bin on PATH, the audit hook.
    "NOTMUCH_CONFIG": f"{MAIL_FENCE_ROOT}/notmuch-config",
    "NOTMUCH_DATABASE": f"{MAIL_FENCE_ROOT}/notmuch",
    "NOTMUCH_PROFILE": None,
    "XDG_CONFIG_HOME": None,
    "XDG_DATA_HOME": None,
    "MAIL_ROOT": f"{MAIL_FENCE_ROOT}/agents",
    "SESSION_MAIL_ROOT": f"{MAIL_FENCE_ROOT}/agents",
    "SESSIONMAIL_ROOT": f"{MAIL_FENCE_ROOT}/agents",
    "SESSIONMAIL_HOME": f"{MAIL_FENCE_ROOT}/sessionmail",
    "SESSIONMAIL_NOTMUCH": f"{MAIL_FENCE_ROOT}/bin/notmuch",
    "SESSIONMAIL_NOTMUCH_PROFILE": None,
    "SESSIONMAIL_INDEX": None,
    "SESSIONMAIL_SENDMAIL": f"{MAIL_FENCE_ROOT}/bin/sendmail",
    "SESSIONMAIL_VMAILBOX_GEN": f"{MAIL_FENCE_ROOT}/bin/vmailbox-gen",
    "MAILDIR": None,
    # ...nor reach the runner's systemd --user (the Linux path of `ears services`,
    # src/ears/services_systemd.py): sessionplatform runs the program these name, and a path
    # that never exists answers "systemd is not here" instead of enabling a real unit. The
    # runner's choice of manager is popped too: a host's own decides (launchd on macOS,
    # systemd on Linux). tests/test_services_systemd.py points them at a fake.
    "SESSIONPLATFORM_SYSTEMCTL": "/nonexistent/sessionvoice-test/systemctl",
    "SESSIONKIT_SYSTEMCTL": "/nonexistent/sessionvoice-test/systemctl",
    "SESSIONPLATFORM_SERVICE_MANAGER": None,
    "SESSIONKIT_SERVICE_MANAGER": None,
}

#: The mail fence's entries in :data:`FENCE` (EARS-506): tests/mail_fence.py holds every
#: child's env to these, under every alias.
MAIL_FENCED = ("NOTMUCH_CONFIG", "NOTMUCH_DATABASE", "NOTMUCH_PROFILE", "XDG_CONFIG_HOME",
               "XDG_DATA_HOME", "MAIL_ROOT", "SESSION_MAIL_ROOT", "SESSIONMAIL_ROOT",
               "SESSIONMAIL_HOME", "SESSIONMAIL_NOTMUCH", "SESSIONMAIL_NOTMUCH_PROFILE",
               "SESSIONMAIL_INDEX", "SESSIONMAIL_SENDMAIL", "SESSIONMAIL_VMAILBOX_GEN", "MAILDIR")


#: What ``tests/mouth/conftest.py`` fences for EVERY mouth test (its ``heard_box``
#: fixture, through :func:`fence_test`): ``"set"`` to a fake the fixture makes in tmp,
#: or ``None``, popped. Each under every name it has, like :data:`FENCE`; the reasons
#: are in that conftest's docstring. ``tests/test_envnames.py`` holds this table to the
#: alias table too.
MOUTH_TEST_FENCE: dict = {
    "MOUTH_HEARD_BOX": "set",
    "MOUTH_MAILBOX": None,
    "MOUTH_MAIL_LOG": None,
    "MOUTH_TTS_KEY": None,
    "OPENAI_API_KEY": None,
    "MOUTH_MPV_SOCKET": "set",
    "MOUTH_SENDMAIL": "set",
    "MOUTH_FAKE_MAIL_ROOT": "set",
    "MOUTH_NOTICE": None,
    "MOUTH_FAKE_SENDMAIL_SLEEP": None,
    "MOUTH_FAKE_SENDMAIL_EXIT": None,
}


def setenv(monkeypatch, name, value) -> None:
    """``monkeypatch.setenv`` under every name of ``name``'s alias group, so neither
    name a runner exports survives (EARS-294: the new name wins over the old)."""
    for n in envnames.group(name):
        monkeypatch.setenv(n, value)


def delenv(monkeypatch, name) -> None:
    """``monkeypatch.delenv`` under every name of ``name``'s alias group: a test that
    clears only the new name would still read a runner's old one."""
    for n in envnames.group(name):
        monkeypatch.delenv(n, raising=False)


def fence_test(monkeypatch, values: dict) -> None:
    """Apply :data:`MOUTH_TEST_FENCE` through ``monkeypatch``. ``values`` gives each
    ``"set"`` entry its fake (a KeyError names one the caller forgot)."""
    for name, kind in MOUTH_TEST_FENCE.items():
        if kind is None:
            delenv(monkeypatch, name)
        else:
            setenv(monkeypatch, name, values[name])


def apply(environ=None, fence=None) -> None:
    """Pop or set each fenced variable under every one of its names."""
    env = os.environ if environ is None else environ
    for name, value in (FENCE if fence is None else fence).items():
        for n in envnames.group(name):
            if value is None:
                env.pop(n, None)
            else:
                env[n] = value
