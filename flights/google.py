"""Google Flights, through the internal calls behind google.com/travel/flights.

None of this is documented or promised by Google. Everything that knows its shape lives in this
file, so another source only has to implement `models.Provider`. Every field read here was
compared with what Google's own page shows; fields whose meaning is unclear are left alone.
"""

import base64
import binascii
import json
import logging
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import product
from math import isqrt
from typing import Any
from urllib.parse import urlencode

import requests

from .config import Airport, Config, Window
from .headers import HEADERS
from .http import RequestFailed, Throttled, Transient, post
from .models import CABINS, Bags, Flight, Leg, Offer, PriceRange, Stretch, Trip

log = logging.getLogger(__name__)

SERVICE = (
    "https://www.google.com/_/FlightsFrontendUi/data/"
    "travel.frontend.flights.FlightsFrontendService/"
)
PAGE = "https://www.google.com/travel/flights/search"
LOCALE_HEADER = "x-goog-ext-259736195-jspb"
MAX_CELLS = 200  # Departure days x return days per calendar request. 210 is refused.
PAUSE = 1.0  # Seconds between requests. Bursts get HTTP 429.
MAX_FAILURES = 2  # Failed requests in a row before a scan stops bothering Google.
INVALID_ARGUMENT = 3  # gRPC status code. The others seen here (9, 13) come and go.
TIMESTAMP = re.compile(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d")

Span = tuple[date, date]


class GoogleFlights:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.currency = config.travellers.currency
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.session.headers[LOCALE_HEADER] = HEADERS[LOCALE_HEADER].replace("EUR", self.currency)
        self.last_call = 0.0
        self.failures = 0

    def calendar(self, today: date) -> list[Trip]:
        window = self.config.trip
        if window is None:
            return []
        trips = []
        blocks = list(_blocks(window, today))
        for cabin, start, end in product(window.classes, window.origins, window.destinations):
            for departs, returns in blocks:
                there = Stretch(start.airport, end.airport, departs[0])
                back = Stretch(end.airport, start.airport, returns[0])
                grid = [[str(day) for day in departs], [str(day) for day in returns]]
                query = [None, self._search((there, back), cabin), *grid]
                try:
                    entries = self._call("GetCalendarGrid", query)[0][1] or []
                    trips += self._trips(entries, window, cabin, start, end)
                except RequestFailed as error:
                    # A gap in the calendar means "unknown", never "sold out".
                    route = f"{start.airport}-{end.airport}"
                    log.warning(
                        "No %s prices for %s, leaving %s to %s: %s", cabin, route, *departs, error
                    )
        return trips

    def lowest(self, trip: Trip) -> int | None:
        offers, _ = self._options(trip, (), None)
        return min((offer.price for offer in offers), default=None)

    def offer(self, trip: Trip, choose: Callable[[list[Offer]], Offer | None]) -> Offer | None:
        chosen: Offer | None = None
        token = None
        for _ in trip.stretches:
            offers, tokens = self._options(trip, chosen.legs if chosen else (), token)
            if chosen:
                offers = [_continue(chosen, offer) for offer in offers]
            best = choose(offers)
            if best is None:
                return None
            token = tokens[offers.index(best)]
            chosen = best
        return self._confirm(trip, chosen, token) if chosen else None

    def link(self, trip: Trip) -> str:
        """The search page for these dates. Links to chosen flights only work inside a session.

        `tfs` is the protobuf message that Google Flights keeps in its own URLs.
        """

        def field(number: int, value: bytes) -> bytes:
            return bytes([number << 3 | 2, len(value)]) + value

        def leg(stretch: Stretch) -> bytes:
            start = field(13, field(2, stretch.origin.encode()))
            end = field(14, field(2, stretch.destination.encode()))
            return field(3, field(2, str(stretch.day).encode()) + start + end)

        people = self.config.travellers
        tfs = b"".join(map(leg, trip.stretches))
        tfs += b"\x40\x01" * people.adults + b"\x40\x02" * people.children
        tfs += bytes([0x48, CABINS.index(trip.cabin) + 1, 0x98, 0x01, _kind(trip.stretches)])
        encoded = base64.urlsafe_b64encode(tfs).decode().rstrip("=")
        return f"{PAGE}?{urlencode({'tfs': encoded, 'curr': self.currency})}"

    def _options(
        self, trip: Trip, chosen: tuple[Leg, ...], token: str | None
    ) -> tuple[list[Offer], list[str]]:
        """Flights for the next leg, each with the lowest price for the trip as a whole."""
        query = [[None, token] if token else [], self._search(trip.stretches, trip.cabin, chosen)]
        chunks = self._call("GetShoppingResults", [*query, 1, 0, 0])
        options = _unique(entry for chunk in chunks for entry in _entries(chunk))
        if not options:
            return [], []
        usual, history = next((found for chunk in chunks if (found := _insight(chunk))), (None, ()))
        fastest = (min(leg.minutes for leg, *_ in options),)
        lowest = min(price for _, price, *_ in options)
        offers = [
            Offer((leg,), price, Bags(carry_on, None), fastest, usual, history, lowest)
            for leg, price, carry_on, _ in options
        ]
        return offers, [option[-1] for option in options]

    def _confirm(self, trip: Trip, offer: Offer, token: str | None) -> Offer | None:
        """Ask who sells these flights. The price can turn out higher than the list promised."""
        search = self._search(trip.stretches, trip.cabin, offer.legs)
        sellers = [
            seller
            for chunk in self._call("GetBookingResults", [[None, token], search, None, 0])
            for entry in _at(chunk, 1, 0) or []
            if (seller := _seller(entry))
        ]
        if not sellers:
            return None
        cheapest = min(sellers, key=lambda seller: seller[1])
        direct = min((s for s in sellers if s[2]), key=lambda seller: seller[1], default=None)
        # Booking with the airline itself is worth a few euros: it is one ticket, and one phone
        # number when something goes wrong.
        if direct and direct[1] - cheapest[1] < self.config.alerts.min_drop:
            cheapest = direct
        name, price, is_airline, bags = cheapest
        return replace(
            offer,
            price=price,
            bags=bags,
            seller=name,
            airline_direct=is_airline,
            airline_price=direct[1] if direct else None,
        )

    def _call(self, name: str, query: list[Any]) -> list[Any]:
        """One request, politely spaced, returning the decoded chunks of the answer."""
        time.sleep(max(0.0, self.last_call + PAUSE - time.monotonic()))
        try:
            form = {"f.req": json.dumps([None, json.dumps(query)])}
            chunks = post(self.session, SERVICE + name, _read, data=form)
        except Transient as error:
            self.failures += 1
            if self.failures >= MAX_FAILURES:
                self.failures = 0
                raise Throttled(f"Google keeps refusing ({error})") from None
            raise
        finally:
            self.last_call = time.monotonic()
        self.failures = 0
        return chunks

    def _search(
        self, stretches: tuple[Stretch, ...], cabin: str, chosen: tuple[Leg, ...] = ()
    ) -> list[Any]:
        """The positional array Google expects. Filters go along, so every price respects them."""
        filters = self.config.filters
        people = self.config.travellers
        legs = []
        for index, stretch in enumerate(stretches):
            flights = chosen[index].flights if index < len(chosen) else ()
            legs.append(
                [
                    [[[stretch.origin, 0]]],
                    [[[stretch.destination, 0]]],
                    None,
                    filters.max_stops + 1,
                    list(filters.only_airlines),
                    list(filters.avoid_airlines),
                    str(stretch.day),
                    [filters.max_hours * 60] if filters.max_hours else None,
                    [
                        [f.origin, str(f.departs.date()), f.destination, None, f.code, f.number]
                        for f in flights
                    ],
                    *([], [], None, None, [], 1),
                ]
            )
        trip: list[Any] = [None, None, _kind(stretches), None, [], CABINS.index(cabin) + 1]
        trip += [[people.adults, people.children, 0, 0], *[None] * 6, legs]
        return [*trip, None, None, None, True, *[None] * 5, [], None, None, None]

    def _trips(
        self, entries: list[Any], window: Window, cabin: str, start: Airport, end: Airport
    ) -> list[Trip]:
        there, back = start.airport, end.airport
        ground = (start.ground_cost + end.ground_cost) * self.config.travellers.count
        minutes = start.ground_minutes + end.ground_minutes
        trips = []
        unreadable = 0
        for entry in entries:
            match entry:
                case [str(depart), str(ret), [[_, int(price), *_], *_], *_] if price > 0:
                    days = date.fromisoformat(depart), date.fromisoformat(ret)
                    if window.allows(*days):
                        stretches = Stretch(there, back, days[0]), Stretch(back, there, days[1])
                        route = f"{there}-{back}"
                        trips.append(Trip(route, cabin, stretches, price, ground, minutes))
                case _:
                    unreadable += 1
        if entries and unreadable == len(entries):
            raise RequestFailed("Google's calendar format has changed")
        return trips


def _blocks(window: Window, today: date) -> Iterator[tuple[Span, Span]]:
    """Cover the travel window with the fewest grids of at most MAX_CELLS.

    A grid of `width` departure days needs `width + spread` return days to hold every trip
    length, so `width` is the largest whole number with width * (width + spread) <= MAX_CELLS.
    """
    spread = window.max_nights - window.min_nights
    width = (isqrt(spread * spread + 4 * MAX_CELLS) - spread) // 2
    first = max(window.earliest_departure, today)
    while first <= window.last_departure:
        last = min(first + timedelta(days=width - 1), window.last_departure)
        earliest_back = first + timedelta(days=window.min_nights)
        latest_back = min(last + timedelta(days=window.max_nights), window.latest_return)
        yield (first, last), (earliest_back, latest_back)
        first = last + timedelta(days=1)


def _read(response: requests.Response) -> list[Any]:
    """Unwrap the envelope. Google reports most failures inside an HTTP 200."""
    try:
        rows = json.loads(response.text.removeprefix(")]}'"))
        answers = [row for row in rows if row[0] == "wrb.fr"]
        chunks = [json.loads(row[2]) for row in answers if row[2] is not None]
        if chunks:
            return chunks
        code = answers[0][5][0]
    except (ValueError, LookupError, TypeError):
        raise RequestFailed("Google's answer has an unknown format") from None
    if code == INVALID_ARGUMENT:
        raise RequestFailed("Google refused the search, check the airport codes and dates")
    raise Transient(f"Google error {code}")


def _entries(chunk: Any) -> Iterator[tuple[Leg, int, int | None, str]]:
    """Every readable itinerary in one chunk: its leg, price, carry-on pieces and token."""
    entries = [entry for section in (2, 3) for entry in _at(chunk, section, 0) or []]
    unreadable = 0
    for entry in entries:
        price, token = _at(entry, 1, 0, 1), _at(entry, 1, 1)
        if price is None:
            continue  # On the timetable, but not for sale.
        try:
            leg = _leg(entry)
        except (LookupError, TypeError, ValueError, binascii.Error):
            unreadable += 1
            continue
        yield leg, price, _at(entry, 4, 6, 1), token
    if entries and unreadable == len(entries):
        raise RequestFailed("Google's flight format has changed")


def _leg(entry: Any) -> Leg:
    """Times come from the tracking token, the only place that has them with a time zone.

    The readable fields next to it leave out zeros: 20:00 is `[20]` and 00:35 is `[None, 35]`.
    """
    token = json.loads(entry[8])[0]
    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    times = [datetime.fromisoformat(stamp.decode()) for stamp in TIMESTAMP.findall(raw)]
    segments = entry[0][2]
    if len(times) != 2 * len(segments):
        raise ValueError("a flight without times")
    return Leg(
        tuple(
            Flight(
                code=segment[22][0],
                number=segment[22][1],
                airline=segment[22][3],
                operated_by=segment[2],
                origin=segment[3],
                destination=segment[6],
                departs=times[2 * index],
                arrives=times[2 * index + 1],
                aircraft=segment[17],
                legroom=segment[14],
                cabin=CABINS[segment[16] - 1],
            )
            for index, segment in enumerate(segments)
        )
    )


def _unique(
    options: Iterable[tuple[Leg, int, int | None, str]],
) -> list[tuple[Leg, int, int | None, str]]:
    """The same flights show up in several chunks and lists. Keep the cheapest of each."""
    best: dict[Leg, tuple[Leg, int, int | None, str]] = {}
    for option in options:
        if option[0] not in best or option[1] < best[option[0]][1]:
            best[option[0]] = option
    return list(best.values())


def _insight(chunk: Any) -> tuple[PriceRange, tuple[tuple[date, int], ...]] | None:
    """What this trip usually costs, and what it did cost over the last two months."""
    data = _at(chunk, 5)
    usual, low, high = _at(data, 2, 1), _at(data, 4, 1), _at(data, 5, 1)
    if not (isinstance(low, int) and isinstance(usual, int) and isinstance(high, int)):
        return None
    if low >= high:
        return None
    history = tuple(
        (datetime.fromtimestamp(stamp / 1000).date(), price)
        for stamp, price in _at(data, 10, 0) or []
        if price
    )
    return PriceRange(low, usual, high, "Google"), history


def _seller(entry: Any) -> tuple[str, int, bool, Bags] | None:
    name, price = _at(entry, 1, 0, 1), _at(entry, 7, 0, 1)
    if not name or not isinstance(price, int):
        return None
    checked, carry_on = _at(entry, 21, 7, 6, 0), _at(entry, 21, 7, 6, 1)
    return name, price, _at(entry, 1, 0, 3) is True, Bags(carry_on, checked)


def _continue(chosen: Offer, following: Offer) -> Offer:
    """Add the next leg to the legs picked so far. The first answer had the price history."""
    return replace(
        chosen,
        legs=chosen.legs + following.legs,
        price=following.price,
        bags=following.bags,
        fastest=chosen.fastest + following.fastest,
    )


def _kind(stretches: tuple[Stretch, ...]) -> int:
    """Google's trip type: 1 for a return trip, 3 for multi-city."""
    if len(stretches) == 2:
        there, back = stretches
        if (there.origin, there.destination) == (back.destination, back.origin):
            return 1
    return 3


def _at(data: Any, *path: int) -> Any:
    """Walk into nested lists. None when any step is missing, as Google leaves out empty ends."""
    for index in path:
        if not isinstance(data, list) or index >= len(data):
            return None
        data = data[index]
    return data
