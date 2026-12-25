import unittest
from typing import Any

from flights.google import _insight


class History(unittest.TestCase):
    def test_skips_a_day_without_a_price(self) -> None:
        day = 24 * 60 * 60 * 1000
        points = [[100 * day, 700], [101 * day, None], [102 * day], [103 * day, 710]]
        data: list[Any] = [None, None, [None, 700], None, [None, 640], [None, 890]]
        found = _insight([None] * 5 + [[*data, None, None, None, None, [points]]])
        assert found
        self.assertEqual([price for _, price in found[1]], [700, 710])


if __name__ == "__main__":
    unittest.main()
