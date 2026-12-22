"""Price history and sent alerts in SQLite, so a restart does not repeat itself."""

import sqlite3
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

from .deals import Alert, Dates, Trip

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    id INTEGER PRIMARY KEY,
    route TEXT NOT NULL,
    depart TEXT NOT NULL,
    back TEXT NOT NULL,
    price INTEGER NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    route TEXT NOT NULL,
    depart TEXT NOT NULL,
    back TEXT NOT NULL,
    price INTEGER NOT NULL,
    PRIMARY KEY (route, depart, back)
);
"""


class Store:
    def __init__(self, path: Path, route: str) -> None:
        self.route = route
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def last_seen(self) -> dict[Dates, int]:
        # SQLite takes the bare `price` column from the row that holds max(id).
        return self._prices(
            "SELECT depart, back, price, max(id) FROM prices WHERE route = ? GROUP BY depart, back"
        )

    def alerted(self) -> dict[Dates, int]:
        return self._prices("SELECT depart, back, price FROM alerts WHERE route = ?")

    def save(
        self,
        trips: Iterable[Trip],
        last_seen: dict[Dates, int],
        alerts: Iterable[Alert],
        forget_from: int,
    ) -> None:
        """Record one finished scan in a single transaction.

        Only changed prices are added. Alerts are forgotten once a trip costs `forget_from` or
        more, so that it counts as news again if it ever comes back down.
        """
        now = datetime.now(UTC).isoformat(timespec="seconds")
        trips = list(trips)
        with self.db:
            self.db.executemany(
                "INSERT INTO prices (route, depart, back, price, seen_at) VALUES (?, ?, ?, ?, ?)",
                [
                    (*self._key(trip), trip.price, now)
                    for trip in trips
                    if last_seen.get(trip.dates) != trip.price
                ],
            )
            self.db.executemany(
                "DELETE FROM alerts WHERE route = ? AND depart = ? AND back = ?",
                [self._key(trip) for trip in trips if trip.price >= forget_from],
            )
            self.db.executemany(
                "INSERT OR REPLACE INTO alerts (route, depart, back, price) VALUES (?, ?, ?, ?)",
                [(*self._key(alert.trip), alert.trip.price) for alert in alerts],
            )

    def _key(self, trip: Trip) -> tuple[str, str, str]:
        return self.route, trip.depart.isoformat(), trip.back.isoformat()

    def _prices(self, query: str) -> dict[Dates, int]:
        return {
            (date.fromisoformat(depart), date.fromisoformat(back)): price
            for depart, back, price, *_ in self.db.execute(query, (self.route,))
        }
