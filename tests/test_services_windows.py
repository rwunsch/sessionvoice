"""`ears services install|uninstall|status` on Windows: the Linux steps, with Task Scheduler.

The scheduler here is TaskScheduler itself with `schtasks` answered in memory, so the job files
are the real ones and nothing reaches a real scheduler. The real one is tried by hand on the
test VM (sessionplatform's tests/test_schtasks.py says what was run)."""
import json
import shutil

import pytest
from sessionplatform.services import Ran, TaskScheduler
from sessionplatform.services.schtasks import task_name

from ears import cli, services, services_systemd
from test_services_install_checks import fence  # noqa: F401  (a fixture)

KEEPER = "dev.sessionkit.voice.ears-keeper"
MAIL = "dev.sessionkit.voice.ears-mail"
MOUTH = "dev.sessionkit.voice.ears-mouth"


class Scheduler(TaskScheduler):
    def __init__(self, folder):
        super().__init__(job_dir=folder, python=r"C:\kit\pythonw.exe", user="PC\\someone", stop_wait_s=0, start_wait_s=0)
        self.tasks, self.asked, self.refuses = set(), [], ""

    def schtasks(self, *args):
        self.asked.append(args)
        verb, name = args[0], args[args.index("/TN") + 1]
        if verb == self.refuses:
            return Ran(1, "ERROR: Access is denied.", "schtasks")
        if verb == "/Create":
            self.tasks.add(name)
        elif name not in self.tasks:
            return Ran(1, "ERROR: The system cannot find the file specified.", "schtasks")
        elif verb == "/Delete":
            self.tasks.discard(name)
        return Ran(0, "", "schtasks")

    def verbs(self):
        return [(a[0], a[a.index("/TN") + 1]) for a in self.asked if a[0] != "/Query"]


@pytest.fixture
def win(fence, monkeypatch, tmp_path):  # noqa: F811
    real = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda cmd, *a, **k: None if cmd == "launchctl" else real(cmd, *a, **k))
    s = Scheduler(tmp_path / "jobs")
    monkeypatch.setattr(services_systemd, "current", lambda: s)
    monkeypatch.setattr(services, "WINDOWS", True)
    monkeypatch.setattr(services, "weights_status", lambda: [])
    monkeypatch.setenv("EARS_PY", r"C:\Program Files\kit\python.exe")
    return s


def _job(win, label):
    return json.loads(win.job_path(label).read_text())


def test_the_keeper_is_the_python_one(win):
    d = services.spec("keeper")
    assert d["ProgramArguments"] == [r"C:\Program Files\kit\python.exe", "-m", "ears.keeper", "default"]
    assert d["AbandonProcessGroup"] is True


def test_path_and_the_mouth_command_are_written_as_windows_reads_them(win):
    d = services.spec("mail")
    path = d["EnvironmentVariables"]["PATH"].split(";")
    assert any(p.endswith("System32") for p in path) and "/usr/bin" not in path
    argv = d["ProgramArguments"]
    assert argv[argv.index("--mouth") + 1] == r'"C:\Program Files\kit\python.exe" -m mouth'


def test_install_makes_and_starts_one_task_a_job(win, capsys):
    assert cli.main(["services", "install", "--no-agent", "--only", "keeper,mouth"]) == 0
    out = capsys.readouterr().out
    assert win.verbs() == [(v, task_name(x)) for x in (KEEPER, MOUTH) for v in ("/Create", "/Run")]
    assert _job(win, KEEPER)["env"][services.MARKER[0]] == services.MARKER[1]
    assert "systemd" not in out and "Linux" not in out


def test_a_second_install_stops_ours_first(win, capsys):
    argv = ["services", "install", "--no-agent", "--only", "mouth"]
    assert cli.main(argv) == 0 and cli.main(argv) == 0
    assert [v for v, _ in win.verbs()] == ["/Create", "/Run", "/End", "/Create", "/Run"]


def test_the_mac_only_job_is_refused_by_this_systems_name(win, capsys):
    assert cli.main(["services", "install", "--only", "speech"]) == 2
    got = capsys.readouterr()
    assert "skipped on Windows" in got.out and "nothing to install on Windows" in got.err
    assert win.verbs() == [] and not win.job_dir().exists()


def test_a_dry_run_shows_the_job_and_changes_nothing(win, capsys):
    assert cli.main(["services", "install", "--dry-run", "--no-agent", "--only", "keeper"]) == 0
    assert '"ears.keeper"' in capsys.readouterr().out
    assert win.asked == [] and not win.job_dir().exists()


def test_a_task_the_scheduler_refuses_is_one_line(win, capsys):
    win.refuses = "/Create"
    assert cli.main(["services", "install", "--no-agent", "--only", "mouth"]) == 2
    err = capsys.readouterr().err
    assert "Task Scheduler cannot be reached" in err and "Access is denied" in err


def test_a_hand_made_job_is_left_alone_by_install_and_uninstall(win, capsys):
    win.job_dir().mkdir()
    by_hand = json.dumps({"label": MOUTH, "argv": [r"C:\x.exe"]})
    win.job_path(MOUTH).write_text(by_hand)
    cli.main(["services", "install", "--no-agent", "--only", "mouth"])
    out = capsys.readouterr().out
    assert "a hand-made" in out and "schtasks /End" in out
    cli.main(["services", "uninstall", "--only", "mouth"])
    assert win.job_path(MOUTH).read_text() == by_hand and win.verbs() == []


def test_uninstall_deletes_the_task_and_its_files(win, capsys):
    cli.main(["services", "install", "--no-agent", "--only", "mouth"])
    assert cli.main(["services", "uninstall", "--only", "mouth"]) == 0
    assert win.tasks == set() and list(win.job_dir().iterdir()) == []


def test_status_names_windows_and_each_job(win, capsys):
    cli.main(["services", "install", "--no-agent", "--only", "mouth"])
    capsys.readouterr()
    assert cli.main(["services", "status"]) == 0
    out = capsys.readouterr().out
    assert "speech skipped on Windows" in out and "keeper not installed" in out
    assert "mouth  installed, not running" in out and "ears-mouth.log" in out


def test_every_service_and_what_it_starts_talks_utf8(monkeypatch):
    monkeypatch.setattr(services, "WINDOWS", True)
    assert services.spec("mouth")["EnvironmentVariables"]["PYTHONUTF8"] == "1"
    monkeypatch.setattr(services, "WINDOWS", False)
    assert "PYTHONUTF8" not in services.spec("mouth")["EnvironmentVariables"]
