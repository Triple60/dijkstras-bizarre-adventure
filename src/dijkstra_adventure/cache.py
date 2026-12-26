"""A small on-disk cache, so repeating or adjusting a search reuses recent prices."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path

from .models import Fare, Flight, Segment

DEFAULT_MAX_AGE_HOURS = 6.0


def default_cache_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "dijkstras-bizarre-adventure" / "prices.sqlite3"


class Cache:
    def __init__(self, path: Path | str, max_age_hours: float = DEFAULT_MAX_AGE_HOURS):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._max_age = max_age_hours * 3600
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        with self._lock, self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS prices (key TEXT PRIMARY KEY, saved REAL, body TEXT)"
            )
            self._db.execute("DELETE FROM prices WHERE saved < ?", (time.time() - self._max_age,))

    def get(self, key: str, kind: str) -> list | None:
        with self._lock:
            row = self._db.execute(
                "SELECT body FROM prices WHERE key = ? AND saved >= ?",
                (key, time.time() - self._max_age),
            ).fetchone()
        if row is None:
            return None
        load = _load_fare if kind == "explore" else _load_flight
        return [load(item) for item in json.loads(row[0])]

    def put(self, key: str, kind: str, items: list) -> None:
        dump = _dump_fare if kind == "explore" else _dump_flight
        body = json.dumps([dump(item) for item in items])
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO prices VALUES (?, ?, ?)", (key, time.time(), body)
            )


def _dump_fare(fare: Fare) -> list:
    return [fare.destination, fare.price, fare.arrives.isoformat()]


def _load_fare(raw: list) -> Fare:
    return Fare(raw[0], raw[1], date.fromisoformat(raw[2]))


def _dump_flight(flight: Flight) -> list:
    return [
        flight.price,
        [
            [
                s.airline,
                s.number,
                s.origin,
                s.destination,
                s.departs.isoformat(),
                s.arrives.isoformat(),
            ]
            for s in flight.segments
        ],
    ]


def _load_flight(raw: list) -> Flight:
    return Flight(
        raw[0],
        tuple(
            Segment(*s[:4], datetime.fromisoformat(s[4]), datetime.fromisoformat(s[5]))
            for s in raw[1]
        ),
    )
