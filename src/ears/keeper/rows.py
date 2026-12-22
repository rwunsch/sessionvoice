"""What the keeper reads in the heard log and in the speakers side-car's log.

:class:`Tail` gives the rows written since the last look, whole lines only: a line still being
written waits for its newline, a new day's file is read from its top, a file cut short is read
again. The functions below say what a row means to the keeper.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

DEVICE_MAX, CODE_MAX = 20, 40
BEAT_TAIL = 262144        # bytes read back for a capture's last beat: 15 s beats, ~0.5 KB a line


def _rows(data: bytes) -> Iterator[dict]:
    for raw in data.splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


class Tail:
    def __init__(self, folder: Path, prefix: str, today=date.today):
        self.folder, self.prefix, self._today = Path(folder), prefix, today
        self.path = self._path()
        self.offset = self._size()        # rows from before the keeper started are not news

    def _path(self) -> Path:
        return self.folder / f"{self.prefix}_{self._today().isoformat()}.jsonl"

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def new(self) -> list[dict]:
        path = self._path()
        if path != self.path:
            self.path, self.offset = path, 0
        size = self._size()
        if size < self.offset:
            self.offset = 0
        if size == self.offset:
            return []
        try:
            with open(path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n") + 1
        self.offset += end
        return list(_rows(data[:end]))


def number(row: dict, key: str) -> Optional[float]:
    v = row.get(key)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def device(row: dict) -> str:
    return str(row.get("device") or row.get("source") or "?")[:DEVICE_MAX]


def pid(row: dict) -> Optional[int]:
    """The capture's pid; None in a row from a capture that did not write one."""
    v = row.get("pid")
    return v if type(v) is int and v > 0 else None


def code(row: dict) -> str:
    return str(row.get("code") or "")[:CODE_MAX]


def stt_failed(row: dict) -> Optional[str]:
    """For a listen-stopped row: the HTTP status its failed speech to text got ("?" when it
    names none), or None when speech to text is not why it stopped."""
    error = str(row.get("error") or "")
    if row.get("reason") != "error" or "STT failed" not in error:
        return None
    m = re.search(r"\b[45]\d\d\b", re.sub(r"\w+://\S+", "", error))   # a URL's port is no status
    return m.group(0) if m else "?"


NONE, HEARD, SILENT, UNCLEAR = range(4)


def coverage(row: dict) -> Optional[int]:
    """What a speakers row says about the side-car's own mic. NONE: 0% of the line covered.
    HEARD: a speaker was named. SILENT: covered, with no speech in it, while the capture heard
    a turn of two words or more. UNCLEAR: covered, no evidence either way. None: not the room's
    row, or it does not say."""
    if row.get("leg"):
        return None
    cover, why = number(row, "cover"), row.get("why")
    if cover is not None:
        covered = cover > 0
    elif why is None:
        covered = True
    elif not isinstance(why, str):
        return None
    else:
        m = re.search(r"\((\d+)% of the line covered\)$", why)
        if not m:
            return None
        covered = int(m.group(1)) > 0
    if not covered:
        return NONE
    if not isinstance(why, str) and row.get("speaker") not in ("silent", "unheard"):
        return HEARD
    words = re.findall(r"[^\W_]+", str(row.get("text") or ""))
    silent = (isinstance(why, str) and why.startswith("words in the line, no speech found")
              and row.get("kind") == "turn" and len(words) >= 2 and not row.get("mouth_utt"))
    return SILENT if silent else UNCLEAR


class Beat(NamedTuple):
    at: float
    device: str
    code: str


def last_beat(folder: Path, capture: int, session: Optional[str], today=date.today,
              tail: int = BEAT_TAIL) -> Optional[Beat]:
    """The newest heartbeat of the capture with pid CAPTURE in the end of today's heard log,
    else yesterday's. A beat with no pid counts when it is the mic's, in SESSION."""
    for day in (today(), today() - timedelta(days=1)):
        try:
            with open(Path(folder) / f"heard_{day.isoformat()}.jsonl", "rb") as f:
                f.seek(max(0, f.seek(0, 2) - tail))
                data = f.read()
        except OSError:
            continue
        for row in reversed(list(_rows(data))):
            if row.get("event") != "heartbeat":
                continue
            theirs = pid(row)
            if theirs != capture and (theirs is not None or not session
                                      or row.get("source") != "mic" or row.get("session") != session):
                continue
            try:
                return Beat(datetime.fromisoformat(str(row.get("ts"))).timestamp(), device(row), code(row))
            except ValueError:
                continue
    return None
