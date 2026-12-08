"""Compravendita manuale (mode flip): acquisto come solo acquisto / acquista ora, poi parte la vendita scelta."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class FlipTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"site_prices": False, "buy_trail_pct": 3, "buy_max_wait_h": 24, "auto_buy": False,
                                 "wl_calendar": False, "trading_enabled": True, "sell_trail_pct": 3,
                                 "stop_loss_enabled": True, "stop_loss_pct": 10})
        self.store.script["coins"] = 1_000_000
        srv._week_cache[777] = (time.time(), {"card": {"id": 2, "rating": 88, "image": "/api/card/2/image"}})

    def tearDown(self):
        close_store(self.store)

    def _search(self, **kw):
        return srv.save_search({"name": "Flip", "filters": {}, "mode": "flip", "keep_price": 10000,
                                "player": {"futbin_id": 777, "slug": "x", "name": "Due", "revision": "Gold"}, **kw})

    def _price(self, p):
        self.store.site[2] = {"price": p, "prices": {"futgg": p}, "ts": time.time()}
        srv.record_price(2, p)

    def _buy(self, bin_=9900):
        res = srv.handle_opportunity({"player_id": 2, "bin": bin_, "trade_id": "t1"})
        self.assertTrue(res["created"], res)
        self.store.set_status(res["proposal_id"], "approved")
        srv.handle_result({"proposal_id": res["proposal_id"], "ok": True, "item_id": "555"})
        srv.flip_sell_start(2)  # in produzione gira in un thread: qui subito

    def test_saved_and_followed(self):
        s = self._search(flip_buy="now", flip_sell="value", sell_price=13000)
        self.assertEqual((s["mode"], s["flip_buy"], s["flip_sell"], s["repeat_min"]), ("flip", "now", "value", 0))
        self.assertTrue(srv.keep_follow(s)["ok"])
        r = self.store.rule(2)
        self.assertEqual((r["enabled"], r["keep"], r["buy_now"], r["max_buy"]), (1, 1, 1, 10000))
        plan = self.store.q("SELECT * FROM flip_plan WHERE player_id=2", one=True)
        self.assertEqual((plan["sell_mode"], plan["sell_price"]), ("value", 13000))
        # solo acquisto sullo stesso giocatore: il piano di vendita sparisce
        srv.keep_follow({**s, "mode": "keep"})
        self.assertIsNone(self.store.q("SELECT 1 FROM flip_plan WHERE player_id=2", one=True))

    def test_value_needs_price(self):
        self.assertFalse(srv.keep_follow(self._search(flip_sell="value"))["ok"])

    def test_buy_then_auto_sell(self):
        self.assertTrue(srv.keep_follow(self._search(flip_buy="now", flip_sell="trail", sell_price=11000))["ok"])
        self._price(9900)
        self._buy()
        self.assertEqual(self.store.rule(2)["enabled"], 0)
        self.assertIsNone(self.store.q("SELECT 1 FROM flip_plan WHERE player_id=2", one=True))
        at = self.store.q("SELECT price, mode FROM sell_at WHERE player_id=2", one=True)
        self.assertEqual((at["price"], at["mode"]), (11000, "trail"))
        self.assertEqual(self.store.q("SELECT kind FROM trades WHERE item_id='555'", one=True)["kind"], "own")
        self._price(11200)  # al minimo: segue il rialzo
        self._price(11800)
        self._price(11400)  # -3,4% dal massimo: vende
        p = self.store.q("SELECT * FROM proposals WHERE kind='sell'")
        self.assertEqual(len(p), 1)
        self.assertGreaterEqual(p[0]["sell_price"], 11000)

    def test_buy_then_sell_at_value(self):
        self.assertTrue(srv.keep_follow(self._search(flip_buy="now", flip_sell="value", sell_price=12000))["ok"])
        self._price(9900)
        self._buy()
        self.assertEqual(self.store.q("SELECT mode FROM sell_at WHERE player_id=2", one=True)["mode"], "manual")
        self._price(12100)  # siti al valore: in vendita
        self.assertEqual(len(self.store.q("SELECT * FROM proposals WHERE kind='sell'")), 1)

    def test_buy_then_sell_now(self):
        self.assertTrue(srv.keep_follow(self._search(flip_buy="now", flip_sell="now"))["ok"])
        self._price(9900)
        self._buy()
        p = self.store.q("SELECT * FROM proposals WHERE kind='sell'")
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["status"], "approved")

    def test_trailing_buy_note(self):
        self.assertTrue(srv.keep_follow(self._search(flip_sell="now"))["ok"])
        note = srv.monitor_targets(2, notify=False)["note"]
        self.assertTrue(note.startswith("compravendita"), note)
        self.assertIn("vendita subito al mercato", note)


if __name__ == "__main__":
    unittest.main()
