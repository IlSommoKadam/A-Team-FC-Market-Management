"""Retention dello storico e preset automatico sicuro."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_budget_and_proposals import close_store, fresh_store
import fcmarket_server as srv


class HistoryRetentionTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()

    def tearDown(self):
        close_store(self.store)

    def test_prune_keeps_latest_local_price_and_recent_log(self):
        now = time.time()
        old = now - 20 * 86400
        self.store.x("INSERT INTO prices(player_id, ts, price) VALUES(?,?,?)", (1, old, 1000))
        self.store.x("INSERT INTO prices(player_id, ts, price) VALUES(?,?,?)", (1, now, 1100))
        self.store.x("INSERT INTO prices(player_id, ts, price) VALUES(?,?,?)", (2, old, 2000))
        self.store.x("INSERT INTO log(ts, level, msg) VALUES(?,?,?)", (old, "info", "vecchio"))
        self.store.x("INSERT INTO log(ts, level, msg) VALUES(?,?,?)", (now, "info", "recente"))
        st = self.store.settings()
        st.update(prices_retention_days=7, log_retention_days=7, hist_retention_days=7,
                  opplog_days=7, hist_max_cards=10)
        srv.prune_history(st, now)
        prices = self.store.q("SELECT player_id, price FROM prices ORDER BY player_id, ts")
        self.assertEqual([(r["player_id"], r["price"]) for r in prices], [(1, 1100), (2, 2000)])
        self.assertEqual([r["msg"] for r in self.store.q("SELECT msg FROM log")], ["recente"])

    def test_prune_limits_hist_cards_and_points(self):
        now = time.time()
        for fid, seen in ((10, now), (20, now - 1), (30, now - 2)):
            self.store.x("INSERT INTO hist_cards(futbin_id, last_seen, last_fetch) VALUES(?,?,?)",
                         (fid, seen, 0))
            self.store.x("INSERT INTO hist(futbin_id, ts, price) VALUES(?,?,?)",
                         (fid, int(now), 1000 + fid))
        st = self.store.settings()
        st.update(hist_max_cards=2, hist_retention_days=400, prices_retention_days=180,
                  log_retention_days=365, opplog_days=180)
        srv.prune_history(st, now)
        self.assertEqual([r["futbin_id"] for r in self.store.q(
            "SELECT futbin_id FROM hist_cards ORDER BY last_seen DESC")], [10, 20])
        self.assertEqual([r["futbin_id"] for r in self.store.q(
            "SELECT futbin_id FROM hist ORDER BY futbin_id")], [10, 20])

    def test_safe_preset_stops_real_trading(self):
        self.store.set_settings({"trading_enabled": True, "auto_buy": True, "auto_sell": True})
        self.store.set_settings(srv.SAFE_AUTO_SETTINGS)
        st = self.store.settings()
        self.assertFalse(st["trading_enabled"])
        self.assertFalse(st["auto_buy"])
        self.assertFalse(st["auto_sell"])
        self.assertTrue(st["sim_classic"])
        self.assertTrue(st["sim_cycle"])


if __name__ == "__main__":
    unittest.main()
