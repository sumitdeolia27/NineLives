"""What happened, in SQLite: which servers ran, what they cost, and which were taken away."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ninelives.clouds import Notice, Pool, Server

STATES = ("starting", "ready", "leaving")

SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    pool TEXT NOT NULL,
    price_per_hour INTEGER NOT NULL,  -- Millionths of a dollar, like all money here.
    on_demand_price INTEGER NOT NULL,
    created REAL NOT NULL,
    ready REAL,
    gone REAL
);
CREATE TABLE IF NOT EXISTS interruptions (
    id INTEGER PRIMARY KEY,
    server TEXT NOT NULL UNIQUE,
    notice_time REAL,  -- Empty if the server vanished without a notice.
    deadline REAL,
    empty_time REAL,
    replacement TEXT,
    forced_pods INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(frozen=True)
class Cost:
    """Millionths of a dollar."""

    actual: int
    all_on_demand: int

    @property
    def saved(self) -> float:
        """The share saved, from 0 to 1."""
        return 1 - self.actual / self.all_on_demand if self.all_on_demand else 0.0


class Records:
    def __init__(self, path: Path | str) -> None:
        # The metrics page reads from its own thread. Python's sqlite3 locks each call itself.
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._watching = False

    def saw(
        self,
        now: float,
        servers: list[Server],
        ready: set[str],
        notices: list[Notice],
        busy: set[str],
        prices: dict[Pool, int],
    ) -> None:
        """Write down one look at the world. `busy` are the servers that still have pods."""
        for server in servers:
            self._db.execute(
                "INSERT INTO servers VALUES (?, ?, ?, ?, ?, NULL, NULL)"
                " ON CONFLICT (id) DO UPDATE SET gone = NULL",
                (server.id, server.pool, prices[server.pool], prices[Pool.ON_DEMAND], now),
            )
            if server.id in ready:
                self._db.execute(
                    "UPDATE servers SET ready = ? WHERE id = ? AND ready IS NULL", (now, server.id)
                )
        for notice in notices:
            self._db.execute(
                "INSERT OR IGNORE INTO interruptions (server, notice_time, deadline)"
                " VALUES (?, ?, ?)",
                (notice.server_id, notice.sent_at, notice.deadline),
            )
            if notice.server_id not in busy:
                self._db.execute(
                    "UPDATE interruptions SET empty_time = ?"
                    " WHERE server = ? AND empty_time IS NULL",
                    (now, notice.server_id),
                )
        here = {server.id for server in servers}
        for (name,) in self._db.execute("SELECT id FROM servers WHERE gone IS NULL").fetchall():
            if name not in here:
                self.gone(name, now)
                if self._watching:  # Else it went while the autopilot was off. Nobody saw how.
                    # Ignored if there was a notice. Otherwise this is a sudden loss.
                    self._db.execute(
                        "INSERT OR IGNORE INTO interruptions (server) VALUES (?)", (name,)
                    )
        self._watching = True

    def gone(self, server: str, now: float) -> None:
        self._db.execute("UPDATE servers SET gone = ? WHERE id = ?", (now, server))

    def ordered(self, server: str) -> None:
        """A new server replaces the first lost one that has no replacement yet."""
        self._db.execute(
            "UPDATE interruptions SET replacement = ? WHERE id ="
            " (SELECT min(id) FROM interruptions WHERE replacement IS NULL)",
            (server,),
        )

    def forced(self, server: str) -> None:
        self._db.execute(
            "UPDATE interruptions SET forced_pods = forced_pods + 1 WHERE server = ?", (server,)
        )

    def server_counts(self) -> dict[tuple[str, str], int]:
        """How many servers there are now, by pool and state."""
        rows = self._db.execute(
            "SELECT pool, CASE WHEN i.server IS NOT NULL THEN 'leaving'"
            " WHEN ready IS NULL THEN 'starting' ELSE 'ready' END AS state, count(*)"
            " FROM servers s LEFT JOIN interruptions i ON i.server = s.id"
            " WHERE gone IS NULL GROUP BY pool, state"
        ).fetchall()
        return {(pool, state): count for pool, state, count in rows}

    def interruptions(self) -> tuple[int, int]:
        """With a notice, and without one."""
        known, every = self._db.execute(
            "SELECT count(notice_time), count(*) FROM interruptions"
        ).fetchone()
        return known, every - known

    def drain_seconds(self) -> list[float]:
        rows = self._db.execute(
            "SELECT empty_time - notice_time FROM interruptions WHERE empty_time IS NOT NULL"
        ).fetchall()
        return [seconds for (seconds,) in rows]

    def replacement_seconds(self) -> list[float]:
        rows = self._db.execute(
            "SELECT new.ready - coalesce(i.notice_time, old.gone) FROM interruptions i"
            " JOIN servers old ON old.id = i.server JOIN servers new ON new.id = i.replacement"
            " WHERE new.ready IS NOT NULL"
        ).fetchall()
        return [seconds for (seconds,) in rows]

    def forced_pods(self) -> int:
        return int(self._db.execute("SELECT total(forced_pods) FROM interruptions").fetchone()[0])

    def cost(self, now: float) -> Cost:
        """What the servers cost, and what the same servers cost at the On-Demand price."""
        rows = self._db.execute(
            "SELECT price_per_hour, on_demand_price, coalesce(gone, ?) - created FROM servers",
            (now,),
        ).fetchall()
        return Cost(
            actual=round(sum(price * seconds for price, _, seconds in rows) / 3600),
            all_on_demand=round(sum(price * seconds for _, price, seconds in rows) / 3600),
        )
