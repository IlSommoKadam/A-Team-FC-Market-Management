"""Ciclo settimanale (finestre, resa dallo storico, regole) e registro occasioni, su un database temporaneo."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import market_cycle
from test_budget_and_proposals import close_store, fresh_store

# mercoledi' 15 ottobre 2025 ore 10 locali
WED_10 = time.mktime((2025, 10, 15, 10, 0, 0, 0, 0, -1))
BUY = (2, 22, 10)   # mer 22:00 -> gio 08:00
SELL = (5, 10, 2)   # sab 10:00 -> 12:00


class WindowTests(unittest.TestCase):
    def test_windows(self):
        self.assertFalse(market_cycle.in_window(WED_10, *BUY))
        self.assertTrue(market_cycle.in_window(WED_10 + 12 * 3600, *BUY))      # mer 22:00
        self.assertTrue(market_cycle.in_window(WED_10 + 21 * 3600, *BUY))      # gio 07:00
        self.assertFalse(market_cycle.in_window(WED_10 + 22 * 3600, *BUY))     # gio 08:00
        self.assertAlmostEqual(market_cycle.hours_left(WED_10 + 21 * 3600, *BUY), 1)
        sun = time.mktime((2025, 10, 19, 23, 0, 0, 0, 0, -1))
        self.assertTrue(market_cycle.in_window(sun, 6, 22, 4))                 # dom 22 -> lun 2, a cavallo
        self.assertEqual(market_cycle.next_start(WED_10, 2, 22), WED_10 + 12 * 3600)
        self.assertEqual(market_cycle.window_label(*BUY), "mer 22:00 → gio 08:00")

    def test_groups(self):
        self.assertEqual(market_cycle.group_of("Base Heroes", "icon-hero"), "Heroes")
        self.assertEqual(market_cycle.group_of("Holo TOTW", "special"), "TOTW")
        self.assertEqual(market_cycle.group_of("Future Stars", "special"), "Promo")
        self.assertEqual(market_cycle.group_of("Normal", "base"), "Base")

    def test_weekly_returns_and_stability(self):
        # una settimana di prezzi orari: 40.000 mer notte-gio mattina, 46.000 sabato, 43.000 altrove
        start = WED_10 - 3 * 86400
        pts = []
        for h in range(8 * 24):
            t = start + h * 3600
            if market_cycle.in_window(t, *BUY):
                p = 40000
            elif market_cycle.in_window(t, *SELL):
                p = 46000
            else:
                p = 43000
            pts.append((t, p))
        ret = market_cycle.weekly_returns(pts, BUY, SELL)
        self.assertEqual(len(ret), 1)
        self.assertEqual(ret[0]["buy"], 40000)
        self.assertEqual(ret[0]["sell"], 46000)
        self.assertAlmostEqual(ret[0]["net_pct"], round((46000 * 0.95 - 40000) / 400, 2))
        self.assertAlmostEqual(market_cycle.gross_rise(ret), 15.0, places=1)
        self.assertEqual(market_cycle.summarize(ret)["wins"], 1)
        stable, age, _ = market_cycle.stability(pts)
        self.assertTrue(stable)
        self.assertGreaterEqual(age, 7)
        # promo appena uscita: due giorni di storico in forte calo
        promo = [(start + h * 3600, 100000 - h * 800) for h in range(48)]
        self.assertFalse(market_cycle.stability(promo)[0])


class CycleRuleTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',87,?)", (time.time(),))
        self.store.script["coins"] = 1_000_000
        self.store.set_settings({"cycle_rise_pct": 12, "cycle_min_profit": 1500})

    def tearDown(self):
        close_store(self.store)

    def _window(self, phase):
        """Mette adesso nella finestra di acquisto, di vendita o fuori."""
        lt = time.localtime()
        now = {"day": lt.tm_wday, "hour": lt.tm_hour}
        away = {"day": (lt.tm_wday + 3) % 7, "hour": lt.tm_hour}
        buy, sell = (now, away) if phase == "buy" else (away, now) if phase == "sell" else (away, {
            "day": (lt.tm_wday + 5) % 7, "hour": lt.tm_hour})
        self.store.set_settings({"cycle_buy_day": buy["day"], "cycle_buy_hour": buy["hour"], "cycle_buy_hours": 2,
                                 "cycle_sell_day": sell["day"], "cycle_sell_hour": sell["hour"], "cycle_sell_hours": 3})
        srv._cycle_cache["data"] = None

    def _price(self, p):
        self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(1,?,?,1)", (time.time(), p))

    def test_outside_window_no_buy(self):
        self._window("wait")
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "cycle": 1, "max_buy": 50000, "sell_price": 60000,
                              "min_profit": 1500})
        self._price(50000)
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "wait")
        self.assertEqual(self.store.rule(1)["max_buy"], 50000)  # fuori finestra i target non cambiano
        res = srv.handle_opportunity({"player_id": 1, "bin": 45000, "trade_id": "t1"})
        self.assertFalse(res["created"])
        self.assertIn("finestra", res["reason"])
        row = self.store.q("SELECT * FROM opp_log WHERE kind='listing'", one=True)
        self.assertEqual(row["ok"], 0)
        self.assertEqual(row["price"], 45000)

    def test_buy_window_sets_targets_and_sim_sells_in_window(self):
        self._window("buy")
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "simulate": 1, "cycle": 1})
        self._price(50000)
        out = srv.monitor_targets(1)
        r = self.store.rule(1)
        self.assertEqual(out["cycle_phase"], "buy")
        self.assertEqual(r["sell_price"], srv.round_price(50000 * 1.12))  # nessuno storico: rialzo impostato
        self.assertLessEqual(r["max_buy"], srv.net_after_tax(r["sell_price"]) - 1500)
        self.assertLessEqual(r["max_buy"], 50000)
        self.assertEqual(r["min_profit"], 1500)
        self.assertTrue(self.store.q("SELECT 1 FROM opp_log WHERE kind='cycle'", one=True))
        self.store.site[1] = {"price": 50000, "prices": {"futgg": 50000}, "ts": time.time()}
        res = srv.handle_opportunity({"player_id": 1, "bin": r["max_buy"], "trade_id": "t1"})
        self.assertTrue(res.get("simulated"), res)
        # prezzo al target ma fuori dalla finestra di vendita: resta in vendita
        self._window("wait")
        srv.check_sim_sales(1, r["sell_price"])
        self.assertEqual(self.store.sim_open(1), 1)
        self._window("sell")
        srv.check_sim_sales(1, r["sell_price"])  # al target: segue il rialzo
        self.assertEqual(self.store.sim_open(1), 1)
        srv.check_sim_sales(1, r["sell_price"] - 3000)  # sotto il minimo: aspetto rimbalzo (niente listino al floor)
        self.assertEqual(self.store.sim_open(1), 1)
        peak = r["sell_price"] + 4000
        srv.check_sim_sales(1, peak)  # nuovo massimo
        self.assertEqual(self.store.sim_open(1), 1)
        stop = max(r["sell_price"], int(peak * 0.97))
        pull = srv.round_price(stop - srv.price_step(stop))  # sotto lo stop, ancora al/sopra il minimo
        self.assertGreaterEqual(pull, r["sell_price"])
        srv.check_sim_sales(1, pull)
        self.assertEqual(self.store.sim_open(1), 0)
        self.assertEqual(self.store.sim_trades()[0]["sell_price"], pull)
        self.assertTrue(self.store.q("SELECT 1 FROM opp_log WHERE kind='sold'", one=True))

    def test_last_hour_takes_profit(self):
        self._window("sell")
        self.store.set_settings({"cycle_sell_hours": 1})  # siamo nell'ultima ora della finestra
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "simulate": 1, "cycle": 1, "sell_price": 60000})
        self.store.x("INSERT INTO sim_trades(player_id, trade_id, status, buy_ts, buy_price, sell_price) "
                     "VALUES(1,'x','listed',?,50000,60000)", (time.time(),))
        srv.check_sim_sales(1, 53000)  # sotto il target ma in utile anche con la tassa
        t = self.store.sim_trades()[0]
        self.assertEqual(t["status"], "sold")
        self.assertEqual(t["sell_price"], 53000)
        srv.check_sim_sales(1, 51000)  # niente da vendere: non deve fallire

    def test_scan_results_tracked_and_logged(self):
        srv.hist_track({"futbin_id": 21644, "slug": "campos", "name": "Campos", "revision": "Base Heroes",
                        "rating": 87, "category": "icon-hero"})
        srv.hist_track({"futbin_id": 21644, "slug": "x", "name": None})  # rivisto: non cancella i dati
        c = self.store.q("SELECT * FROM hist_cards", one=True)
        self.assertEqual((c["slug"], c["name"]), ("campos", "Campos"))
        srv.hist_track({"futbin_id": -5, "name": "solo EasySBC"})
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM hist_cards", one=True)["c"], 1)
        csv_text = srv.to_csv(srv.opp_rows(), srv.OPP_COLS)
        self.assertTrue(csv_text.startswith("date;id;ts;kind"))


if __name__ == "__main__":
    unittest.main()
