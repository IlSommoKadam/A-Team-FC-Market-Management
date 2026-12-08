"""Filtro di stabilità condiviso prima degli acquisti."""
import os
import sys
import time
import unittest
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class MarketEntryGuardTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({
            "entry_min_history_h": 24,
            "entry_trend_window_h": 12,
            "entry_max_drop_pct": 2.0,
            "target_refresh_h": 0,
            "wl_calendar": False,
            "dip_enabled": True,
        })
        self.store.x(
            "INSERT INTO players(id, name, rating, added_at, notes) VALUES(1,'Test',90,?,'Futbin #99 Gold')",
            (time.time(),),
        )
        self.store.save_rule({
            **self.store.rule(1), "enabled": 1, "max_buy": 40_000,
            "sell_price": 50_000, "min_profit": 2_000,
        })
        self.store.script["coins"] = 1_000_000

    def tearDown(self):
        close_store(self.store)

    def _prices(self, values, step_h=1):
        now = time.time()
        for i, price in enumerate(values):
            ts = now - (len(values) - 1 - i) * step_h * 3600
            self.store.x(
                "INSERT INTO prices(player_id, ts, price, listings) VALUES(1,?,?,1)",
                (ts, price),
            )
        self.store.site[1] = {
            "price": values[-1], "prices": {"futgg": values[-1]}, "ts": now,
        }

    def test_recent_card_and_missing_trend_wait(self):
        self._prices([50_000] * 13)
        ok, reason, metrics = srv.market_entry_guard(1)
        self.assertFalse(ok)
        self.assertIn("storico", reason)
        self.assertLess(metrics["history_h"], 24)

        self.store.x("DELETE FROM prices")
        self._prices([50_000, 50_000], step_h=24)
        ok, reason, _ = srv.market_entry_guard(1)
        self.assertFalse(ok)
        self.assertIn("trend", reason)

    def test_fall_is_blocked_but_stable_and_growth_pass(self):
        self._prices([50_000 - i * 250 for i in range(25)])
        ok, reason, metrics = srv.market_entry_guard(1)
        self.assertFalse(ok)
        self.assertLess(metrics["trend_pct"], -2)
        self.assertIn("in calo", reason)

        self.store.x("DELETE FROM prices")
        self._prices([50_000 - i * 20 for i in range(25)])
        self.assertTrue(srv.market_entry_guard(1)[0])

        self.store.x("DELETE FROM prices")
        self._prices([48_000 + i * 100 for i in range(25)])
        self.assertTrue(srv.market_entry_guard(1)[0])

    def test_recovers_after_recent_stabilization(self):
        falling = [60_000 - i * 500 for i in range(13)]
        stable = [54_000] * 13
        self._prices(falling + stable)
        ok, reason, metrics = srv.market_entry_guard(1)
        self.assertTrue(ok, reason)
        self.assertGreaterEqual(metrics["history_h"], 24)
        self.assertGreaterEqual(metrics["trend_pct"], -2)

    def test_keep_is_exempt(self):
        rule = {**self.store.rule(1), "keep": 1}
        ok, _, metrics = srv.market_entry_guard(1, rule)
        self.assertTrue(ok)
        self.assertEqual(metrics["exempt"], "keep")

    def test_buy_signal_and_listing_are_blocked(self):
        self._prices([50_000 - i * 250 for i in range(25)])
        ok, reason, detail = srv.buy_signal_detail(1)
        self.assertFalse(ok)
        self.assertIn("stabilità", reason)
        self.assertIn("entry", detail)

        res = srv.handle_opportunity({"player_id": 1, "bin": 39_000, "trade_id": "falling"})
        self.assertFalse(res["created"])
        self.assertIn("stabilità", res["reason"])

    def test_cycle_and_dip_wait_without_disabling_rule(self):
        self._prices([50_000] * 13)
        for mode in ("cycle", "dip"):
            self.store.save_rule({**self.store.rule(1), "enabled": 1, mode: 1})
            out = srv.monitor_targets(1)
            self.assertEqual(out["status"], "waiting_market")
            self.assertEqual(self.store.rule(1)["enabled"], 1)
            self.store.save_rule({**self.store.rule(1), mode: 0})

    def test_rivalida_reports_waiting_not_failure(self):
        sold = [(datetime.fromtimestamp(time.time() - i * 3600), 50_000) for i in range(40)]
        old_sales = srv._week_sales
        old_details = srv.futbin_scan.player_details
        srv._week_sales = lambda *_a, **_k: (sold, "test")
        srv.futbin_scan.player_details = lambda *_a, **_k: {
            "market_history_h": 8, "trend_12h_pct": -5,
        }
        try:
            result = srv.validate_watchlist()
        finally:
            srv._week_sales = old_sales
            srv.futbin_scan.player_details = old_details
        self.assertEqual(result["waiting"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["details"][0]["outcome"], "waiting")
        self.assertEqual(self.store.rule(1)["enabled"], 1)


if __name__ == "__main__":
    unittest.main()
