"""Carte messe in vendita da qui e sparite dalla lista trasferimenti: si contano vendute."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_budget_and_proposals import close_store, fresh_store
import fcmarket_server as srv


class GoneSoldTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        srv.tg.notify_alert = lambda *a, **k: None
        now = time.time()
        self.store.x("INSERT INTO players(id, name, rating) VALUES(?,?,?)", (7, "Amanda", 83))
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (now - 3600, "buy", 7, 15250, "111"))
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (now - 3000, "list", 7, 21250, "111"))
        self.store.x("INSERT INTO proposals(kind, player_id, status, price, sell_price, item_id, created)"
                     " VALUES(?,?,?,?,?,?,?)", ("sell", 7, "done", 15250, 21250, "111", now - 3000))

    def tearDown(self):
        close_store(self.store)

    def test_open_items_then_gone(self):
        self.assertEqual(srv.open_listed_items(), {"111": 7})
        self.assertEqual(srv.handle_heartbeat({"in_club": ["111"]})["open_players"], {"111": 7})
        self.assertIsNone(self.store.proposals("p.kind='sell'")[0]["sold_price"])
        out = srv.handle_heartbeat({"gone": ["111", "999"]})
        self.assertEqual(out["open_items"], [])
        sold = self.store.q("SELECT * FROM trades WHERE kind='sold'")
        self.assertEqual([(s["item_id"], s["price"], s["player_id"]) for s in sold], [("111", 21250, 7)])
        self.assertEqual(self.store.proposals("p.kind='sell'")[0]["sold_price"], 21250)
        pnl = srv.sales_pnl()["all"]
        self.assertEqual(pnl["n"], 1)
        self.assertEqual(pnl["profit"], srv.net_after_tax(21250) - 15250)

    def test_sold_once(self):
        srv.handle_heartbeat({"sold": [{"item_id": "111", "player_id": 7, "price": 21000}]})
        srv.handle_heartbeat({"gone": ["111"]})
        sold = self.store.q("SELECT price FROM trades WHERE kind='sold'")
        self.assertEqual([s["price"] for s in sold], [21000])

    def test_listing_older_than_seven_days_stays_open(self):
        self.store.x("UPDATE trades SET ts=? WHERE kind='list' AND item_id='111'",
                     (time.time() - 30 * 86400,))
        self.assertEqual(srv.open_listed_items(), {"111": 7})

    def test_keep_item_id_remap_then_sold(self):
        # acquisto "da tenere" con un item_id: se in lista trasferimenti compare con un altro id,
        # la posizione deve seguire altrimenti Le mie carte resta "nel club" e la vendita e' unmatched
        self.store.x("DELETE FROM trades")
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time() - 3600, "keep", 7, 9000, "old-keep"))
        srv.handle_heartbeat({"listed": [
            {"item_id": "new-keep", "player_id": 7, "price": 11000, "expires": 3600}]})
        keep = self.store.q("SELECT item_id FROM trades WHERE kind='keep'", one=True)
        self.assertEqual(keep["item_id"], "new-keep")
        srv.handle_heartbeat({"gone": ["new-keep"]})
        cards = srv.card_positions()["cards"]
        self.assertEqual([(c["item_id"], c["status"], c["profit"]) for c in cards],
                         [("new-keep", "sold", srv.net_after_tax(11000) - 9000)])
        self.assertEqual(srv.sales_pnl()["today"]["n"], 1)
        self.assertEqual(srv.sales_pnl()["today"]["cost"], 9000)

    def test_recent_sale_sorts_first(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time() - 10, "buy", 7, 5000, "fresh-held"))
        srv.handle_heartbeat({"sold": [{"item_id": "111", "player_id": 7, "price": 21000}]})
        cards = srv.card_positions()["cards"]
        self.assertEqual(cards[0]["item_id"], "111")
        self.assertEqual(cards[0]["status"], "sold")


if __name__ == "__main__":
    unittest.main()
