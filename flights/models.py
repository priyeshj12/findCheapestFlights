"""The vocabulary the rest of the code shares. `None` always means "Google did not say"."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

CABINS = ("economy", "premium", "business", "first")  # In Google's order, numbered from 1.
OVERNIGHT_MINUTES = 6 * 60


@dataclass(frozen=True, slots=True)
class Stretch:
    """One dated hop of a trip as searched, before any flight is chosen."""

    origin: str
    destination: str
    day: date


@dataclass(frozen=True, slots=True)
class Trip:
    """Where and when, with the lowest price Google quotes for all travellers together."""

    route: str
    cabin: str
    stretches: tuple[Stretch, ...]
    price: int
    ground_cost: int = 0  # Getting to and from the airports, for all travellers.
    ground_minutes: int = 0

    @property
    def cost(self) -> int:
        return self.price + self.ground_cost

    @property
    def depart(self) -> date:
        return self.stretches[0].day

    @property
    def back(self) -> date:
        return self.stretches[-1].day

    @property
    def key(self) -> tuple[str, str, date, date]:
        """What prices.db knows the trip by. Any days in between are written after the route."""
        between = "".join(f" {stretch.day}" for stretch in self.stretches[1:-1])
        return self.route + between, self.cabin, self.depart, self.back


@dataclass(frozen=True, slots=True)
class Flight:
    code: str
    number: str
    airline: str
    operated_by: str | None
    origin: str
    destination: str
    departs: datetime  # Local time at the airport, with its UTC offset.
    arrives: datetime
    aircraft: str | None
    legroom: str | None
    cabin: str

    @property
    def minutes(self) -> int:
        return _minutes(self.departs, self.arrives)


@dataclass(frozen=True, slots=True)
class Connection:
    arrive_at: str
    leave_from: str
    minutes: int
    overnight: bool

    @property
    def changes_airport(self) -> bool:
        return self.arrive_at != self.leave_from


@dataclass(frozen=True, slots=True)
class Leg:
    """Everything between leaving one city and arriving in the next."""

    flights: tuple[Flight, ...]

    @property
    def departs(self) -> datetime:
        return self.flights[0].departs

    @property
    def arrives(self) -> datetime:
        return self.flights[-1].arrives

    @property
    def minutes(self) -> int:
        return _minutes(self.departs, self.arrives)

    @property
    def stops(self) -> int:
        return len(self.flights) - 1

    @property
    def connections(self) -> list[Connection]:
        found = []
        for before, after in zip(self.flights, self.flights[1:], strict=False):
            wait = _minutes(before.arrives, after.departs)
            overnight = before.arrives.date() < after.departs.date() and wait >= OVERNIGHT_MINUTES
            found.append(Connection(before.destination, after.origin, wait, overnight))
        return found


@dataclass(frozen=True, slots=True)
class Bags:
    """Pieces included in this exact fare, for all travellers together."""

    carry_on: int | None
    checked: int | None


@dataclass(frozen=True, slots=True)
class PriceRange:
    low: int
    usual: int
    high: int
    source: str


@dataclass(frozen=True, slots=True)
class Offer:
    """Concrete flights at a concrete price."""

    legs: tuple[Leg, ...]
    price: int
    bags: Bags
    fastest: tuple[int, ...]  # Shortest journey on sale for each leg, in minutes.
    usual: PriceRange | None = None
    history: tuple[tuple[date, int], ...] = ()  # Lowest price for this trip, day by day.
    lowest: int | None = None  # Lowest price for this trip right now, on any flights.
    seller: str | None = None
    airline_direct: bool | None = None  # Sold by the airline, so all flights are on one ticket.
    airline_price: int | None = None

    @property
    def flights(self) -> tuple[Flight, ...]:
        return tuple(flight for leg in self.legs for flight in leg.flights)

    @property
    def minutes(self) -> int:
        return sum(leg.minutes for leg in self.legs)

    @property
    def stops(self) -> int:
        return sum(leg.stops for leg in self.legs)


class Provider(Protocol):
    """What a source of flights has to offer. Google Flights is the only one so far."""

    def calendar(self, today: date) -> list[Trip]:
        """The lowest price for every trip in the configured travel window."""

    def lowest(self, trip: Trip) -> int | None:
        """The lowest price for one trip, or None if there are no flights."""

    def offer(self, trip: Trip, choose: Callable[[list[Offer]], Offer | None]) -> Offer | None:
        """Pick flights leg by leg with `choose` and confirm the price with a seller."""

    def link(self, trip: Trip) -> str:
        """Where to look the trip up and book it."""


def _minutes(start: datetime, end: datetime) -> int:
    return round((end - start).total_seconds() / 60)
