"""One round: read the calendar, look closely at what is new, notify, remember."""

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from heapq import nsmallest

from .config import Alerts, Config
from .evaluate import Deal, Trend, evaluate, nearby_saving, other_classes, rank, trend
from .http import RequestFailed, Throttled
from .models import CABINS, Leg, Offer, Provider, Trip
from .render import money
from .store import Key, Stats, Store

log = logging.getLogger(__name__)

ATTEMPTS = 2  # How many different outbound flights to try before giving up on a trip.

Notify = Callable[[Deal, Stats | None], None]
SameDates = dict[tuple[str, date, date], list[Trip]]


class Scanner:
    def __init__(self, config: Config, provider: Provider, store: Store, notify: Notify) -> None:
        self.config = config
        self.provider = provider
        self.store = store
        self.notify = notify
        self.limits = {
            Trip(multi.route, multi.cabin, multi.legs, 0).key: multi.below
            for multi in config.multi_city
        }

    def run(self, today: date) -> None:
        trips = self.provider.calendar(today) + self._multi_city(today)
        if not trips:
            raise RequestFailed("no prices came back at all")
        self._summarise([trip for trip in trips if trip.key not in self.limits])
        same_dates: SameDates = defaultdict(list)
        for trip in trips:
            same_dates[trip.route, trip.depart, trip.back].append(trip)
        last_seen = self.store.last_seen()

        deals = []
        stopped: Throttled | None = None
        for trip in self._news(trips, same_dates):
            try:
                deal = self._investigate(trip, last_seen.get(trip.key))
            except Throttled as error:
                stopped = error  # Still send what was found before Google had enough.
                break
            if deal:
                deals.append(
                    replace(
                        deal,
                        others=other_classes(trip, same_dates[trip.route, trip.depart, trip.back]),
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
        self.store.forget(trip for trip in trips if self._too_expensive(trip, same_dates))
        if stopped:
            raise stopped

    def _multi_city(self, today: date) -> list[Trip]:
        found = []
        for multi in self.config.multi_city:
            if multi.legs[0].day < today:
                continue
            trip = Trip(multi.route, multi.cabin, multi.legs, 0)
            try:
                price = self.provider.lowest(trip)
            except RequestFailed as error:
                log.warning("No price for %s: %s", multi.route, error)
                continue
            if price is None:
                log.info("No flights for %s within your filters", multi.route)
            else:
                currency = self.config.travellers.currency
                log.info("%s: %s, from %s", multi.route, multi.cabin, money(price, currency))
                found.append(replace(trip, price=price))
        return found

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
        return [trip for trip in shortlist if _is_news(trip, handled, alerts)]

    def _investigate(self, trip: Trip, previous: int | None) -> Deal | None:
        """Find the best flights for a trip and decide if they deserve a message."""
        name = f"{trip.route} {trip.cabin} {trip.depart} to {trip.back}"
        limit = max(self._limit(trip) - trip.ground_cost, trip.price)
        fallback = self.store.usual(trip.route, trip.cabin)
        currency = self.config.travellers.currency
        shortest = self.config.filters.min_layover_minutes
        too_dear: set[Leg] = set()

        def choose(offers: list[Offer]) -> Offer | None:
            """Best by the chosen ranking, among flights within budget and with sane transfers."""
            candidates = [
                evaluate(trip, replace(offer, usual=offer.usual or fallback), self.config)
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
            if offer is None or offer.price <= limit:
                break
            # Lists run behind on what sellers really charge. See if other flights hold up.
            listed, real = money(trip.price, currency), money(offer.price, currency)
            log.info("%s: listed from %s, but %s when booking", name, listed, real)
            too_dear.add(offer.legs[0])
            offer = None
        if offer is None:
            log.info("%s: nothing left within your filters and budget", name)
            self.store.save_handled(trip, None)
            return None

        offer = replace(offer, usual=offer.usual or fallback)
        deal = replace(
            evaluate(trip, offer, self.config),
            trend=self._trend(trip, offer),
            previous=previous if previous != trip.price else None,
            link=self.provider.link(trip),
        )
        if deal.score.total >= self.config.alerts.min_score:
            return deal
        price = money(offer.price, currency)
        log.info("%s: %s but only %d/100", name, price, deal.score.total)
        self.store.save_handled(trip, deal)
        return None

    def _trend(self, trip: Trip, offer: Offer) -> Trend | None:
        """Google's daily prices for this exact trip, or else our own for the route."""
        if offer.history:
            return trend(offer.history, offer.lowest or offer.price, offer.usual)
        return trend(self.store.daily(trip.route, trip.cabin), trip.price, None)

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
            other.price
            for other in same_dates[trip.route, trip.depart, trip.back]
            if other.cabin in lower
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


def _is_news(trip: Trip, handled: Mapping[Key, int], alerts: Alerts) -> bool:
    before = handled.get(trip.key)
    return before is None or before - trip.price >= alerts.min_drop


def _from(trips: Sequence[Trip], weekend: bool, currency: str) -> str:
    costs = [trip.cost for trip in trips if (trip.depart.weekday() >= 5) == weekend]
    return f"from {money(min(costs), currency)}" if costs else "none"
