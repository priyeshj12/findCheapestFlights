"""Google Flights: the price calendar behind the date picker on google.com/travel/flights.

This is an internal, undocumented endpoint. Everything that knows its shape lives in this file,
so replacing the source means replacing `GoogleFlights.search` and `search_url`.
"""

import base64
import json
import logging
import time
from collections.abc import Iterator
from datetime import date, timedelta
from math import isqrt
from typing import Any
from urllib.parse import urlencode

import requests

from .config import Config
from .deals import Trip
from .headers import HEADERS
from .http import RequestFailed, Transient, post

log = logging.getLogger(__name__)

CALENDAR_URL = (
    "https://www.google.com/_/FlightsFrontendUi/data/"
    "travel.frontend.flights.FlightsFrontendService/GetCalendarGrid"
)
SEARCH_URL = "https://www.google.com/travel/flights/search"
MAX_CELLS = 200  # Departure days x return days per request. 210 is refused.
PAUSE = 1.0  # Seconds between requests. Bursts get HTTP 429.
INVALID_ARGUMENT = 3  # gRPC status code. The others seen here (9, 13) come and go.

Span = tuple[date, date]


class GoogleFlights:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def search(self, config: Config, today: date) -> list[Trip]:
        """Every priced trip that fits the config.

        A block that fails is skipped, so a trip missing from the result means "unknown", not
        "gone". Raises RequestFailed only when no block at all came back.
        """
        trips: list[Trip] = []
        failure: RequestFailed | None = None
        blocks = list(_blocks(config, today))
        failed = 0
        for index, (departs, returns) in enumerate(blocks):
            if index:
                time.sleep(PAUSE)
            query = _query(config.origin, config.destination, departs, returns)
            try:
                entries = post(self.session, CALENDAR_URL, _read, data={"f.req": query})
                trips += _parse(entries)
            except RequestFailed as error:
                log.warning("No prices for departures %s to %s: %s", *departs, error)
                failure = error
                failed += 1
        if failure and failed == len(blocks):
            raise failure
        return [
            trip
            for trip in trips
            if config.min_nights <= trip.nights <= config.max_nights
            and trip.back <= config.latest_return
        ]


def search_url(origin: str, destination: str, trip: Trip) -> str:
    """Link to this exact trip. `tfs` is the protobuf that Google Flights keeps in its own URLs."""

    def field(number: int, value: bytes) -> bytes:
        return bytes([number << 3 | 2, len(value)]) + value

    def leg(day: date, start: str, end: str) -> bytes:
        airports = field(13, field(2, start.encode())) + field(14, field(2, end.encode()))
        return field(3, field(2, day.isoformat().encode()) + airports)

    one_adult, economy, round_trip = b"\x40\x01", b"\x48\x01", b"\x98\x01\x01"
    legs = leg(trip.depart, origin, destination) + leg(trip.back, destination, origin)
    tfs = base64.urlsafe_b64encode(legs + one_adult + economy + round_trip).decode().rstrip("=")
    return f"{SEARCH_URL}?{urlencode({'tfs': tfs, 'curr': 'EUR'})}"


def _blocks(config: Config, today: date) -> Iterator[tuple[Span, Span]]:
    """Cover the travel window with the fewest grids of at most MAX_CELLS.

    A grid of `width` departure days needs `width + spread` return days to hold every trip
    length, so `width` is the largest whole number with width * (width + spread) <= MAX_CELLS.
    """
    spread = config.max_nights - config.min_nights
    width = (isqrt(spread * spread + 4 * MAX_CELLS) - spread) // 2
    first = max(config.earliest_departure, today)
    while first <= config.last_departure:
        last = min(first + timedelta(days=width - 1), config.last_departure)
        earliest_back = first + timedelta(days=config.min_nights)
        latest_back = min(last + timedelta(days=config.max_nights), config.latest_return)
        yield (first, last), (earliest_back, latest_back)
        first = last + timedelta(days=1)


def _query(origin: str, destination: str, departs: Span, returns: Span) -> str:
    """The positional array the calendar expects: one adult, economy, any number of stops."""

    def leg(start: str, end: str, day: date) -> list[Any]:
        route = [[[[start, 0]]], [[[end, 0]]]]
        return [*route, None, 0, [], [], str(day), None, [], [], [], None, None, [], 1]

    legs = [leg(origin, destination, departs[0]), leg(destination, origin, returns[0])]
    trip = [None, None, 1, None, [], 1, [1, 0, 0, 0], *[None] * 6, legs]
    trip += [None, None, None, True, *[None] * 5, [], None, None, None]
    grid = [None, trip, [str(day) for day in departs], [str(day) for day in returns]]
    return json.dumps([None, json.dumps(grid)])


def _read(response: requests.Response) -> list[Any]:
    """Unwrap the envelope. Google reports most failures inside an HTTP 200."""
    try:
        rows = json.loads(response.text.removeprefix(")]}'"))
        row = next(row for row in rows if row[0] == "wrb.fr")
        if row[2] is not None:
            return json.loads(row[2])[1] or []
        code = row[5][0]
    except (ValueError, LookupError, TypeError, StopIteration):
        raise RequestFailed("Google's answer has an unknown format") from None
    if code == INVALID_ARGUMENT:
        raise RequestFailed("Google refused the search, check the airport codes and dates")
    raise Transient(f"Google error {code}")


def _parse(entries: list[Any]) -> list[Trip]:
    trips = [trip for entry in entries if (trip := _trip(entry))]
    if entries and not trips:
        raise RequestFailed("Google's price format has changed")
    if len(trips) < len(entries):
        log.info("Skipped %d calendar entries without a usable price", len(entries) - len(trips))
    return trips


def _trip(entry: Any) -> Trip | None:
    match entry:
        case [str(depart), str(back), [[_, int(price), *_], *_], *_] if price > 0:
            try:
                return Trip(date.fromisoformat(depart), date.fromisoformat(back), price)
            except ValueError:
                return None
    return None
