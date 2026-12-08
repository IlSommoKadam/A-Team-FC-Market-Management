"""Versione della carta dalla pagina giocatore (Popular dice sempre "Normal") e scambi di una carta recente."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import futbin_scan as fs

TOTW_PAGE = ('{"@type":"PropertyValue","name":"Card Type","value":"Team of the Week"},'
             '{"@type":"PropertyValue","name":"Promo Program","value":"Team of the Week"}')
BASE_PAGE = '{"@type":"PropertyValue","name":"Card Type","value":"Gold"}'


class CardVersionTest(unittest.TestCase):
    def test_revision_from_structured_data(self):
        self.assertEqual(fs.revision_from_page(TOTW_PAGE), "Team of the Week")
        self.assertEqual(fs.card_category(fs.revision_from_page(TOTW_PAGE)), "special")

    def test_base_card_keeps_list_revision(self):
        self.assertEqual(fs.revision_from_page(BASE_PAGE), "")
        self.assertEqual(fs.revision_from_page(""), "")

    def test_list_revision_wins(self):
        page = '<span class="table-player-revision x">Holo TOTW</span>' + TOTW_PAGE
        self.assertEqual(fs.revision_from_page(page), "Holo TOTW")


class RecentCardSalesTest(unittest.TestCase):
    def test_recent_card_counts_only_its_hours(self):
        stats = fs.cap_sales_7d({"sales_per_hour": 38.8, "sales_7d": 6_518}, 14)
        self.assertEqual(stats["sales_7d"], 543)
        self.assertEqual(stats["sales_7d_h"], 14)
        # il punteggio usa lo stesso ritmo orario di prima
        self.assertAlmostEqual(fs.gain_score({"profit": 1_000, **stats}),
                               fs.gain_score({"profit": 1_000, "sales_7d": 6_518}), delta=50)

    def test_old_card_unchanged(self):
        for history in (200, 0, None):
            stats = fs.cap_sales_7d({"sales_per_hour": 38.8, "sales_7d": 6_518}, history)
            self.assertEqual(stats["sales_7d"], 6_518)
            self.assertNotIn("sales_7d_h", stats)


if __name__ == "__main__":
    unittest.main()
