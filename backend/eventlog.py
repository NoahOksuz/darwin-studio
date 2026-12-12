"""Append-only event log: runs/<run_id>/events.jsonl (one Event JSON object per line).

    log = EventLog(run_id)                     # loads existing lines if the file exists
    ev = await log.append("ad_born", {"ad": ad.model_dump(mode="json")})
    async for ev in log.subscribe(from_seq=0): # past events, then live (asyncio.Queue fan-out)
        ...
    EventLog.load(run_id) -> list[Event] ; EventLog.list_runs() -> list[str]

Hooks:
  * `state_hooks`  — sync callables `fn(ev)` run for EVERY append (the state reducer lives here),
  * `hooks`        — sync or async callables run for live appends (gene bank record_event, pacing,
                     cost...). Copies made by fork use `external_hooks=False` so the gene bank does
                     not count copied history twice.
Hook exceptions are logged and swallowed — the log itself never fails because of a listener.
`await log` returns the log itself (so `await manager.eventlog(id)` and the plain call both work).
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Optional

from backend.config import get_settings
from backend.models import Event

log = logging.getLogger("darwin.eventlog")


def runs_dir() -> Path:
    return get_settings().runs_dir


class EventLog:
    def __init__(self, run_id: str, base_dir: Optional[Path] = None, load_existing: bool = True) -> None:
        self.run_id = run_id
        self.base_dir = Path(base_dir) if base_dir else runs_dir()
        self.dir = self.base_dir / run_id
        self.path = self.dir / "events.jsonl"
        self.events: list[Event] = []
        self.state_hooks: list[Callable[[Event], Any]] = []
        self.hooks: list[Callable[[Event], Any]] = []
        self._subscribers: list[asyncio.Queue] = []
        self._fh = None
        self.closed = False
        if load_existing and self.path.exists():
            self.events = self._read_file(self.path)

    def __await__(self):  # allow `await manager.eventlog(id)`
        async def _self():
            return self
        return _self().__await__()

    # ------------------------------------------------------------------ io
    @staticmethod
    def _read_file(path: Path) -> list[Event]:
        out: list[Event] = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(Event.model_validate_json(line))
                except Exception as e:  # tolerate a torn last line
                    log.warning("skipping bad event line in %s: %s", path, e)
        return out

    def _write(self, ev: Event) -> None:
        if self._fh is None:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "a", encoding="utf-8")
        self._fh.write(json.dumps(ev.model_dump(mode="json"), ensure_ascii=False) + "\n")
        self._fh.flush()

    @property
    def next_seq(self) -> int:
        return self.events[-1].seq + 1 if self.events else 0

    # ------------------------------------------------------------------ append
    def append_nowait(self, type: str, data: Optional[dict] = None, *, ts: Optional[float] = None) -> Event:
        """Write + state hooks + fan-out, without running async external hooks."""
        ev = Event(seq=self.next_seq, ts=ts if ts is not None else time.time(), run_id=self.run_id,
                   type=type, data=data or {})
        self._write(ev)
        self.events.append(ev)
        for fn in list(self.state_hooks):
            try:
                fn(ev)
            except Exception as e:
                log.exception("state hook failed on %s: %s", type, e)
        for q in list(self._subscribers):
            try:
                q.put_nowait(ev)
            except Exception:
                pass
        return ev

    async def append(self, type: str, data: Optional[dict] = None, *, external_hooks: bool = True,
                     ts: Optional[float] = None) -> Event:
        ev = self.append_nowait(type, data, ts=ts)
        if external_hooks:
            for fn in list(self.hooks):
                try:
                    r = fn(ev)
                    if inspect.isawaitable(r):
                        await r
                except Exception as e:
                    log.warning("event hook failed on %s: %s", type, e)
        return ev

    def read_all(self) -> list[Event]:
        return list(self.events)

    # ------------------------------------------------------------------ subscribe
    async def subscribe(self, from_seq: int = 0) -> AsyncIterator[Event]:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.append(q)
        try:
            snapshot = list(self.events)
            last = from_seq - 1
            for ev in snapshot:
                if ev.seq >= from_seq:
                    last = ev.seq
                    yield ev
            while True:
                ev = await q.get()
                if ev is None:
                    return
                if ev.seq > last:
                    last = ev.seq
                    yield ev
        finally:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def close(self) -> None:
        """End all subscriptions (not called automatically: live streams stay open)."""
        self.closed = True
        for q in list(self._subscribers):
            q.put_nowait(None)
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None

    # ------------------------------------------------------------------ static
    @staticmethod
    def load(run_id: str, base_dir: Optional[Path] = None) -> list[Event]:
        path = (Path(base_dir) if base_dir else runs_dir()) / run_id / "events.jsonl"
        if not path.exists():
            return []
        return EventLog._read_file(path)

    @staticmethod
    def list_runs(base_dir: Optional[Path] = None) -> list[str]:
        d = Path(base_dir) if base_dir else runs_dir()
        if not d.exists():
            return []
        runs = [p.name for p in d.iterdir() if p.is_dir() and (p / "events.jsonl").exists()]
        runs.sort(key=lambda r: (d / r / "events.jsonl").stat().st_mtime, reverse=True)
        return runs
