"""Settings from a TOML file, checked before the first request goes out."""

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import MISSING, dataclass, field, fields
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, TypeVar, get_args, get_origin

from .models import CABINS, Stretch

T = TypeVar("T")

AIRPORT = re.compile(r"[A-Z]{3}")
AIRLINE = re.compile(r"[A-Z0-9]{2}")
WEBHOOK = re.compile(r"https://(\w+\.)?discord(app)?\.com/api/(v\d+/)?webhooks/\d+/[\w-]+")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RANKINGS = (
    *("value", "price", "total_cost", "duration", "direct"),
    *("quality", "baggage", "class", "discount", "upgrade"),
)
MAX_NIGHTS = 180


class ConfigError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Airport:
    airport: str
    ground_cost: int = 0
    ground_minutes: int = 0


@dataclass(frozen=True, slots=True)
class Window:
    origins: tuple[Airport, ...]
    destinations: tuple[Airport, ...]
    earliest_departure: date
    latest_return: date
    min_nights: int
    max_nights: int
    departure_days: tuple[str, ...] = ()
    return_days: tuple[str, ...] = ()
    classes: tuple[str, ...] = ("economy",)

    @property
    def last_departure(self) -> date:
        return self.latest_return - timedelta(days=self.min_nights)

    def allows(self, depart: date, back: date) -> bool:
        return (
            self.min_nights <= (back - depart).days <= self.max_nights
            and back <= self.latest_return
            and (not self.departure_days or DAYS[depart.weekday()] in self.departure_days)
            and (not self.return_days or DAYS[back.weekday()] in self.return_days)
        )


@dataclass(frozen=True, slots=True)
class MultiCity:
    legs: tuple[Stretch, ...]
    below: int
    cabin: str = "economy"

    @property
    def route(self) -> str:
        """AMS-ICN-NRT-AMS, or AMS-ICN/NRT-AMS when you get from ICN to NRT on your own."""
        cities = [self.legs[0].origin]
        for before, after in pairwise(self.legs):
            gap = before.destination != after.origin
            cities.append(f"{before.destination}/{after.origin}" if gap else after.origin)
        return "-".join([*cities, self.legs[-1].destination])


@dataclass(frozen=True, slots=True)
class Travellers:
    adults: int = 1
    children: int = 0
    carry_on: bool = True
    checked_bags: int = 0
    checked_bag_fee: int = 0
    currency: str = "EUR"

    @property
    def count(self) -> int:
        return self.adults + self.children


@dataclass(frozen=True, slots=True)
class Filters:
    max_stops: int = 2
    max_hours: int = 0
    min_layover_minutes: int = 60
    only_airlines: tuple[str, ...] = ()
    avoid_airlines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Alerts:
    below: Mapping[str, int] = field(default_factory=dict)
    min_score: int = 50
    min_drop: int = 10
    upgrade_within_percent: int = 0
    rank_by: str = "value"
    max_per_class: int = 3
    check_every_minutes: int = 60


@dataclass(frozen=True, slots=True)
class Weights:
    price: int = 40
    duration: int = 20
    stops: int = 10
    layovers: int = 10
    times: int = 5
    baggage: int = 15


@dataclass(frozen=True, slots=True)
class Config:
    trip: Window | None
    multi_city: tuple[MultiCity, ...]
    travellers: Travellers
    filters: Filters
    alerts: Alerts
    weights: Weights

    @property
    def last_departure(self) -> date:
        ends = [multi.legs[0].day for multi in self.multi_city]
        return max([*ends, self.trip.last_departure] if self.trip else ends)


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from None
    try:
        config = _read(raw)
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from None
    if problems := [problem for problem, wrong in _problems(config) if wrong]:
        raise ConfigError(f"{path}: " + "; ".join(problems))
    return config


def check_webhook(url: str | None) -> str:
    if not url:
        raise ConfigError("DISCORD_WEBHOOK_URL is not set (use --dry-run to go without Discord)")
    if not WEBHOOK.fullmatch(url):
        raise ConfigError("DISCORD_WEBHOOK_URL is not a Discord webhook URL")
    return url


def _read(raw: dict[str, Any]) -> Config:
    sections = {entry.name for entry in fields(Config)}
    if unknown := raw.keys() - sections:
        raise ConfigError(f"unknown section [{', '.join(sorted(unknown))}]")
    if "trip" not in raw and not raw.get("multi_city"):
        raise ConfigError("add a [trip], or at least one [[multi_city]]")

    trip = raw.get("trip")
    if isinstance(trip, dict):
        for name in ("origins", "destinations"):
            if isinstance(trip.get(name), list):
                trip[name] = [
                    _build(Airport, {"airport": item} if isinstance(item, str) else item, name)
                    for item in trip[name]
                ]
    multi_city = []
    for number, item in enumerate(raw.get("multi_city", []), 1):
        where = f"multi_city {number}"
        if isinstance(item, dict) and isinstance(item.get("legs"), list):
            item["legs"] = [_build(Stretch, leg, f"{where} leg") for leg in item["legs"]]
        multi_city.append(_build(MultiCity, item, where))
    return Config(
        trip=_build(Window, trip, "trip") if trip is not None else None,
        multi_city=tuple(multi_city),
        travellers=_build(Travellers, raw.get("travellers", {}), "travellers"),
        filters=_build(Filters, raw.get("filters", {}), "filters"),
        alerts=_build(Alerts, raw.get("alerts", {}), "alerts"),
        weights=_build(Weights, raw.get("weights", {}), "weights"),
    )


