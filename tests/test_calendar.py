import unittest
from datetime import date
from typing import Any
from unittest.mock import patch

from flights.config import Airport, Alerts, Config, Filters, Travellers, Weights, Window
from flights.google import GoogleFlights


class Calendar(unittest.TestCase):
    def test_an_answer_without_its_empty_end_means_no_prices(self) -> None:
        ams, icn = (Airport("AMS"),), (Airport("ICN"),)
        window = Window(ams, icn, date(2027, 4, 17), date(2027, 5, 27), 7, 7)
        config = Config(window, (), Travellers(), Filters(), Alerts(), Weights())
        answers: tuple[Any, ...] = ([None, []], [None], [], None)
        for chunk in answers:
            with self.subTest(chunk), patch.object(GoogleFlights, "_call", return_value=[chunk]):
                self.assertEqual(GoogleFlights(config).calendar(date(2027, 1, 1)), [])


if __name__ == "__main__":
    unittest.main()
