"""`ears services install|uninstall|status` on Linux: the same jobs as systemd --user units.

On a host with no launchctl and systemd --user running, each job install would write as a
launchd plist (services.spec) is mapped onto sessionplatform's JobSpec and written as
~/.config/systemd/user/<label>.service, then started with `systemctl --user enable --now`.
The jobs whose program is macOS-only (stt: Apple speech; speech: mlx-audio; speakers: the
mlx diarizer) are skipped with one line each, never installed.

Every test runs under the install fence's temp HOME, with launchctl missing (shutil.which
answers None, and running it fails the test) and systemctl a fake (tests/fake_systemctl.py,
its argv logged): nothing here reaches the real systemd or writes under the real HOME."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from sessionplatform.services import JobSpec

from ears import cli, service_files, services, services_systemd as linux
from fake_systemctl import FakeSystemctl
from test_services_install_checks import fence  # noqa: F401  (a fixture)

KEEPER = "dev.sessionkit.voice.ears-keeper"
MAIL = "dev.sessionkit.voice.ears-mail"
MOUTH = "dev.sessionkit.voice.ears-mouth"
SOUNDS = ("dev.sessionkit.voice.ears-sounds", "dev.sessionkit.voice.mouth-sounds")


@pytest.fixture
def sd(fence, monkeypatch, tmp_path):  # noqa: F811
    """The fence, on Linux: no launchctl (looked up: None; run: the test fails), systemd
    --user chosen, and systemctl the fake. Yields the fake; fence is fake.fence."""
    real = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda cmd, *a, **k: None if cmd == "launchctl" else real(cmd, *a, **k))

    def no_launchctl(*a):
        fence["calls"]["launchctl"].append(a)
        raise AssertionError(f"launchctl {a} on Linux")
    monkeypatch.setattr(services, "_launchctl", no_launchctl)
    fake = FakeSystemctl(tmp_path)
    monkeypatch.setenv("SESSIONPLATFORM_SERVICE_MANAGER", "systemd")
    monkeypatch.setenv("SESSIONPLATFORM_SYSTEMCTL", str(fake.program))
    monkeypatch.setattr(services, "weights_status", lambda: [])
    for k in ("EARS_RUN", "EARS_PY"):
        monkeypatch.delenv(k, raising=False)
    fake.fence = fence
    fake.home = Path(os.environ["HOME"])
    fake.units = fake.home / ".config/systemd/user"
    return fake


def _verbs(fake):
    """The systemctl calls that change the manager (show and list-units only look)."""
    return [c[1:] for c in fake.calls() if c[1] not in ("show", "list-units")]


def _ours_unit(fake, label, extra=""):
    fake.units.mkdir(parents=True, exist_ok=True)
    (fake.units / f"{label}.service").write_text(
        "[Unit]\nDescription=x\n\n[Service]\nExecStart=/bin/true\n"
        f'Environment="{services.MARKER[0]}={services.MARKER[1]}"\n{extra}'
        "\n[Install]\nWantedBy=default.target\n")


def _hand_unit(fake, label):
    fake.units.mkdir(parents=True, exist_ok=True)
    (fake.units / f"{label}.service").write_text(
        "[Unit]\nDescription=by hand\n\n[Service]\nExecStart=/bin/true\n\n[Install]\nWantedBy=default.target\n")


# ---- the mapping: a launchd plist dict onto a JobSpec -----------------------------------------

def test_keeper_maps_every_plist_field(sd):
    d = services.spec("keeper", notify="ops@example.invalid")
    s = linux.job_spec("keeper", d)
    assert isinstance(s, JobSpec)
    assert s.label == KEEPER == d["Label"]
    assert list(s.argv) == d["ProgramArguments"]
    assert s.env == d["EnvironmentVariables"] and s.env[services.MARKER[0]] == services.MARKER[1]
    assert s.env["EARS_NOTIFY"] == "ops@example.invalid"
    assert s.workdir == d["WorkingDirectory"]
    assert s.keepalive is True and s.throttle == 10 and s.run_at_load is True
    assert s.stdout == s.stderr == d["StandardOutPath"] == str(services.LOGS / "ears-keeper.log")


def test_keeper_keeps_its_captures_across_a_restart(sd):
    """launchd's AbandonProcessGroup is systemd's KillMode=process: a keeper restart
    leaves the captures it started running, as the keeper on a Mac does."""
    d = services.spec("keeper", notify="ops@example.invalid")
    assert d.get("AbandonProcessGroup") is True
    assert linux.job_spec("keeper", d).abandon_group is True
    assert linux.job_spec("mail", services.spec("mail", notify="ops@example.invalid")).abandon_group is False


def test_mail_maps_its_arguments_and_log(sd):
    d = services.spec("mail")
    s = linux.job_spec("mail", d)
    assert s.label == MAIL
    assert list(s.argv) == d["ProgramArguments"] and "--to" in s.argv and "device" in s.argv
    assert s.stdout == str(services.LOGS / "ears-mail.log")
    assert s.keepalive is True


def test_sounds_keep_alive_on_failure_only(sd):
    """KeepAlive {SuccessfulExit: false}: a STOP file's exit 0 stays down (Restart=on-failure)."""
    for job, throttle in (("ears-sounds", 10), ("mouth-sounds", 30)):
        s = linux.job_spec(job, services.spec(job))
        assert s.keepalive == "on-failure" and s.throttle == throttle