def _build(cls: type[T], raw: Any, where: str) -> T:
    """Turn a TOML table into a dataclass, naming every key that is unknown, missing or wrong."""
    if not isinstance(raw, dict):
        raise ConfigError(f"[{where}] must be a table")
    known = {entry.name: entry for entry in fields(cls)}  # type: ignore[arg-type]
    problems = [f"[{where}] has no setting '{name}'" for name in sorted(raw.keys() - known.keys())]
    values = {}
    for name, entry in known.items():
        if name in raw:
            values[name] = tuple(raw[name]) if isinstance(raw[name], list) else raw[name]
            if not _fits(values[name], entry.type):
                problems.append(f"[{where}] '{name}' must be {_describe(entry.type)}")
        elif entry.default is MISSING and entry.default_factory is MISSING:
            problems.append(f"[{where}] '{name}' is missing")
    if problems:
        raise ConfigError("; ".join(problems))
    return cls(**values)


def _fits(value: Any, kind: Any) -> bool:
    if get_origin(kind) is tuple:
        return type(value) is tuple and all(type(item) is get_args(kind)[0] for item in value)
    if get_origin(kind) is Mapping:
        return type(value) is dict and all(type(item) is int for item in value.values())
    return type(value) is kind


def _describe(kind: Any) -> str:
    if get_origin(kind) is tuple:
        return "a list, such as [...]"
    if get_origin(kind) is Mapping:
        return "a table of whole numbers"
    names = {int: "a whole number", str: "text in quotes", bool: "true or false"}
    return names.get(kind, "a date without quotes, such as 2027-04-17")


def _problems(config: Config) -> Iterable[tuple[str, bool]]:
    people, filters, alerts = config.travellers, config.filters, config.alerts
    airports = [code for multi in config.multi_city for leg in multi.legs for code in _ends(leg)]
    cabins = [*alerts.below, *(multi.cabin for multi in config.multi_city)]

    if trip := config.trip:
        places = [*trip.origins, *trip.destinations]
        airports += [place.airport for place in places]
        cabins += trip.classes
        days = {*trip.departure_days, *trip.return_days}
        yield (
            "[trip] needs at least one origin and one destination",
            not (trip.origins and trip.destinations),
        )
        for listed in ([place.airport for place in places], trip.classes):
            yield (
                "[trip] an airport or class is listed more than once",
                len(set(listed)) < len(listed),
            )
        yield (
            "[trip] ground_cost and ground_minutes cannot be negative",
            any(min(place.ground_cost, place.ground_minutes) < 0 for place in places),
        )
        yield (
            f"[trip] needs 1 <= min_nights <= max_nights <= {MAX_NIGHTS}",
            not (1 <= trip.min_nights <= trip.max_nights <= MAX_NIGHTS),
        )
        yield (
            "[trip] min_nights does not fit between earliest_departure and latest_return",
            (trip.earliest_departure > trip.last_departure),
        )
        yield f"[trip] days must be from {', '.join(DAYS)}", not days <= set(DAYS)
        yield "[trip] needs at least one class", not trip.classes
        for cabin in trip.classes:
            yield f"[alerts] below has no price for {cabin}", alerts.below.get(cabin, 0) < 1
    for multi in config.multi_city:
        order = [leg.day for leg in multi.legs]
        yield (
            "[[multi_city]] needs two or more legs, in date order",
            (len(order) < 2 or order != sorted(order)),
        )
        yield "[[multi_city]] below must be at least 1", multi.below < 1

    yield "airports are three-letter codes such as AMS", not all(map(AIRPORT.fullmatch, airports))
    yield f"classes are {', '.join(CABINS)}", not set(cabins) <= set(CABINS)
    yield (
        "[filters] airlines are two-character codes such as KL",
        not all(map(AIRLINE.fullmatch, [*filters.only_airlines, *filters.avoid_airlines])),
    )
    yield "[filters] max_stops must be 0, 1 or 2", filters.max_stops not in (0, 1, 2)
    yield (
        "[filters] numbers cannot be negative",
        (min(filters.max_hours, filters.min_layover_minutes) < 0),
    )
    yield (
        "[travellers] needs 1 to 9 people, at least one of them an adult",
        not (people.adults >= 1 and people.children >= 0 and people.count <= 9),
    )
    yield (
        "[travellers] bag numbers cannot be negative",
        (min(people.checked_bags, people.checked_bag_fee) < 0),
    )
    yield (
        "[travellers] currency is a three-letter code such as EUR",
        not re.fullmatch(r"[A-Z]{3}", people.currency),
    )
    yield "[alerts] min_score is between 0 and 100", not 0 <= alerts.min_score <= 100
    yield "[alerts] upgrade_within_percent cannot be negative", alerts.upgrade_within_percent < 0
    yield (
        "[alerts] min_drop, max_per_class and check_every_minutes must be at least 1",
        (min(alerts.min_drop, alerts.max_per_class, alerts.check_every_minutes) < 1),
    )
    yield f"[alerts] rank_by is one of {', '.join(RANKINGS)}", alerts.rank_by not in RANKINGS
    weights = [getattr(config.weights, entry.name) for entry in fields(Weights)]
    yield "[weights] cannot be negative or all zero", min(weights) < 0 or not sum(weights)


def _ends(leg: Stretch) -> tuple[str, str]:
    return leg.origin, leg.destination
