import unittest
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from flights.config import Alerts, Config, Filters, MultiCity, Travellers, Weights
from flights.models import Bags, Flight, Leg, Offer, Stretch, Trip
from flights.scan import Scanner
from flights.store import Store


def tour(middle: int, home_from: str = "NRT") -> MultiCity:
    """Amsterdam, Seoul, Tokyo and back, with the flight to Tokyo on 2027-05-`middle`."""
    there = Stretch("AMS", "ICN", date(2027, 4, 26))
    between = Stretch("ICN", "NRT", date(2027, 5, middle))
    return MultiCity((there, between, Stretch(home_from, "AMS", date(2027, 5, 8))), below=1500)


class Fake:
    """Sells every trip at the price in `prices`, by the day of its second flight."""

    def __init__(self, prices: dict[int, int]) -> None:
        self.prices = prices

    def calendar(self, today: date) -> list[Trip]:
        return []

    def lowest(self, trip: Trip) -> int | None:
        return self.prices[trip.stretches[1].day.day]

    def offer(self, trip: Trip, choose: Callable[[list[Offer]], Offer | None]) -> Offer | None:
        noon = datetime(2027, 4, 26, 12, tzinfo=UTC)
        ends = noon, noon + timedelta(hours=12)
        flight = Flight("KL", "1", "KLM", None, "AMS", "ICN", *ends, None, None, "economy")
        return Offer((Leg((flight,)),), trip.price, Bags(1, 1), (720,))

    def link(self, trip: Trip) -> str:
        return ""


class MultiCityTrips(unittest.TestCase):
    def scan(self, prices: dict[int, int], store: Store) -> list[int]:
        """The prices in the messages of one scan."""
        multi = tuple(tour(middle) for middle in prices)
        config = Config(None, multi, Travellers(), Filters(), Alerts(), Weights())
        sent: list[int] = []
        scanner = Scanner(config, Fake(prices), store, lambda deal, _: sent.append(deal.trip.price))
        scanner.run(date(2027, 1, 1))
        return sorted(sent)

    def test_names_every_city(self) -> None:
        self.assertEqual(tour(1).route, "AMS-ICN-NRT-AMS")
        self.assertEqual(tour(1, home_from="KIX").route, "AMS-ICN-NRT/KIX-AMS")

    def test_another_middle_date_is_another_trip(self) -> None:
        both, one = Store(None, ""), Store(None, "")
        self.assertEqual(self.scan({1: 1200, 3: 1400}, both), [1200, 1400])
        self.assertEqual(self.scan({1: 1200, 3: 1400}, both), [])
        self.assertEqual(self.scan({1: 1400, 3: 1600}, one), [1400])
        self.assertEqual(self.scan({1: 1400, 3: 1600}, one), [])

    def test_rows_from_before_still_count(self) -> None:
        def upgraded() -> Store:
            store = Store(None, "")
            old = "", "AMS-ICN-NRT-AMS", "economy", "2027-04-26", "2027-05-08", 1200
            store.db.execute("INSERT INTO handled VALUES (?, ?, ?, ?, ?, ?)", old)
            return store

        store = upgraded()
        self.assertEqual(self.scan({1: 1200}, store), [])
        self.assertEqual(self.scan({1: 1600}, store), [])  # Over the limit, so forgotten.
        self.assertEqual(self.scan({1: 1200}, store), [1200])
        # Which of these two wrote the row? Better one message too many than one too few.
        self.assertEqual(self.scan({1: 1200, 3: 1400}, upgraded()), [1200, 1400])


if __name__ == "__main__":
    unittest.main()
