"""ears services on Linux and Windows: the same jobs, through sessionplatform.

On Linux they are systemd --user units, as told below. On Windows (WINDOWS) each is a Task
Scheduler task that starts sessionplatform's supervisor at logon, with a job file in place of
the unit; the steps, the skipped jobs and the hand-made rule are the same.

`ears services install|uninstall|status` on a host with no launchctl and systemd --user running
(sessionplatform.services.current() gives SystemdUser) comes here instead of services.install,
uninstall and status. macOS never does: the launchd path in services.py is unchanged.

Each job is the one services.spec() builds as a launchd plist dict, mapped onto a JobSpec
(job_spec): the same label (dev.sessionkit.voice.*), arguments, environment (MARKER included),
working directory and log paths. KeepAlive true is Restart=always, KeepAlive {SuccessfulExit:
false} is Restart=on-failure (a STOP file's exit 0 stays down), ThrottleInterval is RestartSec,
RunAtLoad is WantedBy=default.target. The unit is ~/.config/systemd/user/<label>.service
(SystemdUser.install writes it and reloads), started with `systemctl --user enable --now`.
AbandonProcessGroup (the keeper's) is KillMode=process (JobSpec.abandon_group): a keeper
restart leaves its running captures alone, as launchd's keeper does.

Not here, by design:
- the jobs whose program runs on macOS only (MAC_ONLY): Apple speech (stt), mlx-audio (speech)
  and the mlx diarizer (speakers). Each is skipped with one line and never installed; an
  install that names nothing else refuses (exit 2). Point the ears and the mouth at a speech
  server you run yourself (docs/linux.md).
- old labels, LEGACY renders and the launchd hand names (HAND): launchd-era labels that were
  never units, so nothing is moved or replaced.
- the install log, the speech weights and their prefetch.
A fresh ears.json gets FINAL (whisper :2022, docs/linux.md) where a Mac gets Parakeet on
mlx-audio's :8890; EARS_STT_URL still wins, and an ears.json that names one is kept.
A unit at our label without MARKER in its Environment= is hand-made, as a plist without it is
on macOS: left as it is, never overwritten, stopped or deleted, and ours is skipped.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from sessionplatform.services import (
    Failed,
    JobSpec,
    NoManager,
    SystemdUser,
    TaskScheduler,
    Unreachable,
    current,
    render_unit,
)
from sessionplatform.services.spec import plist_dict

from . import mic_check, service_files
from . import services as S

#: the jobs whose program runs on macOS only: skipped on Linux, one line each, never installed
MAC_ONLY = {
    "stt": "Apple speech (`ears serve` on the Swift helper `ears install --apple` builds) "
           "runs on macOS only",
    "speech": "mlx-audio runs on Apple silicon (macOS) only; run a speech server yourself and "
              "point final and tts at it (docs/linux.md)",
    "speakers": "the speaker side-car runs mlx-audio's diarizer, Apple silicon (macOS) only",
}
#: a fresh ears.json's final here: whisper.cpp on :2022 (docs/linux.md), never mlx-audio on :8890
FINAL = {"url": S.WHISPER_URL}
#: what the mail checks call the jobs here (services.mail_checks says "the launchd services")
SERVICES = "the systemd --user services"


@dataclass(frozen=True)
class Host:
    """What the lines call this system, its service manager and a job's file."""
    os: str
    manager: str
    file: str
    services: str
    turn_off: str      # how a person stops a hand-made job; {label}


LINUX = Host("Linux", "systemd --user", "unit", SERVICES, "systemctl --user disable --now {label}.service")
WINDOWS = Host("Windows", "Task Scheduler", "job file", "the Task Scheduler services",
               'schtasks /Change /TN "\\sessionkit\\{label}" /DISABLE and schtasks /End /TN "\\sessionkit\\{label}"')


def host(sd) -> Host:
    return WINDOWS if isinstance(sd, TaskScheduler) else LINUX


def backend() -> SystemdUser | TaskScheduler | None:
    """The backend of systemd --user or Task Scheduler when it is this host's, else None."""
    try:
        b = current()
    except NoManager:
        return None
    return b if isinstance(b, (SystemdUser, TaskScheduler)) else None


