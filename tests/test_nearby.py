import unittest
from datetime import date

from flights.evaluate import nearby_saving
from flights.models import Stretch, Trip


def trip(route: str, price: int, depart: int = 23, back: int = 5) -> Trip:
    there, home = route.split("-")
    out = Stretch(there, home, date(2027, 4, depart))
    return Trip(route, "economy", (out, Stretch(home, there, date(2027, 5, back))), price)


class Nearby(unittest.TestCase):
    def test_another_route_is_not_a_cheaper_date(self) -> None:
        deal = trip("AMS-ICN", 700)
        others = [trip("AMS-NRT", 400), trip("DUS-ICN", 500)]
        self.assertIsNone(nearby_saving(deal, [deal, *others], min_drop=10))

        later = trip("AMS-ICN", 650, depart=25, back=7)
        self.assertEqual(nearby_saving(deal, [deal, *others, later], min_drop=10), later)


if __name__ == "__main__":
    unittest.main()
