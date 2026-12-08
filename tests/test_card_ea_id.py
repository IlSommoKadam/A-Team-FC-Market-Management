"""ID della carta per le carte base prese da Futbin: la pagina da' l'ID del giocatore (Barcola 264652), la Web App
cerca per ID carta (50596300). Si corregge in aggiunta e si spostano i giocatori gia' seguiti con l'ID sbagliato."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import futbin_scan
from test_budget_and_proposals import close_store, fresh_store

BARCOLA = [{"ea_id": 67373516, "asset_id": 264652, "rating": 86, "rarity": "Star Performer"},
           {"ea_id": 50596300, "asset_id": 264652, "rating": 85, "rarity": "Rare"}]
WILSON = [{"ea_id": 50595660, "asset_id": 264012, "rating": 89, "rarity": "Team of the week"},
          {"ea_id": 264012, "asset_id": 264012, "rating": 88, "rarity": "Rare"}]
PAGE_BASE = '<img src="https://cdn.futbin.com/content/fifa27/img/players/264652.png">' \
            '<div class="playercard-27-rating">85</div>'
PAGE_SPECIAL = '<img src="https://cdn.futbin.com/content/fifa27/img/players/p67373516.png">'


class CardIdTests(unittest.TestCase):
    def setUp(self):
        futbin_scan._card_ids.clear()

    def test_base_card_resolved(self):
        with mock.patch.object(futbin_scan.futgg_prices, "search_by_name", return_value=BARCOLA):
            self.assertEqual(futbin_scan.card_ea_id(264652, "Bradley Barcola", 85, "Normal"), 50596300)
            self.assertEqual(futbin_scan.card_ea_id_from_page(PAGE_BASE, "Bradley Barcola", 85, "Normal"), 50596300)

    def test_valid_id_kept(self):
        with mock.patch.object(futbin_scan.futgg_prices, "search_by_name", return_value=WILSON):
            self.assertEqual(futbin_scan.card_ea_id(264012, "Sophia Wilson", 88, "Normal"), 264012)

    def test_special_page_no_lookup(self):
        with mock.patch.object(futbin_scan.futgg_prices, "search_by_name") as search:
            self.assertEqual(futbin_scan.card_ea_id_from_page(PAGE_SPECIAL, "Bradley Barcola", 86), 67373516)
            search.assert_not_called()

    def test_futgg_down_keeps_futbin_id(self):
        with mock.patch.object(futbin_scan.futgg_prices, "search_by_name", side_effect=RuntimeError("giu'")):
            self.assertEqual(futbin_scan.card_ea_id(264652, "Bradley Barcola", 85), 264652)


class FixWatchTests(unittest.TestCase):
    def setUp(self):
        futbin_scan._card_ids.clear()
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating, added_at, notes) VALUES(264652,'Bradley Barcola',85,?,?)",
                     (time.time(), "Futbin #21977 normal · solo acquisto"))
        self.store.save_rule({**self.store.rule(264652), "enabled": 1, "keep": 1, "max_buy": 12750})
        self.store.x("INSERT INTO buy_trail(player_id, ceiling, armed_ts, low, low_ts, last, fired_ts) "
                     "VALUES(264652, 12750, 1, 6200, 1, 6900, 2)")
        self.patch = mock.patch.object(futbin_scan.futgg_prices, "search_by_name", return_value=BARCOLA)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        close_store(self.store)

    def test_moved_to_card_id(self):
        with mock.patch.object(srv, "prefetch_card"):
            srv.fix_watch_ea_ids()
        self.assertIsNone(self.store.q("SELECT 1 FROM players WHERE id=264652", one=True))
        p = self.store.q("SELECT * FROM players WHERE id=50596300", one=True)
        self.assertEqual(p["name"], "Bradley Barcola")
        rule = self.store.rule(50596300)
        self.assertEqual((rule["enabled"], rule["keep"], rule["max_buy"]), (1, 1, 12750))
        self.assertEqual(srv.buy_trail_state(50596300)["low"], 6200)

    def test_with_trades_only_warns(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price) VALUES(?, 'buy', 264652, 12000)", (time.time(),))
        with mock.patch.object(srv, "prefetch_card"):
            srv.fix_watch_ea_ids()
        self.assertIsNotNone(self.store.q("SELECT 1 FROM players WHERE id=264652", one=True))
        self.assertIsNone(self.store.q("SELECT 1 FROM players WHERE id=50596300", one=True))


if __name__ == "__main__":
    unittest.main()
