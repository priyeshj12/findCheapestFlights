"""Prices, itineraries and sent alerts in SQLite, so a restart does not repeat itself."""

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import mean, median

from .evaluate import Deal
from .models import PriceRange, Trip

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (      -- every change in the lowest price of a trip
    id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL, route TEXT NOT NULL, cabin TEXT NOT NULL,
    depart TEXT NOT NULL, back TEXT NOT NULL,
    price INTEGER NOT NULL, seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scans (       -- the cheapest trip per route and class, every scan
    scope TEXT NOT NULL, route TEXT NOT NULL, cabin TEXT NOT NULL,
    price INTEGER NOT NULL, seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS offers (      -- concrete flights that were looked at in detail
    scope TEXT NOT NULL, route TEXT NOT NULL, cabin TEXT NOT NULL,
    depart TEXT NOT NULL, back TEXT NOT NULL,
    flights TEXT NOT NULL, airlines TEXT NOT NULL, stops INTEGER NOT NULL,
    carry_on INTEGER, checked INTEGER,
    price INTEGER NOT NULL, seller TEXT, score INTEGER NOT NULL, seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handled (     -- the price at which a trip was last looked at
    scope TEXT NOT NULL, route TEXT NOT NULL, cabin TEXT NOT NULL,
    depart TEXT NOT NULL, back TEXT NOT NULL,
    price INTEGER NOT NULL,
    PRIMARY KEY (scope, route, cabin, depart, back)
);
"""
MIN_OWN_SCANS = 20

Key = tuple[str, str, date, date]


def old_route(route: str) -> str:
    """How rows from version 2.2.0 and before name it: without days, or the city before a gap."""
    return re.sub(r" .*|\w+/", "", route)


@dataclass(frozen=True, slots=True)
class Stats:
    lowest: int
    highest: int
    average: int
    median: int
    checks: int
    since: date


class Store:
    """`scope` keeps prices apart that cannot be compared, such as two currencies."""

    def __init__(self, path: Path | None, scope: str) -> None:
        """Without a path everything stays in memory and is gone afterwards."""
        self.scope = scope
        self.db = sqlite3.connect(path or ":memory:")
        self.db.executescript(SCHEMA)

    def last_seen(self) -> dict[Key, int]:
        # SQLite takes the bare `price` column from the row that holds max(id).
        return self._prices(
            "SELECT route, cabin, depart, back, price, max(id) FROM prices "
            "WHERE scope = ? GROUP BY route, cabin, depart, back"
        )

    def handled(self) -> dict[Key, int]:
        return self._prices("SELECT route, cabin, depart, back, price FROM handled WHERE scope = ?")

    def daily(self, route: str, cabin: str) -> list[tuple[date, int]]:
        """The lowest price of each day on which this route was scanned."""
        rows = self.db.execute(
            "SELECT date(seen_at), min(price) FROM scans "
            "WHERE scope = ? AND route IN (?, ?) AND cabin = ? GROUP BY 1 ORDER BY 1",
            (self.scope, route, old_route(route), cabin),
        )
        return [(date.fromisoformat(day), price) for day, price in rows]

    def stats(self, route: str, cabin: str) -> Stats | None:
        rows = self.db.execute(
            "SELECT price, seen_at FROM scans "
            "WHERE scope = ? AND route IN (?, ?) AND cabin = ? ORDER BY seen_at",
            (self.scope, route, old_route(route), cabin),
        ).fetchall()
        if not rows:
            return None
        prices = [price for price, _ in rows]
        return Stats(
            min(prices),
            max(prices),
            round(mean(prices)),
            round(median(prices)),
            len(prices),
            datetime.fromisoformat(rows[0][1]).date(),
        )

    def usual(self, route: str, cabin: str) -> PriceRange | None:
        """A price range from our own scans, for when Google does not give one."""
        stats = self.stats(route, cabin)
        if stats is None or stats.checks < MIN_OWN_SCANS or stats.lowest == stats.highest:
            return None
        return PriceRange(stats.lowest, stats.median, stats.highest, f"{stats.checks} own checks")

    def save_prices(self, trips: Iterable[Trip], last_seen: Mapping[Key, int]) -> None:
        """Add changed prices, plus one line per route and class for the statistics."""
        now = _now()
        cheapest: dict[tuple[str, str], int] = {}
        changed = []
        for trip in trips:
            group = trip.route, trip.cabin
            cheapest[group] = min(trip.price, cheapest.get(group, trip.price))
            if last_seen.get(trip.key) != trip.price:
                changed.append((*self._row(trip.key), trip.price, now))
        with self.db:
            self.db.executemany(
                "INSERT INTO prices (scope, route, cabin, depart, back, price, seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                changed,
            )
            self.db.executemany(
                "INSERT INTO scans VALUES (?, ?, ?, ?, ?)",
                [(self.scope, *group, price, now) for group, price in cheapest.items()],
            )

    def save_handled(self, trip: Trip, deal: Deal | None) -> None:
        """Remember that this trip was dealt with at this price, and what was found."""
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO handled VALUES (?, ?, ?, ?, ?, ?)",
                (*self._row(trip.key), trip.price),
            )
            if deal is None:
                return
            offer = deal.offer
            self.db.execute(
                "INSERT INTO offers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    *self._row(trip.key),
                    json.dumps([f"{flight.code}{flight.number}" for flight in offer.flights]),
                    json.dumps(sorted({flight.airline for flight in offer.flights})),
                    offer.stops,
                    offer.bags.carry_on,
                    offer.bags.checked,
                    offer.price,
                    offer.seller,
                    deal.score.total,
                    _now(),
                ),
            )

    def forget(self, keys: Iterable[Key]) -> None:
        """Trips that became too expensive count as news again if they ever come back down."""
        with self.db:
            self.db.executemany(
                "DELETE FROM handled WHERE scope = ? AND route = ? AND cabin = ? "
                "AND depart = ? AND back = ?",
                map(self._row, keys),
            )

    def _row(self, key: Key) -> tuple[str, str, str, str, str]:
        route, cabin, depart, back = key
        return self.scope, route, cabin, depart.isoformat(), back.isoformat()

    def _prices(self, query: str) -> dict[Key, int]:
        return {
            (route, cabin, date.fromisoformat(depart), date.fromisoformat(back)): price
            for route, cabin, depart, back, price, *_ in self.db.execute(query, (self.scope,))
        }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
