import unittest
from datetime import date

from flights.config import Airport, Window
from flights.google import _questions


def names(departure: tuple[str, ...], back: tuple[str, ...], max_nights: int = 14) -> list[str]:
    start, end = date(2027, 4, 17), date(2027, 5, 27)
    ams, icn = (Airport("AMS"),), (Airport("ICN"),)
    window = Window(ams, icn, start, end, 7, max_nights, departure, back)
    return [question.name for question in _questions(window, date(2027, 1, 1))]


class Questions(unittest.TestCase):
    def test_only_asks_for_trips_that_fit_the_wanted_days(self) -> None:
        self.assertEqual(len(names((), ())), 8)
        self.assertEqual(len(names(("fri",), ())), 8)
        # Friday to Sunday is 2 nights, or 9.
        self.assertEqual(names(("fri",), ("sun",)), ["9 nights, leaving 2027-04-17 to 2027-05-18"])

    def test_the_grid_skips_weeks_without_a_departure_day(self) -> None:
        everything, fridays = names((), (), max_nights=40), names(("fri",), (), max_nights=40)
        self.assertEqual((len(everything), len(fridays)), (7, 4))


if __name__ == "__main__":
    unittest.main()