def installable(names) -> list[str]:
    """NAMES' jobs (sounds: its two) without the macOS-only ones."""
    return [n for n in S.jobs(names) if n not in MAC_ONLY]


def skipped_line(name: str, on: Host = LINUX) -> str:
    return f"{name:6s} skipped on {on.os}: {MAC_ONLY[name]}; not installed"


def _unit(name: str) -> str:
    return f"{S._label(name)}.service"


def job_spec(name: str, d: dict) -> JobSpec:
    """The launchd plist dict D (services.spec(NAME)) as a JobSpec: every field it carries,
    in neither manager's words."""
    ka = d.get("KeepAlive", False)
    if ka is True:
        keepalive: bool | str = True
    elif isinstance(ka, dict) and ka.get("SuccessfulExit") is False:
        keepalive = "on-failure"
    else:
        keepalive = False
    throttle = d.get("ThrottleInterval")
    return JobSpec(
        label=d["Label"],
        argv=tuple(str(a) for a in d["ProgramArguments"]),
        env={k: str(v) for k, v in (d.get("EnvironmentVariables") or {}).items()},
        workdir=d.get("WorkingDirectory"),
        keepalive=keepalive,
        throttle=int(throttle) if throttle is not None else None,
        stdout=d.get("StandardOutPath"),
        stderr=d.get("StandardErrorPath"),
        description=f"sessionvoice {name} ({d['Label']})",
        run_at_load=bool(d.get("RunAtLoad", False)),
        abandon_group=bool(d.get("AbandonProcessGroup", False)),
    )


def _ours_env(sd: SystemdUser, label: str, home: Path) -> dict | None:
    """The Environment= of the unit at LABEL when install wrote it (MARKER), else None."""
    job = sd.job(label, home)
    env = (job or {}).get("EnvironmentVariables") or {}
    return env if env.get(S.MARKER[0]) == S.MARKER[1] else None


def hand_unit(sd: SystemdUser, name: str, home: Path) -> tuple[str, Path] | None:
    """(label, unit file) when NAME's unit is on this host and install did not write it: no
    MARKER in its Environment=, or unreadable. None: no unit, or ours."""
    label = S._label(name)
    path = sd.job_path(label, home)
    if not path.exists() or _ours_env(sd, label, home) is not None:
        return None
    return label, path


def _hand_said(name: str, hand: tuple[str, Path], on: Host = LINUX) -> str:
    label, path = hand
    return (f"{name:6s} SKIPPED: a hand-made {label} {on.file} is at {path} (not written by `ears "
            f"services install`): it is left as it is, and ours would run beside it. To use ours: "
            f"{on.turn_off.format(label=label)}, move {path} away, then "
            f"`ears services install --only {S._service(name)}`")


def _talk_settings(sd: SystemdUser, hosts, home: Path) -> tuple[dict, list[str]]:
    """services.talk_settings, read from the talk unit install wrote (its TALK_ settings kept)."""
    old = _ours_env(sd, S._label("talk"), home) or {}
    env = {k: v for k, v in sorted(old.items()) if k.startswith(S.TALK_PREFIX)}
    if hosts is not None:
        env.pop(S.TALK_HOSTS, None)
        if hosts:
            env[S.TALK_HOSTS] = ",".join(sorted(hosts))
    return env, [k for k in env if k in old and not (hosts is not None and k == S.TALK_HOSTS)]


def _unreachable(e: Exception, on: Host = LINUX) -> int:
    print(f"ears services: {on.manager} cannot be reached from this shell: {e}", file=sys.stderr)
    return 2


def install(sd: SystemdUser, names, dry_run=False, agent=None, notify=None, no_prefetch=False,
            agent_why=None, hosts=None, listen=False) -> int:
    """services.install on systemd --user. The same checks before anything is written
    (preflight, Silero, mail, wake, notices, final, --listen, schemas), then for each job one
    unit, written and started. Exit 0; 2 for a refusal, a unit that did not start, a mic NOT
    HEARD or systemd unreachable; 3 when a service file could not be written."""
    try:
        return _install(sd, names, dry_run, agent, notify, no_prefetch, agent_why, hosts, listen)
    except (Unreachable, Failed) as e:
        return _unreachable(e, host(sd))


