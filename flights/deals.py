"""Decide which trips are worth a notification. Pure functions, no I/O."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from heapq import nsmallest

MAX_ALERTS = 10  # Also the number of embeds Discord accepts in one message.

Dates = tuple[date, date]


@dataclass(frozen=True, slots=True)
class Trip:
    depart: date
    back: date
    price: int

    @property
    def dates(self) -> Dates:
        return self.depart, self.back

    @property
    def nights(self) -> int:
        return (self.back - self.depart).days


@dataclass(frozen=True, slots=True)
class Alert:
    trip: Trip
    previous: int | None  # What this trip cost before, if that is known and different.


def pick_alerts(
    trips: Iterable[Trip],
    last_seen: Mapping[Dates, int],
    alerted: Mapping[Dates, int],
    alert_below: int,
    min_drop: int,
) -> list[Alert]:
    """Alert on the cheapest trips that are new, or `min_drop` cheaper than last announced.

    The shortlist is taken before filtering out known trips. The other way around, every scan
    would announce the next ten trips down the list until all of them had been sent.
    """
    affordable = (trip for trip in trips if trip.price < alert_below)
    alerts = []
    for trip in nsmallest(MAX_ALERTS, affordable, key=lambda t: (t.price, t.depart, t.back)):
        announced = alerted.get(trip.dates)
        if announced is None:
            previous = last_seen.get(trip.dates)
            alerts.append(Alert(trip, previous if previous != trip.price else None))
        elif announced - trip.price >= min_drop:
            alerts.append(Alert(trip, announced))
    return alerts
