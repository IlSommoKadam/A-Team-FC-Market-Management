"""Rimbalzo: calo sotto la mediana, vendita al pavimento, uno slot."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import futbin_scan as fs
from test_budget_and_proposals import close_store, fresh_store


class DipPlanTests(unittest.TestCase):
    def test_six_percent_does_not_pay_the_raw_price(self):
        raw = fs.round_down(50_000 * 0.94)
        self.assertLess(int(50_000 * 0.95) - raw, 1200)
        plan = fs.dip_plan(50_000, 50_000, 20, 0, dip_pct=6, min_profit=1200)
        self.assertTrue(plan["ok"])
        self.assertLess(plan["buy"], raw)  # si aspetta un prezzo più basso, che renda almeno 1200
        self.assertGreaterEqual(plan["profit"], 1200)

    def test_eight_percent_clears(self):
        plan = fs.dip_plan(50_000, 50_000, 20, 0, dip_pct=8, min_profit=1200)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["buy"], fs.round_down(50_000 * 0.92))
        self.assertGreaterEqual(plan["profit"], 1500)
        self.assertEqual(plan["sell"], 50_000)

    def test_extinct_and_trend_rejected(self):
        self.assertFalse(fs.dip_plan(200_000, 40_000, 30, 0)["ok"])
        self.assertFalse(fs.dip_plan(50_000, 50_000, 20, -11)["ok"])
        self.assertFalse(fs.dip_plan(50_000, 50_000, 2, 0)["ok"])

    def test_daily_history_and_holographic(self):
        self.assertEqual(fs.daily_span_h({}), 0)
        self.assertGreaterEqual(fs.daily_span_h({0: 1, 30 * 3_600_000: 1}), 24)
        self.assertTrue(fs.has_daily_history(30))
        self.assertFalse(fs.has_daily_history(3))
        self.assertTrue(fs.is_holographic("Holo TOTW"))
        self.assertFalse(fs.is_holographic("TOTW"))


class DipLaneTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.script["coins"] = 1_000_000
        # gli slot e il «segui» qui misurano la fascia all'8%, non il costo dello stop
        self.store.set_settings({"dip_enabled": True, "wl_calendar": False, "stop_loss_enabled": False})
        self.store.x("INSERT INTO players(id, name, rating, added_at, notes) VALUES(1,'A',80,?,'rimbalzo')",
                     (time.time(),))

    def tearDown(self):
        close_store(self.store)

    def _rule(self, pid=1, **extra):
        self.store.save_rule({**self.store.rule(pid), "enabled": 1, "dip": 1, "max_buy": 46_000,
                              "sell_price": 50_000, "min_profit": 1200, "max_holding": 1, **extra})

    def _prices(self, pid, prices):
        now = time.time()
        for i, p in enumerate(prices):
            self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(?,?,?,1)",
                         (pid, now - (len(prices) - i) * 60, p))

    def test_save_rule_keeps_dip(self):
        self._rule()
        self.store.save_rule({**self.store.rule(1), "max_buy": 45_000})
        self.assertEqual(self.store.rule(1)["dip"], 1)
        self.assertEqual(self.store.rule(1)["max_buy"], 45_000)

    def test_classic_save_stays_off_the_lane(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "dip": 0, "max_buy": 30_000,
                              "sell_price": 40_000, "min_profit": 3000})
        self._prices(1, [60_000] * 4)
        out = srv.monitor_targets(1)
        self.assertNotEqual(out["status"], "paused")
        self.assertEqual(self.store.rule(1)["dip"], 0)
        self.assertEqual(self.store.rule(1)["sell_price"], 40_000)  # il classico non alza

    def test_stop_lowers_the_buy_until_it_pays(self):
        """Con lo stop acceso l'8% sotto la mediana non basta: il massimo scende, e una carta
        ancora al prezzo dell'8% non entra negli slot."""
        self.store.set_settings({"stop_loss_enabled": True, "stop_loss_pct": 3})
        self._rule(max_buy=46_000, sell_price=50_000)
        srv._stamp_dip_anchor(1, 50_000)
        srv.monitor_targets(1)
        rule = self.store.rule(1)
        raw = fs.round_down(50_000 * 0.92)
        self.assertLess(rule["max_buy"], raw)
        self.assertGreater(rule["max_buy"], 0)
        self.assertGreaterEqual(srv.net_after_tax(rule["sell_price"]) - rule["max_buy"],
                                srv.stop_loss_cost(rule["max_buy"], 3))
        hot = {"ea_id": 9, "name": "Nel prezzo", "futbin_id": 9, "revision": "TOTW", "rating": 84,
               "sold_median": 50_000, "list_price": raw, "sales_per_hour": 20, "trend_7d_pct": 0,
               "daily_span_h": 48}
        self.assertEqual(srv.auto_follow_dip([hot]), [])
        deep = {**hot, "ea_id": 10, "name": "Piu fondo", "futbin_id": 10, "list_price": rule["max_buy"]}
        self.assertEqual(srv.auto_follow_dip([deep]), ["Piu fondo"])

    def test_disabled_lane_does_not_retarget(self):
        self._rule()
        self.store.set_settings({"dip_enabled": False})
        self._prices(1, [40_000] * 4)
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "paused")
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        self.assertEqual(self.store.rule(1)["sell_price"], 50_000)
        self.assertEqual(self.store.rule(1)["max_buy"], 46_000)
        self.assertFalse(srv.buy_signal(1))

    def test_sales_median_is_not_replaced_by_live_prices(self):
        self._rule(max_buy=30_000, sell_price=40_000)
        srv._stamp_dip_anchor(1, 55_000)
        out = srv.monitor_targets(1)
        rule = self.store.rule(1)
        self.assertEqual(rule["enabled"], 1)
        self.assertNotEqual(out["status"], "stopped")
        self.assertGreater(rule["max_buy"], 30_000)
        self.assertGreater(rule["sell_price"], 40_000)
        buy, sell = rule["max_buy"], rule["sell_price"]
        self._prices(1, [46_000] * 4)  # il vivo è già il calo: non deve chiederne un altro
        srv.monitor_targets(1)
        self.assertEqual(self.store.rule(1)["max_buy"], buy)
        self.assertEqual(self.store.rule(1)["sell_price"], sell)
        self.assertTrue(srv.buy_signal(1))

    def test_open_position_freezes_sell(self):
        self._rule()
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',1,46000,'item-1')",
                     (time.time(),))
        self._prices(1, [52_000, 50_000, 48_000, 45_000])
        out = srv.monitor_targets(1)
        self.assertEqual(self.store.rule(1)["sell_price"], 50_000)
        self.assertTrue(out["held"])
        self.store.site[1] = {"price": 45_000, "prices": {"futbin": 45_000}, "ts": time.time()}
        self.assertEqual(srv.check_sell_signal(1), [])

    def test_sells_at_frozen_floor_without_trail(self):
        self._rule()
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id, proposal_id) "
                     "VALUES(?,'buy',1,46000,'item-1',0)", (time.time(),))
        self.store.site[1] = {"price": 50_000, "prices": {"futbin": 50_000, "futgg": 50_000}, "ts": time.time()}
        ids = srv.check_sell_signal(1)
        self.assertEqual(len(ids), 1)
        prop = self.store.proposal(ids[0])
        self.assertEqual(prop["kind"], "sell")
        self.assertEqual(prop["price"], 46_000)
        self.assertGreaterEqual(prop["sell_price"], 50_000)
        self.assertFalse(self.store.q("SELECT 1 FROM sell_trail WHERE player_id=1", one=True))

    def test_falling_suppresses_buy_signal(self):
        self._rule()
        self._prices(1, [50_000, 48_000, 46_000, 44_000])
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "falling")
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        self.store.site[1] = {"price": 44_000, "prices": {"futbin": 44_000}, "ts": time.time()}
        self.assertFalse(srv.buy_signal(1))

    def test_second_open_position_rejected(self):
        self._rule()
        self.store.x("INSERT INTO players(id, name, rating, added_at, notes) VALUES(2,'B',80,?,'rimbalzo')",
                     (time.time(),))
        self._rule(pid=2)
        now = time.time()
        self.store.x("INSERT INTO proposals(kind, player_id, status, price, sell_price, created, expires) "
                     "VALUES('buy',1,'pending',46000,50000,?,?)", (now, now + 60))
        res = srv.handle_opportunity({"player_id": 2, "bin": 46_000, "trade_id": "t-2"})
        self.assertFalse(res["created"])
        self.assertIn("rimbalzo", res["reason"])

    def test_slots_replace_cold_card_and_keep_the_held_one(self):
        self.store.x("UPDATE players SET notes='Futbin #1 x · rimbalzo' WHERE id=1")
        self._rule(max_buy=40_000, sell_price=50_000)
        self.store.x("INSERT INTO players(id, name, rating, added_at, notes) VALUES(3,'Tenuta',80,?,'rimbalzo')",
                     (time.time(),))
        self._rule(pid=3)
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',3,46000,'item-3')",
                     (time.time(),))
        hot = {"ea_id": 9, "name": "Nel prezzo", "futbin_id": 9, "revision": "TOTW", "rating": 84,
               "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 20, "trend_7d_pct": 0,
               "daily_span_h": 48}
        added = srv.auto_follow_dip([hot])
        self.assertEqual(added, ["Nel prezzo"])
        self.assertFalse(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))
        self.assertTrue(self.store.q("SELECT 1 FROM players WHERE id=3", one=True))
        self.assertEqual(self.store.rule(9)["dip"], 1)
        self.assertIn("rimbalzo", self.store.q("SELECT notes FROM players WHERE id=9", one=True)["notes"])

    def test_classic_reject_without_ea_id_is_followed(self):
        row = {"ok": False, "ea_id": None, "name": "Scartata", "futbin_id": 42, "revision": "Rare",
               "rating": 82, "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 18,
               "trend_7d_pct": None}
        real = fs.player_details
        fs.player_details = lambda f, card, platform: {"ea_id": 77, "trend_7d_pct": -2, "daily_span_h": 48}
        try:
            added = srv.auto_follow_dip([row])
        finally:
            fs.player_details = real
        self.assertEqual(added, ["Scartata"])
        self.assertEqual(self.store.rule(77)["dip"], 1)
        self.assertEqual(self.store.rule(77)["max_buy"], fs.round_down(50_000 * 0.92))

    def test_holographic_and_new_card_are_not_followed(self):
        holo = {"ea_id": 8, "name": "Holo", "futbin_id": 8, "revision": "Holo TOTW", "rating": 84,
                "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 20, "trend_7d_pct": 0,
                "daily_span_h": 72}
        fresh = {"ea_id": 11, "name": "Nuova", "futbin_id": 11, "revision": "TOTW", "rating": 84,
                 "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 20, "trend_7d_pct": 0,
                 "daily_span_h": 2}
        self.assertEqual(srv.auto_follow_dip([holo, fresh]), [])
        self.assertFalse(self.store.q("SELECT 1 FROM players WHERE id=8", one=True))
        self.assertFalse(self.store.q("SELECT 1 FROM players WHERE id=11", one=True))

    def test_open_position_keeps_the_other_slots_armed(self):
        self.store.script["coins"] = 54_000  # riserva 20% → 43200, sotto un compra da 46000
        self.store.x("UPDATE players SET notes='Futbin #1 x · rimbalzo' WHERE id=1")
        self._rule()
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',1,46000,'item-1')",
                     (time.time(),))
        hot = {"ea_id": 9, "name": "Nel prezzo", "futbin_id": 9, "revision": "TOTW", "rating": 84,
               "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 20, "trend_7d_pct": 0,
               "daily_span_h": 48}
        added = srv.auto_follow_dip([hot])
        self.assertEqual(added, ["Nel prezzo"])
        self.assertTrue(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))
        self.store.site[9] = {"price": 46_000, "prices": {"futbin": 46_000}, "ts": time.time()}
        self.assertFalse(srv.buy_signal(9))  # lo slot resta, la ricerca EA no: la posizione è già aperta

    def test_empty_scan_and_failed_lookup_keep_slots(self):
        self.store.x("UPDATE players SET notes='Futbin #42 x · rimbalzo' WHERE id=1")
        self._rule()
        self.assertEqual(srv.auto_follow_dip([]), [])
        self.assertTrue(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))
        row = {"ok": False, "ea_id": None, "name": "Scartata", "futbin_id": 42, "revision": "Rare",
               "rating": 82, "sold_median": 50_000, "list_price": 46_000, "sales_per_hour": 18,
               "trend_7d_pct": 0}
        real = fs.player_details
        fs.player_details = lambda f, card, platform: (_ for _ in ()).throw(RuntimeError("futbin"))
        try:
            srv.auto_follow_dip([row])
        finally:
            fs.player_details = real
        self.assertTrue(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))


if __name__ == "__main__":
    unittest.main()