def _rendered(spec: JobSpec, on: Host) -> str:
    return render_unit(spec) if on is LINUX else json.dumps(plist_dict(spec), indent=2)


def _install(sd, names, dry_run, agent, notify, no_prefetch, agent_why, hosts, listen) -> int:
    on = host(sd)
    names = S.jobs(names)
    keeper_asked = "keeper" in names
    for n in names:
        if n in MAC_ONLY:
            print(skipped_line(n, on))
    mac = [n for n in names if n in MAC_ONLY]
    names = [n for n in names if n not in MAC_ONLY]
    if not names:
        print(f"{S.REFUSED}nothing to install on {on.os}: {', '.join(mac)} "
              f"{'runs' if len(mac) == 1 else 'run'} on macOS only (above)", file=sys.stderr)
        return 2
    if not dry_run:           # the user manager answers, before anything is written (a dry run asks nothing)
        sd.printed(S._label(names[0]))
    refused = False
    pre = S.preflight(names, agent_why)
    if pre.refused:
        S._refused_block(pre)
        if not dry_run:
            return 2
        names = [n for n in names if n not in pre.drop]
        refused = True
    if "keeper" in names:     # the model, before any unit: a keeper without it loops deaf
        ok, line = S.silero(dry_run, S.prefetch_off(no_prefetch))
        if not ok:
            print(f"{S.REFUSED}{line}", file=sys.stderr)
            return 2
        print(line)
    if not dry_run:
        S.LOGS.mkdir(parents=True, exist_ok=True)   # the units append their output there
    home = Path.home()
    hands = {n: h for n in names if (h := hand_unit(sd, n, home))}
    for n, h in hands.items():
        print(_hand_said(n, h, on))
    if "mail" in names:
        if "mail" not in hands:
            for line in S.mail_checks(dry_run, services=on.services):
                print(line)
        for line in S.wake_checks(agent, dry_run):
            print(line)
    to = S.notify_to(agent, notify)
    fell_back: list = []
    if "keeper" in names:
        print(S._notices_line(to))
        print(S.seed_stt(dry_run=dry_run, no_probe=S._no_probe(names), fell_back=fell_back,
                         listening=listen, default=FINAL))
        if listen:
            print(S.set_listen(dry_run))
        if not dry_run:
            print(S.install_schema())
    talk_env: dict = {}
    if "talk" in names and "talk" not in hands:
        talk_env, kept = _talk_settings(sd, hosts, home)
        print(S._talk_hosts_line(talk_env, kept).replace("the plist it replaces", f"the {on.file} it replaces"))
    keeper = S._KeeperLoad()
    failed: list[tuple[str, str]] = []
    unwritten: list[str] = []
    talk_loaded = False
    for n in names:
        if n in hands:
            if not dry_run and service_files.save(n, False, S.hand_runs(hands[n]), verb=S.INSTALL) is None:
                unwritten.append(n)
            continue
        spec = job_spec(n, S.spec(n, notify=to, talk_env=talk_env))
        path = sd.job_path(spec.label, home)
        if dry_run:
            print(f"--- {path}\n{_rendered(spec, on)}")
            continue
        if n == "mail":       # its --state's folder; ears-mail makes no directory
            S.mail_state().parent.mkdir(parents=True, exist_ok=True)
        if n in S.SOUNDS_FILES:   # the settings folder the watcher writes its defaults into
            S._sounds_settings(n).parent.mkdir(parents=True, exist_ok=True)
        if path.exists():     # ours, from before: stopped first, so the new one replaces it
            sd.unload(spec.label)
        sd.install(spec, home)
        if n == "keeper":     # the heard log's end, just before the new keeper can write to it
            keeper.start = mic_check.start_seq()
        r = sd.load(spec.label, home)
        if n == "keeper":
            keeper.loaded, keeper.at = r.rc == 0, S._mic_clock()
        print(f"{n:6s} {'loaded' if r.rc == 0 else 'FAILED: ' + r.words}  {path}")
        if r.rc != 0:
            failed.append((n, f"{r.words} ({sd.log_hint(spec.label)})"))
            continue
        if service_files.save(n, True, verb=S.INSTALL) is None:
            unwritten.append(n)
        if n == "talk":
            talk_loaded = True
    mic_failed = S.mic_step(names, dry_run, listen, hands, keeper, asked=keeper_asked)
    if failed:
        S._failed_block(failed, None)
    if "mail" in names and not dry_run and not failed and not mic_failed:
        print("proof  speak to the agent: it WAKES and answers. A heard line alone proves only the "
              "keeper; the mail is what pages it")
    if talk_loaded:
        print(S.TALK_PAIR)
    for fb in fell_back:
        print(S.fallback_said(fb, to))
    if refused or failed or mic_failed:
        return 2
    return service_files.EXIT_UNWRITTEN if unwritten else 0


