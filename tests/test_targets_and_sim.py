"""Calo atteso, monitoraggio target e simulazione, su un database temporaneo."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import market_drift
from test_budget_and_proposals import close_store, fresh_store

# mercoledi' 15 ottobre 2025 ore 10 locali: fuori dalla finestra Weekend League
NORMAL_TS = time.mktime((2025, 10, 15, 10, 0, 0, 0, 0, -1))


class DriftTests(unittest.TestCase):
    def test_phases(self):
        self.assertEqual(market_drift.wl_phase(NORMAL_TS), "normal")
        thu = time.mktime((2025, 10, 16, 20, 0, 0, 0, 0, -1))
        mon = time.mktime((2025, 10, 20, 9, 0, 0, 0, 0, -1))
        self.assertEqual(market_drift.wl_phase(thu), "pre_wl")
        self.assertEqual(market_drift.wl_phase(mon), "post_wl")

    def test_expected(self):
        self.assertEqual(market_drift.expected_pct_day(None, 2, NORMAL_TS), -2)
        self.assertEqual(market_drift.expected_pct_day(-5, 2, NORMAL_TS), -5)   # calo peggiore: vale il dato
        self.assertEqual(market_drift.expected_pct_day(4, 2, NORMAL_TS), 1)     # rialzo dimezzato
        self.assertEqual(market_drift.expected_pct_day(None, 2, NORMAL_TS, calendar=False), -2)

    def test_trend(self):
        pts = [(i * 3600, 10000 - i * 100) for i in range(6)]  # -100/ora su 10.000 circa
        self.assertLess(market_drift.trend_pct_day(pts), -20)
        self.assertIsNone(market_drift.trend_pct_day(pts[:2]))


class TargetSimTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"wl_calendar": False, "price_drift_pct_day": 2, "drift_hold_hours": 24})
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',90,?)", (time.time(),))
        self.store.script["coins"] = 1_000_000

    def tearDown(self):
        close_store(self.store)

    def _price(self, p):
        self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(1,?,?,1)", (time.time(), p))

    def test_targets_follow_market_down(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000,
                              "min_profit": 3000})
        self._price(45000)
        out = srv.monitor_targets(1)
        r = self.store.rule(1)
        self.assertLess(r["sell_price"], 50000)
        self.assertLessEqual(r["max_buy"], srv.net_after_tax(r["sell_price"]) - 3000)
        self.assertEqual(out["status"], "ok")

    def test_targets_never_raised(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 30000, "sell_price": 40000,
                              "min_profit": 3000})
        self._price(60000)
        out = srv.monitor_targets(1)
        self.assertEqual(self.store.rule(1)["sell_price"], 40000)
        self.assertEqual(out["status"], "rising")

    def test_rise_stops_buying(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000,
                              "min_profit": 3000})
        self._price(50000)
        srv.monitor_targets(1)  # mercato di riferimento: 50.000
        self.store.x("INSERT INTO proposals(kind, player_id, status, price, created, expires) "
                     "VALUES('buy', 1, 'pending', 40000, ?, ?)", (time.time(), time.time() + 60))
        self._price(54000)  # +8%: sotto la soglia del 10%
        self.assertNotEqual(srv.monitor_targets(1)["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        self._price(56000)  # +12%: fase acquisto fermata
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        self.assertEqual(self.store.q("SELECT status FROM proposals", one=True)["status"], "rejected")
        self.assertEqual(len(self.store.q("SELECT * FROM log WHERE level='alert' AND msg LIKE '%fermata%'")), 1)
        self.assertEqual(self.store.target_state(1)["status"], "stopped")  # resta visibile a regola spenta
        srv.monitor_targets(1)
        self.assertEqual(self.store.target_state(1)["status"], "stopped")
        # riattivata a mano: il nuovo riferimento e' il prezzo di oggi, non si ferma subito
        self.store.save_rule({**self.store.rule(1), "enabled": 1})
        self.assertNotEqual(srv.monitor_targets(1)["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        self._price(62000)  # +10,7% dalla riattivazione: si ferma di nuovo
        self.assertEqual(srv.monitor_targets(1)["status"], "stopped")

    def test_rise_stop_simulation_and_off(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 0, "simulate": 1, "max_buy": 40000,
                              "sell_price": 50000, "min_profit": 3000})
        self._price(50000)
        srv.monitor_targets(1)
        self._price(60000)
        self.assertEqual(srv.monitor_targets(1)["status"], "stopped")
        self.assertEqual(self.store.rule(1)["simulate"], 0)
        self.store.set_settings({"rise_stop_pct": 0})
        self.store.save_rule({**self.store.rule(1), "simulate": 1})
        srv.monitor_targets(1)
        self._price(80000)
        self.assertNotEqual(srv.monitor_targets(1)["status"], "stopped")

    def test_unprofitable_alerts_once(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 9000, "sell_price": 10000,
                              "min_profit": 9000})
        self._price(10000)
        srv.monitor_targets(1)
        srv.monitor_targets(1)
        alerts = self.store.q("SELECT * FROM log WHERE level='alert' AND msg LIKE 'Target%'")
        self.assertEqual(len(alerts), 1)

    def test_simulation_buy_and_sell(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 0, "simulate": 1, "max_buy": 20000,
                              "sell_price": 30000, "min_profit": 1000})
        res = srv.handle_opportunity({"player_id": 1, "bin": 19000, "trade_id": "t1"})
        self.assertTrue(res["simulated"])
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM proposals", one=True)["c"], 0)
        # max_holding 1: una seconda occasione non compra di nuovo
        self.assertFalse(srv.handle_opportunity({"player_id": 1, "bin": 19000, "trade_id": "t2"}).get("simulated"))
        srv.check_sim_sales(1, 25000)
        self.assertEqual(self.store.sim_open(1), 1)
        srv.check_sim_sales(1, 30000)
        self.assertEqual(self.store.sim_open(1), 0)
        t = self.store.sim_trades()[0]
        self.assertEqual(t["status"], "sold")
        self.assertEqual(t["profit"], srv.net_after_tax(30000) - 19000)
        alerts = self.store.q("SELECT msg FROM log WHERE level='alert' AND msg LIKE '%Simulazione%'")
        self.assertEqual(len(alerts), 2)

    def test_follow_and_add_do_not_notify(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 100, "mine"))
        srv.handle_heartbeat({"sold": [{"item_id": "other", "player_id": 1, "price": 500}]})
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM log WHERE level='alert'", one=True)["c"], 0)
        srv.handle_heartbeat({"sold": [{"item_id": "mine", "player_id": 1, "price": 500}]})
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM log WHERE level='alert'", one=True)["c"], 1)


if __name__ == "__main__":
    unittest.main()
