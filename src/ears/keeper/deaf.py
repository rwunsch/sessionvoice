"""One report per deafness, whatever its cause: the keeper's DEAF and recovery notices.

A capture can look alive and hear nothing. Each cause (no speech model, a stopped heartbeat,
failing speech to text, a mic that gives only zeros, a speakers side-car that hears nothing)
reports through :meth:`Deaf.set` and :meth:`Deaf.clear`, and nothing else in the keeper mails
about deafness. Per channel (``room``, ``speakers``) an episode opens at its first cause and
closes when its last one clears: ONE mail and one ``ears-deaf`` event when it opens, ONE mail
and one ``ears-hearing`` event when it closes. A new cause during an episode is a log line and
an event, never a second mail. The wording is ears-keeper.sh's.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

ROOM, SPEAKERS = "room", "speakers"
#: The cause that names an episode when several hold; one not listed ranks after them all.
ORDER = ("model", "lid", "stt", "beat", "zeros")
SUBJECT_MAX = 64


def hhmm(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def duration(seconds: float) -> str:
    """``45s``, ``12m``, ``4h40m``."""
    s = max(0, int(seconds))
    if s < 90:
        return f"{s}s"
    return f"{s // 60}m" if s < 3600 else f"{s // 3600}h{s % 3600 // 60}m"


def naming(causes) -> str:
    """The one of CAUSES that names the episode, "" for none."""
    return min(causes, key=lambda c: ORDER.index(c) if c in ORDER else len(ORDER), default="")


def subject(channel: str, cause: str, detail: str, device: str, now: float) -> str:
    """The DEAF mail's subject: at most 64 characters, ending in EOM."""
    room = channel == ROOM
    who = "ears:" if room else f"ears: {channel[:10]}"
    on = f" on {device[:20]}" if device else ""
    at = f" at {hhmm(now)} EOM"
    if cause == "model":
        return f"{who} DEAF, no Silero model: run ears install EOM"
    if room and cause == "stt":
        return f"{who} DEAF, STT failing ({detail[:5]}){at}"
    if room and cause == "zeros":
        return f"{who} DEAF, mic gives only zeros{on[:19]}{at}"
    if channel == SPEAKERS and cause == "cover":
        return f"{who} DEAF, 0% of {detail[:3]} lines{on} EOM"
    if channel == SPEAKERS and cause == "speech":
        return f"{who} DEAF, no speech in {detail[:2]} turns{on[:18]} EOM"
    head, tail, body = f"{who} DEAF, ", on + at, f"{cause}: {detail}" if detail else cause
    if room and cause == "beat":
        head, tail, body = head + "no heartbeat ", f"{on} EOM", detail or "since ?"
    body = body[:max(1, SUBJECT_MAX - len(head) - len(tail))]
    return head + body.rstrip().removesuffix(":") + tail


def recovered_subject(channel: str, device: str, now: float) -> str:
    if channel == ROOM:
        return f"ears: hearing again{f' on {device[:20]}' if device else ''} at {hhmm(now)} EOM"
    return f"ears: {channel[:10]} hearing again at {hhmm(now)} EOM"


@dataclass
class _Episode:
    since: float
    name: str                       # its most specific cause, kept after that one clears
    device: str = ""
    causes: list = field(default_factory=list)


class Deaf:
    def __init__(self, *, note: Callable[[str], None], mail: Callable[[str], None],
                 event: Callable[[str, str, str], None], clock: Callable[[], float] = time.time):
        self._note, self._mail, self._event, self._clock = note, mail, event, clock
        self._open: dict[str, _Episode] = {}

    def on(self, channel: str = ROOM) -> bool:
        return channel in self._open

    def cause(self, channel: str = ROOM) -> str:
        e = self._open.get(channel)
        return naming(e.causes) if e else ""

    def set(self, channel: str, cause: str, detail: str = "", device: str = "") -> None:
        e, told = self._open.get(channel), f"{cause}: {detail}" if detail else cause
        if e is None:
            now = self._clock()
            self._open[channel] = _Episode(now, cause, device, [cause])
            self._note(f"DEAF ({channel}): {told}")
            self._event("ears-deaf", device, f"{channel}: {told}")
            self._mail(subject(channel, cause, detail, device, now))
            return
        if cause in e.causes:
            return
        was = naming(e.causes)
        e.causes.append(cause)
        e.name, e.device = naming([e.name, cause]), device or e.device
        self._note(f"DEAF ({channel}): also {told}; named {naming(e.causes)} (was {was}); "
                   "not mailed, one was sent")
        self._event("ears-deaf", e.device, f"{channel}: {told}")

    def clear(self, channel: str, cause: str, device: str = "") -> None:
        e = self._open.get(channel)
        if e is None or cause not in e.causes:
            return
        e.causes.remove(cause)
        if e.causes:
            self._note(f"({channel}) {cause} cleared; still DEAF: {naming(e.causes)}")
            return
        del self._open[channel]
        now, device = self._clock(), device or e.device
        told = f"was {e.name} for {duration(now - e.since)}"
        self._note(f"hearing again ({channel}){f' on {device}' if device else ''}: {told}")
        self._event("ears-hearing", device, f"{channel}: hearing again, {told}")
        self._mail(recovered_subject(channel, device, now))
