"""Calo atteso, monitoraggio target e simulazione, su un database temporaneo."""
import json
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
        pts = [(i * 3600, 10000 - i * 50) for i in range(13)]  # -50/ora su 10.000 circa, 12 ore
        self.assertLess(market_drift.trend_pct_day(pts), -10)
        self.assertIsNone(market_drift.trend_pct_day(pts[:2]))
        self.assertIsNone(market_drift.trend_pct_day(pts[:6]))  # 5 ore: troppo poche, e' rumore
        self.assertEqual(market_drift.expected_pct_day(-25, 2, NORMAL_TS), -10)  # tetto al calo misurato


class TargetSimTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        # target_refresh_h=0: i test storici non dipendono dalla rivalidazione percentili
        self.store.set_settings({"wl_calendar": False, "price_drift_pct_day": 2, "drift_hold_hours": 24,
                                 "target_refresh_h": 0})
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

    def test_open_position_does_not_walk_the_sell_down(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000,
                              "min_profit": 3000})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',1,45000,'item-1')",
                     (time.time(),))
        self._price(45000)
        srv.monitor_targets(1)
        self.assertEqual(self.store.rule(1)["sell_price"], 50000)

    def test_open_position_without_item_id_freezes_sell(self):
        """Buy appena eseguito senza item_id: auto_retarget non deve abbassare la vendita."""
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000,
                              "min_profit": 3000})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',1,45000,'')",
                     (time.time(),))
        self._price(40000)
        out = srv.monitor_targets(1)
        self.assertEqual(self.store.rule(1)["sell_price"], 50000)
        self.assertTrue(out.get("held"))
        # vendita di un'altra copia (item diverso) non chiude il buy anonimo
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'buy',1,40000,'other')",
                     (time.time(),))
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,'sold',1,40000,'other')",
                     (time.time(),))
        self.assertTrue(srv.holding_open(1))
        self._price(35000)
        self.assertEqual(srv.monitor_targets(1)["held"], True)
        self.assertEqual(self.store.rule(1)["sell_price"], 50000)
        # record_sold senza buy con quell'item_id aggancia il buy anonimo e chiude la posizione
        srv.record_sold("anon-1", 1, 42000)
        self.assertFalse(srv.holding_open(1))
        self.assertEqual(self.store.q("SELECT item_id FROM trades WHERE kind='buy' AND price=45000",
                                      one=True)["item_id"], "anon-1")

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
        self._price(54000)  # mediana +8%: sotto la soglia del 10%
        self.assertNotEqual(srv.monitor_targets(1)["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        for _ in range(5):  # la mediana degli ultimi prezzi, non un singolo BIN, deve passare il 10%
            self._price(56000)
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
        for _ in range(5):  # +10,7% sulla mediana dalla riattivazione
            self._price(62000)
        self.assertEqual(srv.monitor_targets(1)["status"], "stopped")

    def test_rise_stop_simulation_and_off(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "simulate": 1, "max_buy": 40000,
                              "sell_price": 50000, "min_profit": 3000})
        self._price(50000)
        srv.monitor_targets(1)
        self._price(60000)
        self.assertEqual(srv.monitor_targets(1)["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        self.assertEqual(self.store.rule(1)["simulate"], 1)  # la scelta della carta resta per la riattivazione
        self.store.set_settings({"rise_stop_pct": 0})
        self.store.save_rule({**self.store.rule(1), "enabled": 1})
        srv.monitor_targets(1)
        self._price(80000)
        self.assertNotEqual(srv.monitor_targets(1)["status"], "stopped")

    def test_unprofitable_goes_to_blocked(self):
        """Validazione fallita → Bloccata (regola off); il prune puo' toglierla dopo."""
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 9000, "sell_price": 10000,
                              "min_profit": 9000})
        self._price(10000)
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "unprofitable")
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        srv.monitor_targets(1)  # gia' bloccata: niente seconda notifica, stato resta
        self.assertEqual(self.store.target_state(1)["status"], "unprofitable")
        alerts = self.store.q("SELECT * FROM log WHERE level='alert' AND msg LIKE '%Bloccata%'")
        self.assertEqual(len(alerts), 1)

    def test_rise_stop_goes_through_bloccata(self):
        """Rialzo oltre rise_stop → stessa Bloccata del ribasso (enabled off + stato stopped)."""
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000,
                              "min_profit": 3000})
        self._price(50000)
        srv.monitor_targets(1)
        for _ in range(5):
            self._price(56000)
        out = srv.monitor_targets(1)
        self.assertEqual(out["status"], "stopped")
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        self.assertIn("Bloccata", self.store.q(
            "SELECT msg FROM log WHERE level='alert' ORDER BY id DESC LIMIT 1", one=True)["msg"])

    def test_refresh_revises_targets_within_settings(self):
        self.store.set_settings({"target_refresh_h": 12, "scan_buy_pct": 10, "scan_sell_pct": 75})
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 20000, "sell_price": 30000,
                              "min_profit": 1000})
        self.store.x("UPDATE players SET notes='Futbin #99 Gold' WHERE id=1")
        sold = [(time.time() - i * 3600, 10000 + (i % 5) * 500) for i in range(40)]
        # prezzi alti: buy/sell salgono rispetto a 20k/30k
        sold = [(time.time() - i * 3600, 40000 + i * 100) for i in range(40)]
        from datetime import datetime
        sold_dt = [(datetime.fromtimestamp(t), p) for t, p in sold]

        def fake_sales(f, card, ea_id):
            return sold_dt, "test"

        old = srv._week_sales
        old_details = srv.futbin_scan.player_details
        srv._week_sales = fake_sales
        srv.futbin_scan.player_details = lambda *_a, **_k: {
            "market_history_h": 48, "trend_12h_pct": 0,
        }
        try:
            # due: nessun refreshed_at
            self.assertTrue(srv.classic_refresh_due(1))
            res = srv.refresh_classic_targets(1)
            self.assertTrue(res["ok"], res)
            r = self.store.rule(1)
            self.assertEqual(r["enabled"], 1)
            self.assertGreater(r["sell_price"], 30000)
            self.assertTrue(srv.classic_plan_ready(1)[0])
        finally:
            srv._week_sales = old
            srv.futbin_scan.player_details = old_details

    def test_refresh_fail_blocks_card(self):
        self.store.set_settings({"target_refresh_h": 12})
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 20000, "sell_price": 30000,
                              "min_profit": 1000})
        # senza Futbin: rivalidazione strutturale fallisce → Bloccata
        res = srv.refresh_classic_targets(1)
        self.assertFalse(res["ok"])
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        ready, why = srv.classic_plan_ready(1)
        self.assertFalse(ready)
        self.assertIn("Bloccata", why)

    def test_refresh_network_error_keeps_due(self):
        """Errore rete: non avanza refreshed_at → ritento al prossimo ciclo, niente buy nel frattempo."""
        self.store.set_settings({"target_refresh_h": 12})
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 20000, "sell_price": 30000,
                              "min_profit": 1000})
        self.store.x("UPDATE players SET notes='Futbin #99 Gold' WHERE id=1")
        old_at = time.time() - 13 * 3600
        self.store.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(1,?,?)",
                     (json.dumps({"refreshed_at": old_at, "refresh_ok": True, "status": "ok"}), time.time()))

        def boom(*_a, **_k):
            raise TimeoutError("futbin down")

        old = srv._week_sales
        srv._week_sales = boom
        try:
            self.assertTrue(srv.classic_refresh_due(1))
            res = srv.refresh_classic_targets(1)
            self.assertFalse(res["ok"])
            self.assertEqual(self.store.rule(1)["enabled"], 1)  # non Bloccata
            prev = self.store.target_state(1)
            self.assertEqual(prev["refreshed_at"], old_at)
            self.assertFalse(prev["refresh_ok"])
            self.assertTrue(srv.classic_refresh_due(1))
            ready, why = srv.classic_plan_ready(1)
            self.assertFalse(ready)
            self.assertIn("rivalidazione", why)
        finally:
            srv._week_sales = old

    def test_simulation_buy_and_sell(self):
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "simulate": 1, "max_buy": 20000,
                              "sell_price": 30000, "min_profit": 1000})
        self._price(25000)  # mercato vivo: uscita realistica ancora sopra il minimo
        self.store.site[1] = {"price": 25000, "prices": {"futgg": 25000}, "ts": time.time()}
        res = srv.handle_opportunity({"player_id": 1, "bin": 19000, "trade_id": "t1"})
        self.assertTrue(res["simulated"], res)
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM proposals", one=True)["c"], 0)
        # max_holding 1: una seconda occasione non compra di nuovo
        self.assertFalse(srv.handle_opportunity({"player_id": 1, "bin": 19000, "trade_id": "t2"}).get("simulated"))
        srv.check_sim_sales(1, 25000)
        self.assertEqual(self.store.sim_open(1), 1)
        srv.check_sim_sales(1, 30000)  # al prezzo di vendita: non vende, segue il rialzo
        self.assertEqual(self.store.sim_open(1), 1)
        srv.check_sim_sales(1, 33000)  # nuovo massimo
        self.assertEqual(self.store.sim_open(1), 1)
        srv.check_sim_sales(1, 31500)  # -4,5% dal massimo: vende al prezzo del momento
        self.assertEqual(self.store.sim_open(1), 0)
        t = self.store.sim_trades()[0]
        self.assertEqual(t["status"], "sold")
        self.assertEqual(t["profit"], srv.net_after_tax(31500) - 19000)
        self.assertIsNone(self.store.q("SELECT 1 FROM sell_trail", one=True))
        alerts = self.store.q("SELECT msg FROM log WHERE level='alert' AND msg LIKE '%Simulazione%'")
        self.assertEqual(len(alerts), 2)

    def test_global_simulation_per_mode(self):
        rule = {**self.store.rule(1), "enabled": 1, "max_buy": 20000, "sell_price": 30000, "min_profit": 1000}
        self.store.save_rule(rule)
        self.assertEqual(self.store.rule(1)["simulate"], srv.AUTO_INHERIT)
        self.store.set_settings({"sim_cycle": True})  # solo il ciclo simulato: la regola classica compra davvero
        self.assertFalse(self.store.is_sim(self.store.rule(1)))
        self.assertTrue(self.store.is_sim({**self.store.rule(1), "cycle": 1}))
        self.store.set_settings({"sim_classic": True, "sim_cycle": False})
        self.assertTrue(self.store.is_sim(self.store.rule(1)))
        self.assertFalse(self.store.is_sim({**self.store.rule(1), "cycle": 1}))
        self.store.save_rule({**self.store.rule(1), "simulate": 0})  # la carta vince sul globale
        self.assertFalse(self.store.is_sim(self.store.rule(1)))
        self.store.save_rule({**self.store.rule(1), "simulate": srv.AUTO_INHERIT})
        self._price(25000)
        self.store.site[1] = {"price": 25000, "prices": {"futgg": 25000}, "ts": time.time()}
        res = srv.handle_opportunity({"player_id": 1, "bin": 19000, "trade_id": "g1"})
        self.assertTrue(res.get("simulated"), res)
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM proposals", one=True)["c"], 0)

    def test_old_clients_simulate_turns_rule_on(self):
        self.assertEqual(srv.rule_body({"simulate": 1}), {"simulate": 1, "enabled": 1})
        self.assertEqual(srv.rule_body({"simulate": 1, "enabled": 0}), {"simulate": 1, "enabled": 0})
        self.assertEqual(srv.rule_body({"simulate": 0}), {"simulate": 0})

    def test_follow_and_add_do_not_notify(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 100, "mine"))
        srv.handle_heartbeat({"sold": [{"item_id": "other", "player_id": 1, "price": 500}]})
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM log WHERE level='alert'", one=True)["c"], 0)
        srv.handle_heartbeat({"sold": [{"item_id": "mine", "player_id": 1, "price": 500}]})
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM log WHERE level='alert'", one=True)["c"], 1)


if __name__ == "__main__":
    unittest.main()