def test_the_mac_only_jobs_are_named():
    assert set(linux.MAC_ONLY) == {"stt", "speech", "speakers"}
    for why in linux.MAC_ONLY.values():
        assert "macOS" in why or "Apple" in why


# ---- install ----------------------------------------------------------------------------------

def test_install_keeper_and_mail_writes_units_and_starts_them(sd, capsys):
    rc = cli.main(["services", "install", "--only", "keeper,mail", "--no-agent"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    for label in (KEEPER, MAIL):
        unit = sd.units / f"{label}.service"
        text = unit.read_text()
        assert f"Environment={services.MARKER[0]}=" in text.replace('"', "")
        assert "Restart=always" in text and "WantedBy=default.target" in text
        assert ["enable", "--now", f"{label}.service"] in _verbs(sd)
        assert f"{unit}" in out
    assert "daemon-reload" in [v[0] for v in _verbs(sd)]
    assert f"keeper loaded  {sd.units / (KEEPER + '.service')}" in out
    assert f"mail   loaded  {sd.units / (MAIL + '.service')}" in out
    assert sd.fence["calls"]["launchctl"] == []
    assert not (sd.home / "Library/LaunchAgents").exists()
    assert "launchctl" not in out + err and "Traceback" not in err
    assert "systemd --user services" in out and "launchd" not in out
    for job in ("keeper", "mail"):
        assert json.loads(service_files.path_for(job).read_text())["enabled"] is True


def test_install_keeper_unit_runs_what_the_plist_runs(sd, capsys):
    assert cli.main(["services", "install", "--only", "keeper", "--no-agent"]) == 0
    from sessionplatform.services.systemd import parse_unit
    got = parse_unit((sd.units / f"{KEEPER}.service").read_text())
    want = services.spec("keeper")
    assert got["ProgramArguments"] == want["ProgramArguments"]
    assert got["EnvironmentVariables"] == want["EnvironmentVariables"]
    assert got["StandardOutPath"] == want["StandardOutPath"]
    assert got["WorkingDirectory"] == want["WorkingDirectory"]


def test_bare_install_skips_speech_and_installs_the_rest(sd, capsys):
    rc = cli.main(["services", "install", "--no-agent"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    assert "speech skipped on Linux: " in out and "not installed" in out
    started = {v[2] for v in _verbs(sd) if v[:2] == ["enable", "--now"]}
    assert started == {f"{l}.service" for l in (MOUTH, KEEPER, MAIL, *SOUNDS)}
    assert not (sd.units / "dev.sessionkit.voice.mlx-audio.service").exists()
    assert sd.fence["calls"]["launchctl"] == []


@pytest.mark.parametrize("argv", [["--only", "speakers"], ["--only", "stt"], ["--apple", "--only", "stt"]],
                         ids=lambda a: " ".join(a))
def test_only_mac_only_jobs_refuses_and_writes_nothing(sd, capsys, argv):
    rc = cli.main(["services", "install", *argv])
    out, err = capsys.readouterr()
    assert rc == 2
    assert "skipped on Linux: " in out
    assert "nothing to install on Linux" in err and "Traceback" not in err
    assert not sd.units.exists() and _verbs(sd) == []


def test_dry_run_prints_units_and_changes_nothing(sd, capsys):
    rc = cli.main(["services", "install", "--only", "keeper,mail", "--no-agent", "--dry-run"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    assert f"--- {sd.units / (KEEPER + '.service')}\n[Unit]" in out
    assert f"--- {sd.units / (MAIL + '.service')}\n[Unit]" in out
    assert sd.calls() == [] and not sd.units.exists()
    assert not service_files.path_for("keeper").exists()


def test_reinstall_stops_ours_before_it_is_replaced(sd, capsys):
    _ours_unit(sd, KEEPER)
    assert cli.main(["services", "install", "--only", "keeper", "--no-agent"]) == 0
    verbs = _verbs(sd)
    assert verbs.index(["disable", "--now", f"{KEEPER}.service"]) < verbs.index(
        ["enable", "--now", f"{KEEPER}.service"])
    assert "/bin/true" not in (sd.units / f"{KEEPER}.service").read_text()


def test_a_hand_made_unit_at_our_label_is_left_alone(sd, capsys):
    _hand_unit(sd, MAIL)
    before = (sd.units / f"{MAIL}.service").read_text()
    rc = cli.main(["services", "install", "--only", "keeper,mail", "--no-agent"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    assert (sd.units / f"{MAIL}.service").read_text() == before
    assert not any(MAIL + ".service" in v for v in _verbs(sd))
    assert f"mail   SKIPPED: a hand-made {MAIL} unit" in out
    assert "systemctl --user disable --now" in out
    f = json.loads(service_files.path_for("mail").read_text())
    assert f["enabled"] is False and "hand-made" in f["note"]


def test_a_unit_that_does_not_start_is_failed_and_exit_2(sd, capsys):
    sd.state["enable_rc"] = 1
    sd.save()
    rc = cli.main(["services", "install", "--only", "keeper", "--no-agent"])
    out, err = capsys.readouterr()
    assert rc == 2
    assert "keeper FAILED: " in out
    assert "FAILED: keeper did not load" in err
    assert f"journalctl --user -u {KEEPER}.service" in err
    assert not service_files.path_for("keeper").exists()


def test_no_user_bus_is_one_line_not_a_traceback(sd, capsys):
    sd.state["nobus"] = True
    sd.save()
    rc = cli.main(["services", "install", "--only", "keeper", "--no-agent"])
    out, err = capsys.readouterr()
    assert rc == 2
    assert "systemd --user cannot be reached" in err and "Traceback" not in err
    # asked before anything is written: no unit, no ears.json, no log folder
    assert not sd.units.exists() and not Path(os.environ["EARS_CONF"]).exists()
    assert not services.LOGS.exists()


def test_agent_refusal_still_refuses_on_linux(sd, capsys):
    rc = cli.main(["services", "install", "--only", "mail"])
    out, err = capsys.readouterr()
    assert rc == 2 and "REFUSED: no --agent NAME" in err
    assert sd.calls() == [] and not sd.units.exists()


# ---- uninstall --------------------------------------------------------------------------------

def test_uninstall_removes_ours_and_leaves_a_hand_made_one(sd, capsys):
    _ours_unit(sd, KEEPER)
    _hand_unit(sd, MAIL)
    rc = cli.main(["services", "uninstall", "--only", "keeper,mail"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    assert not (sd.units / f"{KEEPER}.service").exists()
    assert (sd.units / f"{MAIL}.service").exists()
    assert ["disable", "--now", f"{KEEPER}.service"] in _verbs(sd)
    assert not any(MAIL + ".service" in v for v in _verbs(sd))
    assert "keeper removed" in out and f"left the hand-made {MAIL}" in out
    assert json.loads(service_files.path_for("keeper").read_text())["enabled"] is False
    assert sd.fence["calls"]["launchctl"] == []


def test_uninstall_dry_run_asks_systemctl_nothing(sd, capsys):
    _ours_unit(sd, KEEPER)
    rc = cli.main(["services", "uninstall", "--dry-run"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    assert sd.calls() == [] and (sd.units / f"{KEEPER}.service").exists()
    assert f"keeper would disable --now {KEEPER}.service" in out
    assert f"would delete {sd.units / (KEEPER + '.service')}" in out
    assert "speech skipped on Linux" in out
    assert not service_files.path_for("keeper").exists()


# ---- status -----------------------------------------------------------------------------------

def test_status_reads_systemd(sd, capsys):
    _ours_unit(sd, KEEPER)
    _ours_unit(sd, MAIL)
    sd.unit(KEEPER, ActiveState="active", SubState="running", MainPID="4242")
    sd.unit(MAIL, ActiveState="failed", SubState="failed", ExecMainCode="1", ExecMainStatus="1")
    rc = cli.main(["services", "status"])
    out, err = capsys.readouterr()
    assert rc == 0, out + err
    rows = out.splitlines()
    assert "keeper running, pid 4242" in rows
    assert any(r.startswith("mail   installed, not running (failed (failed))")
               and f"journalctl --user -u {MAIL}.service" in r for r in rows)
    assert "mouth  not installed" in rows
    for n in ("stt", "speakers"):
        assert any(r.startswith(f"{n:6s} skipped on Linux: ") for r in rows)
    assert sd.fence["calls"]["launchctl"] == [] and "launchctl" not in out
    assert all(v[0] == "show" for v in [c[1:] for c in sd.calls()])


def test_status_names_a_hand_made_unit(sd, capsys):
    _hand_unit(sd, MAIL)
    assert cli.main(["services", "status"]) == 0
    assert f"hand-made unit, not written by `ears services install`" in capsys.readouterr().out


def test_status_with_no_user_bus_is_one_line(sd, capsys):
    sd.state["nobus"] = True
    sd.save()
    rc = cli.main(["services", "status"])
    out, err = capsys.readouterr()
    assert rc == 2
    assert err.strip().splitlines()[-1].startswith("ears services: systemd --user cannot be reached")
    assert "Traceback" not in err


# ---- end to end: a child process, no patching --------------------------------------------------

def test_a_real_process_on_systemd_reads_the_fake(tmp_path):
    fake = FakeSystemctl(tmp_path)
    fake.unit(KEEPER, ActiveState="active", SubState="running", MainPID="77")
    home = tmp_path / "home"
    units = home / ".config/systemd/user"
    units.mkdir(parents=True)
    (units / f"{KEEPER}.service").write_text("[Service]\nExecStart=/bin/true\n")
    empty = tmp_path / "bin"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty), "HOME": str(home),
           "SESSIONPLATFORM_SERVICE_MANAGER": "systemd", "SESSIONPLATFORM_SYSTEMCTL": str(fake.program)}
    r = subprocess.run([sys.executable, "-c", "import sys; from ears import cli; "
                        "sys.exit(cli.main(['services', 'status']))"],
                       capture_output=True, text=True, env=env, cwd=Path(__file__).resolve().parents[1],
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert "keeper running, pid 77" in r.stdout.splitlines()
    assert "Traceback" not in r.stderr
    assert all(c[1] == "show" for c in fake.calls())


def test_a_fresh_final_is_whisper_not_the_macos_speech_server(sd, capsys):
    """mlx-audio on :8890 is macOS only: a fresh ears.json on Linux names whisper :2022
    (docs/linux.md), probed as any new final is, and no 15-minute cold wait for :8890."""
    assert cli.main(["services", "install", "--only", "keeper", "--no-agent"]) == 0
    out = capsys.readouterr().out
    conf = json.loads(Path(os.environ["EARS_CONF"]).read_text())
    assert conf["final"] == {"url": services.WHISPER_URL}
    assert sd.fence["calls"]["probe"] == [(services.WHISPER_URL, None)]
    assert ":8890" not in out


def test_an_ears_stt_url_still_wins_on_linux(sd, capsys, monkeypatch):
    monkeypatch.setenv("EARS_STT_URL", "http://127.0.0.1:9000/v1")
    assert cli.main(["services", "install", "--only", "keeper", "--no-agent"]) == 0
    conf = json.loads(Path(os.environ["EARS_CONF"]).read_text())
    assert conf["final"] == {"url": "http://127.0.0.1:9000/v1"}
