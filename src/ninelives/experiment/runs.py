"""Which kills to do in which order, and what came of each."""

import random
import sqlite3
from dataclasses import astuple, dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class Slot:
    """One kill that the experiment needs."""

    number: int
    autopilot: bool
    notice: bool
    victim: int  # Which of the Spot servers, by name: 0, 1 or 2.


def schedule(runs: int, sudden: int, seed: int, spot_servers: int = 3) -> list[Slot]:
    """The same seed always gives the same list. The kills without a notice come last."""
    dice = random.Random(seed)
    groups = [True, False] * runs
    dice.shuffle(groups)
    kinds = [(autopilot, True) for autopilot in groups] + [(True, False)] * sudden
    return [
        Slot(number, autopilot, notice, dice.randrange(spot_servers))
        for number, (autopilot, notice) in enumerate(kinds, start=1)
    ]


@dataclass(frozen=True)
class Run:
    slot: int
    autopilot: bool
    notice: bool
    seed: int
    started: float  # Seconds since 1970.
    server: str = ""
    requests: int = 0
    failures: int = 0
    drain_seconds: float | None = None
    recovery_seconds: float | None = None  # Empty if it did not recover while we watched.
    problem: str = ""  # Why the run does not count. Empty if it does.

    @property
    def valid(self) -> bool:
        return not self.problem


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    slot INTEGER NOT NULL,
    autopilot INTEGER NOT NULL,
    notice INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    started REAL NOT NULL,
    server TEXT NOT NULL,
    requests INTEGER NOT NULL,
    failures INTEGER NOT NULL,
    drain_seconds REAL,
    recovery_seconds REAL,
    problem TEXT NOT NULL,
    id INTEGER PRIMARY KEY
);
"""


class RunStore:
    def __init__(self, path: Path | str) -> None:
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.executescript(SCHEMA)

    def add(self, run: Run) -> None:
        marks = ", ".join("?" * len(fields(Run)))
        self._db.execute(f"INSERT INTO runs VALUES ({marks}, NULL)", astuple(run))

    def all(self) -> list[Run]:
        names = ", ".join(field.name for field in fields(Run))
        rows = self._db.execute(f"SELECT {names} FROM runs ORDER BY id").fetchall()
        return [Run(row[0], bool(row[1]), bool(row[2]), *row[3:]) for row in rows]
