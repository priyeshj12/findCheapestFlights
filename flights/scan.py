"""One round: read the calendar, look closely at what is new, notify, remember."""

import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from heapq import nsmallest
from typing import NamedTuple

from .config import Alerts, Config, MultiCity
from .evaluate import Deal, evaluate, nearby_saving, other_classes, rank, trend
from .http import RequestFailed, Throttled, in_parallel
from .models import CABINS, Leg, Offer, PriceRange, Provider, Stretch, Trip
from .render import money
from .store import Key, Stats, Store, old_route

log = logging.getLogger(__name__)

ATTEMPTS = 2  # How many different outbound flights to try before giving up on a trip.

Notify = Callable[[Deal, Stats | None], None]


class Background(NamedTuple):
    """What our own history says about a route."""

    usual: PriceRange | None
    daily: list[tuple[date, int]]


class Finding(NamedTuple):
    trip: Trip
    deal: Deal | None  # None when no flights fit the filters and the budget.
    worth_it: bool


SameDates = dict[tuple[str, tuple[Stretch, ...]], list[Trip]]


class Scanner:
    def __init__(self, config: Config, provider: Provider, store: Store, notify: Notify) -> None:
        self.config = config
        self.provider = provider
        self.store = store
        self.notify = notify
        self.stopped: Throttled | None = None
        self.limits = {
            Trip(multi.route, multi.cabin, multi.legs, 0).key: multi.below
            for multi in config.multi_city
        }
        # Older rows of a multi-city trip still count, if no other trip can have written them.
        old = {key: (old_route(key[0]), *key[1:]) for key in self.limits}
        shared = Counter(old.values())
        self.old_keys = {key: before for key, before in old.items() if shared[before] == 1}

    def run(self, today: date) -> None:
        trips = self.provider.calendar(today) + self._multi_city(today)
        if not trips:
            raise RequestFailed("no prices came back at all")
        self._summarise([trip for trip in trips if trip.key not in self.limits])
        same_dates: SameDates = defaultdict(list)
        for trip in trips:
            same_dates[trip.route, trip.stretches].append(trip)
        last_seen = self.store.last_seen()

        # Workers only talk to the provider. The database belongs to this thread.
        news = self._news(trips, same_dates)
        known = {(trip.route, trip.cabin): self._background(trip) for trip in news}
        self.stopped = None
        findings = in_parallel(
            lambda trip: self._investigate(trip, known[trip.route, trip.cabin]), news
        )
        deals = []
        for finding in findings:
            if finding is None:
                continue  # No answer. It is still news in the next scan.
            trip, deal, worth_it = finding
            if deal is None or not worth_it:
                self.store.save_handled(trip, deal)
                continue
            previous = self._before(trip, last_seen)
            deals.append(
                replace(
                    deal,
                    previous=previous if previous != trip.price else None,
                    others=other_classes(trip, same_dates[trip.route, trip.stretches]),
                    nearby=nearby_saving(trip, trips, self.config.alerts.min_drop),
                )
            )
        try:
            # A trip counts as handled only once its message is out. Whatever stops this loop,
            # the rest comes back in the next scan.
            for deal in rank(deals, self.config.alerts.rank_by):
                self.notify(deal, self.store.stats(deal.trip.route, deal.trip.cabin))
                self.store.save_handled(deal.trip, deal)
        finally:
            self.store.save_prices(trips, last_seen)
        dear = [trip.key for trip in trips if self._too_expensive(trip, same_dates)]
        self.store.forget(dear + [self.old_keys[key] for key in dear if key in self.old_keys])
        if self.stopped:
            raise self.stopped

    def _multi_city(self, today: date) -> list[Trip]:
        def ask(multi: MultiCity) -> Trip | None:
            trip = Trip(multi.route, multi.cabin, multi.legs, 0)
            try:
                price = self.provider.lowest(trip)
            except RequestFailed as error:
                log.warning("No price for %s: %s", multi.route, error)
                return None
            if price is None:
                log.info("No flights for %s within your filters", multi.route)
                return None
            currency = self.config.travellers.currency
            log.info("%s: %s, from %s", multi.route, multi.cabin, money(price, currency))
            return replace(trip, price=price)

        ahead = [multi for multi in self.config.multi_city if multi.legs[0].day >= today]
        return [trip for trip in in_parallel(ask, ahead) if trip]

    def _news(self, trips: Sequence[Trip], same_dates: SameDates) -> list[Trip]:
        """The cheapest trips per class, minus those already handled at about this price.

        The shortlist is taken before dropping known trips. The other way around, every scan
        would announce the next few trips down the list until all of them had been sent.
        """
        alerts = self.config.alerts
        handled = self.store.handled()
        shortlist = []
        for cabin in CABINS:
            wanted = [t for t in trips if t.cabin == cabin and self._qualifies(t, same_dates)]
            calendar = [trip for trip in wanted if trip.key not in self.limits]
            shortlist += nsmallest(
                alerts.max_per_class, calendar, key=lambda t: (t.cost, t.depart, t.back)
            )
            shortlist += [trip for trip in wanted if trip.key in self.limits]
        return [t for t in shortlist if _is_news(t, self._before(t, handled), alerts)]

    def _before(self, trip: Trip, prices: Mapping[Key, int]) -> int | None:
        """Its price in `prices`, under its own key or else under the older one."""
        return prices.get(trip.key, prices.get(self.old_keys.get(trip.key, trip.key)))

    def _background(self, trip: Trip) -> Background:
        store = self.store
        return Background(store.usual(trip.route, trip.cabin), store.daily(trip.route, trip.cabin))

    def _investigate(self, trip: Trip, known: Background) -> Finding | None:
        """Find the best flights for a trip and judge them. None when there was no answer."""
        name = f"{trip.route} {trip.cabin} {trip.depart} to {trip.back}"
        limit = max(self._limit(trip) - trip.ground_cost, trip.price)
        currency = self.config.travellers.currency
        shortest = self.config.filters.min_layover_minutes
        too_dear: set[Leg] = set()

        def choose(offers: list[Offer]) -> Offer | None:
            """Best by the chosen ranking, among flights within budget and with sane transfers."""
            candidates = [
                evaluate(trip, replace(offer, usual=offer.usual or known.usual), self.config)
                for offer in offers
                if offer.price <= limit
                and offer.legs[0] not in too_dear
                and all(c.minutes >= shortest for leg in offer.legs for c in leg.connections)
            ]
            if not candidates:
                return None
            best = rank(candidates, self.config.alerts.rank_by)[0].offer
            return next(offer for offer in offers if offer.legs == best.legs)

        offer = None
        for _ in range(ATTEMPTS):
            try:
                offer = self.provider.offer(trip, choose)
            except RequestFailed as error:
                log.warning("No details for %s, trying again next time: %s", name, error)
                return None
            except Throttled as error:
                self.stopped = error  # What the other workers found still gets sent.
                return None
            if offer is None or offer.price <= limit:
                break
            # Lists run behind on what sellers really charge. See if other flights hold up.
            listed, real = money(trip.price, currency), money(offer.price, currency)
            log.info("%s: listed from %s, but %s when booking", name, listed, real)
            too_dear.add(offer.legs[0])
            offer = None
        if offer is None:
            log.info("%s: nothing left within your filters and budget", name)
            return Finding(trip, None, False)

        offer = replace(offer, usual=offer.usual or known.usual)
        deal = replace(
            evaluate(trip, offer, self.config),
            # Google's daily prices for this exact trip, or else our own for the route.
            trend=trend(offer.history, offer.lowest or offer.price, offer.usual)
            if offer.history
            else trend(known.daily, trip.price, None),
            link=self.provider.link(trip),
        )
        worth_it = deal.score.total >= self.config.alerts.min_score
        if not worth_it:
            price = money(offer.price, currency)
            log.info("%s: %s but only %d/100", name, price, deal.score.total)
        return Finding(trip, deal, worth_it)

    def _limit(self, trip: Trip) -> int:
        return self.limits.get(trip.key) or self.config.alerts.below.get(trip.cabin, 0)

    def _qualifies(self, trip: Trip, same_dates: SameDates) -> bool:
        return trip.cost < self._limit(trip) or self._is_cheap_upgrade(trip, same_dates)

    def _is_cheap_upgrade(self, trip: Trip, same_dates: SameDates) -> bool:
        """Only a little more than the best lower class on the same dates."""
        within = self.config.alerts.upgrade_within_percent
        if not within or trip.cabin == CABINS[0]:
            return False
        lower = CABINS[: CABINS.index(trip.cabin)]
        prices = [
            other.price for other in same_dates[trip.route, trip.stretches] if other.cabin in lower
        ]
        return bool(prices) and trip.price <= min(prices) * (1 + within / 100)

    def _too_expensive(self, trip: Trip, same_dates: SameDates) -> bool:
        if trip.cost < self._limit(trip) + self.config.alerts.min_drop:
            return False
        return not self._is_cheap_upgrade(trip, same_dates)

    def _summarise(self, trips: Sequence[Trip]) -> None:
        currency = self.config.travellers.currency
        for cabin in CABINS:
            found = [trip for trip in trips if trip.cabin == cabin]
            if not found:
                continue
            best = min(found, key=lambda trip: trip.cost)
            log.info(
                "%s: %d trips, cheapest %s for %s, %s to %s (weekday %s, weekend %s)",
                cabin,
                len(found),
                money(best.cost, currency),
                best.route,
                best.depart,
                best.back,
                *(_from(found, weekend, currency) for weekend in (False, True)),
            )


def _is_news(trip: Trip, before: int | None, alerts: Alerts) -> bool:
    return before is None or before - trip.price >= alerts.min_drop


def _from(trips: Sequence[Trip], weekend: bool, currency: str) -> str:
    costs = [trip.cost for trip in trips if (trip.depart.weekday() >= 5) == weekend]
    return f"from {money(min(costs), currency)}" if costs else "none"
