"""Is this flight any good? Pure functions, no I/O.

Whatever is unknown is left out of the sum and named, instead of being guessed.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields
from datetime import date, timedelta
from itertools import combinations
from statistics import median

from .config import Config, Travellers, Weights
from .models import CABINS, Connection, Offer, PriceRange, Trip

LABELS = ((90, "Exceptional"), (80, "Excellent"), (70, "Good"), (50, "Average"), (0, "Poor"))
TIGHT_MINUTES = 90
LONG_MINUTES = 8 * 60
WAKING_HOURS = range(7, 23)
TREND_DAYS = 30
MIN_TREND_POINTS = 14
STEADY_PERCENT = 3.0
NEARBY_DAYS = 3

Points = Sequence[tuple[date, int]]


@dataclass(frozen=True, slots=True)
class Part:
    name: str
    points: float
    out_of: int


@dataclass(frozen=True, slots=True)
class Score:
    parts: tuple[Part, ...]
    unknown: tuple[str, ...]

    @property
    def total(self) -> int:
        out_of = sum(part.out_of for part in self.parts)
        return round(100 * sum(part.points for part in self.parts) / out_of) if out_of else 0

    @property
    def comfort(self) -> int:
        """The same score without the price."""
        return Score(tuple(part for part in self.parts if part.name != "price"), ()).total

    @property
    def label(self) -> str:
        return next(label for floor, label in LABELS if self.total >= floor)


@dataclass(frozen=True, slots=True)
class Cost:
    """The realistic price of the trip. Only `ticket` comes from a seller."""

    ticket: int
    ground: int  # Your own figure from the config.
    missing_bags: int | None  # Bags you want that the fare lacks. None: Google did not say.
    bag_fees: int | None  # An estimate based on your config. None: unknown.

    @property
    def total(self) -> int:
        return self.ticket + self.ground + (self.bag_fees or 0)

    @property
    def complete(self) -> bool:
        return self.bag_fees is not None


@dataclass(frozen=True, slots=True)
class Trend:
    direction: str
    percent: float  # Change over the last TREND_DAYS days.
    cheaper_than: int  # Percentage of days on which the price was higher than now.
    days: int
    advice: str


@dataclass(frozen=True, slots=True)
class Upgrade:
    cabin: str
    price: int
    percent: int


@dataclass(frozen=True, slots=True)
class Deal:
    trip: Trip
    offer: Offer
    score: Score
    cost: Cost
    trend: Trend | None = None
    previous: int | None = None  # What this trip cost before, if that is known and different.
    others: tuple[Upgrade, ...] = ()  # Same dates in the other classes.
    nearby: Trip | None = None  # A cheaper trip a few days earlier or later.
    link: str = ""

    @property
    def discount(self) -> int:
        """Euros below what the trip usually costs."""
        return self.offer.usual.usual - self.offer.price if self.offer.usual else 0


def evaluate(trip: Trip, offer: Offer, config: Config) -> Deal:
    return Deal(
        trip,
        offer,
        score(offer, config.weights, config.travellers),
        cost(trip, offer, config.travellers),
    )


def score(offer: Offer, weights: Weights, travellers: Travellers) -> Score:
    connections = [connection for leg in offer.legs for connection in leg.connections]
    fastest = sum(offer.fastest)
    ratings: dict[str, float | None] = {
        "price": _price(offer.price, offer.usual),
        # Twice as long as the fastest option scores nothing.
        "duration": _clamp(2 - offer.minutes / fastest) if fastest else None,
        "stops": sum(max(0.0, 1 - 0.4 * leg.stops) for leg in offer.legs) / len(offer.legs),
        # A trip is as good as its worst connection.
        "layovers": min(map(_layover, connections), default=1.0),
        "times": _times(offer),
        "baggage": _baggage(offer, travellers),
    }
    parts = []
    unknown = []
    for name in (entry.name for entry in fields(Weights)):
        weight = getattr(weights, name)
        rating = ratings[name]
        if rating is None:
            unknown.append(name)
        elif weight:
            parts.append(Part(name, rating * weight, weight))
    return Score(tuple(parts), tuple(unknown))


def cost(trip: Trip, offer: Offer, travellers: Travellers) -> Cost:
    wanted = travellers.checked_bags * travellers.count
    included = offer.bags.checked
    if wanted == 0:
        missing: int | None = 0
    else:
        missing = max(0, wanted - included) if included is not None else None
    fees: int | None = None
    if missing == 0:
        fees = 0
    elif missing and travellers.checked_bag_fee:
        fees = missing * travellers.checked_bag_fee
    return Cost(offer.price, trip.ground_cost, missing, fees)


def warnings(trip: Trip, offer: Offer) -> list[str]:
    """What to look at twice before booking."""
    found = []
    for connection in (connection for leg in offer.legs for connection in leg.connections):
        wait = f"{connection.minutes // 60}h {connection.minutes % 60:02d}m"
        if connection.changes_airport:
            found.append(
                f"Change of airport: land at {connection.arrive_at}, leave from "
                f"{connection.leave_from} {wait} later"
            )
        elif connection.minutes < TIGHT_MINUTES:
            found.append(f"Tight connection in {connection.arrive_at}: {wait}")
        if connection.overnight:
            found.append(f"Overnight wait in {connection.arrive_at}: {wait}")
        elif connection.minutes >= LONG_MINUTES:
            found.append(f"Long wait in {connection.arrive_at}: {wait}")
    if offer.stops and offer.airline_direct is False:
        found.append(
            f"Sold by {offer.seller}, not the airline: check that it is one ticket, or a missed "
            "connection and re-checking bags are on you"
        )
    lower = {flight.cabin for flight in offer.flights if _rank(flight.cabin) < _rank(trip.cabin)}
    if lower:
        flights = [f"{f.code} {f.number}" for f in offer.flights if f.cabin in lower]
        found.append(f"Not all in {trip.cabin}: {', '.join(flights)} is in a lower class")
    return found


def trend(points: Points, current: int, usual: PriceRange | None) -> Trend | None:
    """Where the price is heading. None when there is too little to go on.

    The slope is the median over all pairs of days (Theil-Sen), so one odd day cannot tilt it.
    """
    if len(points) < MIN_TREND_POINTS or (points[-1][0] - points[0][0]).days < MIN_TREND_POINTS:
        return None
    recent = [point for point in points if (points[-1][0] - point[0]).days <= TREND_DAYS]
    slopes = [
        (after[1] - before[1]) / (after[0] - before[0]).days
        for before, after in combinations(recent, 2)
        if after[0] > before[0]
    ]
    typical = median(price for _, price in recent)
    percent = 100 * median(slopes) * TREND_DAYS / typical if slopes else 0.0
    if abs(percent) < STEADY_PERCENT:
        direction = "steady"
    else:
        direction = "rising" if percent > 0 else "falling"

    prices = [price for _, price in points]
    cheaper_than = round(100 * sum(price > current for price in prices) / len(prices))
    dearer_than = round(100 * sum(price < current for price in prices) / len(prices))
    if usual and current < usual.low:
        advice = "Buy now"
    elif (usual and current > usual.high) or dearer_than >= 80:
        advice = "Price currently looks high"
    elif cheaper_than >= 80 and direction != "falling":
        advice = "Buy now"
    else:
        advice = "Worth monitoring"
    return Trend(direction, percent, cheaper_than, len(points), advice)


def other_classes(trip: Trip, trips: Sequence[Trip]) -> tuple[Upgrade, ...]:
    """The other classes among `trips`, which all have the same dates and airports."""
    return tuple(
        Upgrade(other.cabin, other.price, round(100 * other.price / trip.price) - 100)
        for other in sorted(trips, key=lambda other: _rank(other.cabin))
        if other.cabin != trip.cabin
    )


def nearby_saving(trip: Trip, trips: Sequence[Trip], min_drop: int) -> Trip | None:
    """The cheapest trip on the same route that leaves and returns within a few days."""
    days = timedelta(days=NEARBY_DAYS)
    close = [
        other
        for other in trips
        if (other.route, other.cabin) == (trip.route, trip.cabin)
        and abs(other.depart - trip.depart) <= days
        and abs(other.back - trip.back) <= days
        and trip.cost - other.cost >= min_drop
    ]
    return min(close, key=lambda other: (other.cost, other.depart, other.back), default=None)


# Lower sorts first. Ties go to the higher score.
RANKINGS: dict[str, Callable[[Deal], float]] = {
    "value": lambda deal: -deal.score.total,
    "price": lambda deal: deal.offer.price,
    "total_cost": lambda deal: deal.cost.total,
    "duration": lambda deal: deal.offer.minutes,
    "direct": lambda deal: deal.offer.stops,
    "quality": lambda deal: -deal.score.comfort,
    "baggage": lambda deal: -(deal.offer.bags.checked or 0) - (deal.offer.bags.carry_on or 0),
    "class": lambda deal: -_rank(deal.trip.cabin),
    "discount": lambda deal: -deal.discount,
    "upgrade": lambda deal: min((abs(other.percent) for other in deal.others), default=9999),
}


def rank(deals: Sequence[Deal], by: str) -> list[Deal]:
    return sorted(deals, key=lambda deal: (RANKINGS[by](deal), -deal.score.total, deal.cost.total))


def _price(price: int, usual: PriceRange | None) -> float | None:
    if usual is None:
        return None
    return _clamp((usual.high - price) / (usual.high - usual.low))


def _layover(connection: Connection) -> float:
    if connection.changes_airport:
        return 0.0
    if connection.overnight:
        return 0.2
    if connection.minutes < TIGHT_MINUTES:
        return 0.5
    if connection.minutes <= LONG_MINUTES // 2:
        return 1.0
    return 0.6 if connection.minutes < LONG_MINUTES else 0.3


def _times(offer: Offer) -> float:
    moments = [moment for leg in offer.legs for moment in (leg.departs, leg.arrives)]
    return sum(moment.hour in WAKING_HOURS for moment in moments) / len(moments)


def _baggage(offer: Offer, travellers: Travellers) -> float | None:
    """How much of the luggage you want is included."""
    wanted = (
        (offer.bags.carry_on, travellers.count if travellers.carry_on else 0),
        (offer.bags.checked, travellers.count * travellers.checked_bags),
    )
    needs = [(included, amount) for included, amount in wanted if amount]
    if not needs:
        return 1.0
    known = [min(1.0, included / amount) for included, amount in needs if included is not None]
    return sum(known) / len(known) if len(known) == len(needs) else None


def _rank(cabin: str) -> int:
    return CABINS.index(cabin)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
