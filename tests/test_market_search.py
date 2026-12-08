"""Ricerche Web App (allenatori, oggetti club, consumabili): filtri EA, acquisto alla prima inserzione <= massimo."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class MarketSearchTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"auto_buy": False, "sim_classic": False, "trading_enabled": True})
        self.store.script["coins"] = 1_000_000
        self.search = srv.save_search({"name": "Cacciatore oro", "item_type": "development", "keep_price": 1500,
                                       "ea_filters": {"category": "playStyle", "playStyle": "266", "level": "gold",
                                                      "nation": "27", "bogus": 1}})

    def tearDown(self):
        close_store(self.store)

    def _hit(self, price, trade_id="t1", def_id=5002006):
        return srv.handle_market_hit({"search_id": self.search["id"], "def_id": def_id, "name": "Cacciatore",
                                      "trade_id": trade_id, "bin": price, "expires_in": 3000})

    def test_filters_cleaned(self):
        s = self.search
        self.assertEqual((s["item_type"], s["mode"], s["keep_price"], s["active"]), ("development", "now", 1500, 0))
        self.assertEqual(s["ea_filters"], {"category": "playStyle", "playStyle": 266, "level": "gold"})
        staff = srv.save_search({"item_type": "staff", "keep_price": 900, "ea_filters": {"category": "kit"}})
        self.assertEqual(staff["ea_filters"], {"category": "manager"})

    def test_inactive_until_started(self):
        self.assertEqual(srv.market_searches_cfg(), [])
        self.assertFalse(self._hit(1000)["created"])
        self.assertTrue(srv.market_start(self.search)["ok"])
        cfg = srv.market_searches_cfg()
        self.assertEqual([(c["type"], c["max_buy"]) for c in cfg], [("development", 1500)])

    def test_buy_once_then_stop(self):
        srv.market_start(self.search)
        self.assertFalse(self._hit(1600)["created"])          # sopra il massimo
        res = self._hit(1400)
        self.assertTrue(res["created"], res)
        self.assertEqual(srv.market_searches_cfg(), [])        # proposta aperta: lo script non cerca piu'
        prop = self.store.proposal(res["proposal_id"])
        self.assertEqual((prop["name"], prop["sell_price"], prop["search_id"]), ("Cacciatore", 0, self.search["id"]))
        self.store.set_status(prop["id"], "approved")
        srv.handle_result({"proposal_id": prop["id"], "ok": True, "item_id": "999"})
        self.assertEqual(self.store.q("SELECT kind FROM trades WHERE item_id='999'", one=True)["kind"], "keep")
        self.assertEqual(self.store.search(self.search["id"])["active"], 0)
        self.assertEqual(srv.check_sell_signal(5002006), [])

    def test_failed_buy_keeps_searching(self):
        srv.market_start(self.search)
        prop = self.store.proposal(self._hit(1400)["proposal_id"])
        self.store.set_status(prop["id"], "approved")
        srv.handle_result({"proposal_id": prop["id"], "ok": False, "message": "comprato da altri"})
        self.assertEqual(len(srv.market_searches_cfg()), 1)

    def test_simulation_stops(self):
        self.store.set_settings({"sim_classic": True})
        srv.market_start(self.search)
        res = self._hit(1400)
        self.assertTrue(res["simulated"])
        self.assertEqual(self.store.search(self.search["id"])["active"], 0)

    def test_edit_keeps_active_unless_filters_change(self):
        srv.market_start(self.search)
        sid = self.search["id"]
        s = srv.save_search({"item_type": "development", "keep_price": 2000,
                             "ea_filters": {"category": "playStyle", "playStyle": 266, "level": "gold"}}, sid)
        self.assertEqual((s["active"], s["keep_price"]), (1, 2000))
        s = srv.save_search({"item_type": "development", "keep_price": 2000, "ea_filters": {"level": "silver"}}, sid)
        self.assertEqual(s["active"], 0)
        s = srv.save_search({"item_type": "player", "name": "Giocatori", "filters": {}}, sid)
        self.assertEqual((s["item_type"], s["ea_filters"]), ("player", {}))


if __name__ == "__main__":
    unittest.main()
