import unittest
from datetime import date
from typing import Any
from unittest.mock import patch

from flights.config import Alerts, Config, Filters, Travellers, Weights
from flights.google import GoogleFlights
from flights.http import RequestFailed
from flights.models import Bags, Offer, Stretch, Trip


def confirm(sellers: list[Any]) -> Offer | None:
    google = GoogleFlights(Config(None, (), Travellers(), Filters(), Alerts(), Weights()))
    there = Stretch("AMS", "ICN", date(2027, 4, 23))
    trip = Trip("AMS-ICN", "economy", (there, Stretch("ICN", "AMS", date(2027, 5, 5))), 700)
    with patch.object(google, "_call", return_value=[[None, [sellers]]]):
        return google._confirm(trip, Offer((), 700, Bags(1, None), ()), None)


class Sellers(unittest.TestCase):
    def test_sellers_that_cannot_be_read_are_not_the_same_as_no_sellers(self) -> None:
        name = [["KL", "KLM", None, True]]
        readable = [None, name, None, None, None, None, None, [[None, 712]]]
        moved = [None, name, None, None, None, None, None, None, [[None, 712]]]

        offer = confirm([moved, readable])
        self.assertEqual(offer and (offer.seller, offer.price), ("KLM", 712))
        self.assertIsNone(confirm([]))
        with self.assertRaisesRegex(RequestFailed, "seller format has changed"):
            confirm([moved])


if __name__ == "__main__":
    unittest.main()