def uninstall(sd: SystemdUser, names, dry_run: bool = False) -> int:
    """services.uninstall on systemd --user: each of NAMES' units install wrote is stopped,
    disabled and deleted; a hand-made one is left. Its service file is rewritten enabled false.
    A dry run asks systemctl nothing and changes nothing."""
    try:
        return _uninstall(sd, names, dry_run)
    except (Unreachable, Failed) as e:
        return _unreachable(e, host(sd))


def _uninstall(sd, names, dry_run) -> int:
    on = host(sd)
    home = Path.home()
    unwritten = False
    for n in S.jobs(names):
        if n in MAC_ONLY:
            print(skipped_line(n, on))
            continue
        label = S._label(n)
        path = sd.job_path(label, home)
        hand = hand_unit(sd, n, home)
        if hand:
            print(f"{n:6s} {'would leave' if dry_run else 'left'} the hand-made {label} "
                  f"({path}: not written by `ears services install`)")
        elif dry_run:
            print(f"{n:6s} would disable --now {_unit(n)}" if on is LINUX
                  else f"{n:6s} would stop and delete the task {label}")
            if path.exists():
                print(f"{n:6s} would delete {path}")
        elif path.exists():
            sd.remove(label, home)
        if dry_run:
            print(f"{n:6s} {'would be removed' if not hand else 'would be left'}")
            print(f"{n:6s} would write {service_files.path_for(n)} (enabled: false)")
            continue
        if not hand:
            print(f"{n:6s} removed")
        if service_files.save(n, False, hand and S.hand_runs(hand), verb=S.UNINSTALL) is None:
            unwritten = True
    if dry_run:
        print("dry run: nothing stopped, nothing deleted")
    return service_files.EXIT_UNWRITTEN if unwritten else 0


def _state(sd: SystemdUser, label: str, path: Path) -> str:
    got = sd.printed(label)
    if got is not None and got.pid:
        return f"running, pid {got.pid}"
    if got is None and not path.exists():
        return "not installed"
    state = (got.state if got is not None else None) or "unknown"
    return f"installed, not running ({state}); its log: {sd.log_hint(label)}"


def status(sd: SystemdUser) -> int:
    """services.status on systemd --user: one row per job from `systemctl --user show`, the
    macOS-only jobs said as skipped, then the rows that are no manager's (the fallback, the
    home, the logs)."""
    try:
        return _status(sd)
    except (Unreachable, Failed) as e:
        return _unreachable(e, host(sd))


def _status(sd) -> int:
    home = Path.home()
    for n in S.jobs(S.ALL):
        if n in MAC_ONLY:
            print(f"{n:6s} skipped on {host(sd).os}: {MAC_ONLY[n]}")
            continue
        label = S._label(n)
        path = sd.job_path(label, home)
        print(f"{n:6s} {_state(sd, label, path)}")
        if hand_unit(sd, n, home):
            print(f"{'':6s} {label}: a hand-made {host(sd).file}, not written by `ears services install` ({path})")
        if n == "keeper":
            line = S.keeper_mode_line()
            if line:
                print(line)
    line = S._fallback_status_row()
    if line:
        print(line)
    from .home import log_status_lines, status_lines
    for row in status_lines():
        print(row)
    for row in log_status_lines():
        print(row)
    return 0
