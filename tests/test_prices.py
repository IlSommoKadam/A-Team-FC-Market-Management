"""Scala prezzi EA, tassa e analisi vendite. I valori attesi sono letterali."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import futbin_scan as scan


class PriceLadderTests(unittest.TestCase):
    def test_steps_match_at_band_edges(self):
        expected = {
            0: 50, 149: 50, 999: 50,
            1000: 100, 9999: 100,
            10000: 250, 49999: 250,
            50000: 500, 99999: 500,
            100000: 1000,
        }
        for price, step in expected.items():
            self.assertEqual(srv.price_step(price), step, price)
            self.assertEqual(scan.ea_step(price), step, price)

    def test_round_price_floors_and_keeps_minimum(self):
        expected = {
            0: 150, 149: 150, 999: 950, 1000: 1000, 9999: 9900,
            10000: 10000, 49999: 49750, 50000: 50000, 99999: 99500, 100000: 100000,
        }
        for price, rounded in expected.items():
            self.assertEqual(srv.round_price(price), rounded, price)

    def test_step_down(self):
        self.assertEqual(srv.step_down(1000), 950)
        self.assertEqual(srv.step_down(10000), 9900)
        self.assertEqual(srv.step_down(150), 150)

    def test_tax_truncates(self):
        self.assertEqual(srv.net_after_tax(1000), 950)
        self.assertEqual(srv.net_after_tax(101), 95)
        self.assertEqual(srv.net_after_tax(10000), 9500)


class AnalyseTests(unittest.TestCase):
    def test_too_few_sales(self):
        base = datetime(2026, 1, 1, 12, 0, 0)
        sold = [(base, 1000), (base, 2000), (base, 3000), (base, 4000)]
        self.assertIsNone(scan.analyse(sold, 0, 1))

    def test_profit_from_percentiles(self):
        base = datetime(2026, 1, 1, 12, 0, 0)
        prices = [1000, 2000, 3000, 4000, 5000]
        sold = [(base + timedelta(hours=i), p) for i, p in enumerate(prices)]
        out = scan.analyse(sold, 0, 1)
        self.assertEqual(out["buy_target"], 1000)
        self.assertEqual(out["sell_target"], 5000)
        self.assertEqual(out["profit"], 3750)

    def test_round_down_has_no_minimum(self):
        base = datetime(2026, 1, 1, 12, 0, 0)
        prices = [40, 60, 80, 90, 110]
        sold = [(base + timedelta(hours=i), p) for i, p in enumerate(prices)]
        out = scan.analyse(sold, 0, 1)
        self.assertEqual(out["buy_target"], 0)
        self.assertIsNone(out["roi_pct"])


if __name__ == "__main__":
    unittest.main()
