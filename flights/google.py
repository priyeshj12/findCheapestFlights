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
from itertools import chain, product
from math import isqrt
from threading import Event, Lock
from typing import Any, NamedTuple
from urllib.parse import urlencode

import requests

from .config import Airport, Config, Window
from .headers import HEADERS
from .http import WORKERS, RequestFailed, Throttled, Transient, in_parallel, post
from .models import CABINS, Bags, Flight, Leg, Offer, PriceRange, Stretch, Trip
from .proxies import Proxies

log = logging.getLogger(__name__)

SERVICE = (
    "https://www.google.com/_/FlightsFrontendUi/data/"
    "travel.frontend.flights.FlightsFrontendService/"
)
PAGE = "https://www.google.com/travel/flights/search"
LOCALE_HEADER = "x-goog-ext-259736195-jspb"
MAX_CELLS = 200  # Departure days x return days per grid. 210 is refused.
MAX_GRAPH_DAYS = 61  # Departure days per graph.
MAX_GRAPHS = 15  # Trip lengths up to which the graph is the faster choice.
GAP = 0.2  # Seconds between the start of two requests. Bursts get HTTP 429.
MAX_FAILURES = WORKERS  # Requests given up on in a row before a scan leaves Google alone.
INVALID_ARGUMENT = 3  # gRPC status code. The others seen here (9, 13) come and go.
TIMESTAMP = re.compile(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d")


class GoogleFlights:
    def __init__(self, config: Config, proxies: Proxies | None = None) -> None:
        self.config = config
        self.proxies = proxies
        self.currency = config.travellers.currency
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.session.headers[LOCALE_HEADER] = HEADERS[LOCALE_HEADER].replace("EUR", self.currency)
        self.lock = Lock()
        self.next_start = 0.0
        self.failures = 0
        self.refused = Event()

    def calendar(self, today: date) -> list[Trip]:
        self.refused.clear()
        self.failures = 0
        window = self.config.trip
        if window is None:
            return []
        places = product(window.classes, window.origins, window.destinations)
        jobs = list(product(places, _questions(window, today)))

        def ask(job: tuple[tuple[str, Airport, Airport], Question]) -> list[Trip]:
            (cabin, start, end), question = job
            there = Stretch(start.airport, end.airport, question.depart)
            back = Stretch(end.airport, start.airport, question.back)
            search = self._search((there, back), cabin, max_hours=0)
            query = [None, search, *question.dates]
            try:
                entries = self._call(question.call, query)[0][1] or []
                return self._trips(entries, window, cabin, start, end)
            except RequestFailed as error:
                # A gap in the calendar means "unknown", never "sold out".
                route = f"{start.airport}-{end.airport}"
                log.warning("No %s prices for %s, %s: %s", cabin, route, question.name, error)
                return []

        return list(chain.from_iterable(in_parallel(ask, jobs)))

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
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next_start)
            self.next_start = start + GAP
        if self.refused.wait(start - now):
            raise Throttled("Google keeps refusing")
        form = {"f.req": json.dumps([None, json.dumps(query)])}
        try:
            chunks = post(
                self.session, SERVICE + name, _read, self.proxies, self.refused, data=form
            )
        except Transient as error:
            with self.lock:
                self.failures += 1
                if self.failures >= MAX_FAILURES:
                    self.refused.set()
            if self.refused.is_set():
                raise Throttled(f"Google keeps refusing ({error})") from None
            raise
        with self.lock:
            self.failures = 0
        return chunks

    def _search(
        self,
        stretches: tuple[Stretch, ...],
        cabin: str,
        chosen: tuple[Leg, ...] = (),
        max_hours: int | None = None,
    ) -> list[Any]:
        """The positional array Google expects. Filters go along, so prices respect them.

        Except for the time limit in the calendar: with one, Google leaves out nearly every
        price. There it is lifted with `max_hours=0`, and applied when flights are picked.
        """
        filters = self.config.filters
        hours = filters.max_hours if max_hours is None else max_hours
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
                    [hours * 60] if hours else None,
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


class Question(NamedTuple):
    """One calendar request: which call, an example trip, the dates to cover, and a name."""

    call: str
    depart: date
    back: date
    dates: list[Any]
    name: str


def _questions(window: Window, today: date) -> list[Question]:
    """Cover the travel window with calendar requests.

    The graph takes one trip length at a time but answers from prices Google already has, mostly
    within half a second. The grid covers many lengths at once but can take 30 seconds. So the
    grid is only for windows with so many lengths that the graph would need a flood of requests.
    Both skip the requests that cannot hold a trip on the wanted departure and return days.
    """
    first = max(window.earliest_departure, today)
    if window.max_nights - window.min_nights < MAX_GRAPHS:
        return list(_graphs(window, first))
    return list(_grids(window, first))


def _graphs(window: Window, first: date) -> Iterator[Question]:
    for nights in range(window.min_nights, window.max_nights + 1):
        stay = timedelta(days=nights)
        for start, end in _spans(first, window.latest_return - stay, MAX_GRAPH_DAYS):
            if not _possible(window, start, end, [nights]):
                continue
            dates = [[str(start), str(end)], None, [nights, nights]]
            name = f"{nights} nights, leaving {start} to {end}"
            yield Question("GetCalendarGraph", start, start + stay, dates, name)


def _grids(window: Window, first: date) -> Iterator[Question]:
    """A grid of `width` departure days needs `width + spread` return days to hold every trip
    length, so `width` is the largest whole number with width * (width + spread) <= MAX_CELLS.
    """
    spread = window.max_nights - window.min_nights
    width = (isqrt(spread * spread + 4 * MAX_CELLS) - spread) // 2
    lengths = range(window.min_nights, window.max_nights + 1)
    for start, end in _spans(first, window.last_departure, width):
        if not _possible(window, start, end, lengths):
            continue
        back = start + timedelta(days=window.min_nights)
        latest = min(end + timedelta(days=window.max_nights), window.latest_return)
        dates = [[str(start), str(end)], [str(back), str(latest)]]
        yield Question("GetCalendarGrid", start, back, dates, f"leaving {start} to {end}")


def _possible(window: Window, start: date, end: date, lengths: Iterable[int]) -> bool:
    departures = [start + timedelta(days=days) for days in range((end - start).days + 1)]
    return any(
        window.allows(day, day + timedelta(days=nights)) for nights in lengths for day in departures
    )


def _spans(first: date, last: date, days: int) -> Iterator[tuple[date, date]]:
    while first <= last:
        end = min(first + timedelta(days=days - 1), last)
        yield first, end
        first = end + timedelta(days=1)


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
