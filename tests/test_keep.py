"""Solo acquisto (carta da tenere): trailing al ribasso, niente vendita, regola chiusa dopo l'acquisto."""
import os
import sys
import time
import unittest
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class KeepTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"site_prices": False, "buy_trail_pct": 3, "buy_max_wait_h": 24,
                                 "auto_buy": False, "wl_calendar": False})
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',90,?)", (time.time(),))
        self.store.script["coins"] = 1_000_000
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "keep": 1, "max_buy": 10000, "sell_price": 0,
                              "simulate": 0})

    def tearDown(self):
        close_store(self.store)

    def _price(self, p):
        self.store.site[1] = {"price": p, "prices": {"futgg": p}, "ts": time.time()}
        srv.record_price(1, p)

    def _listing(self, bin_, tid):
        return srv.handle_opportunity({"player_id": 1, "bin": bin_, "trade_id": tid})

    def test_trailing_buy(self):
        self._price(12000)  # sopra il prezzo di partenza: niente
        self.assertIsNone(srv.buy_trail_state(1))
        self.assertFalse(srv.buy_signal(1))
        self._price(9500)   # sotto: si segue il ribasso, non si compra
        self._price(9000)
        self.assertEqual(srv.buy_trail_state(1)["low"], 9000)
        self.assertFalse(srv.buy_signal(1))
        self.assertFalse(self._listing(9000, "t1")["created"])
        self._price(9300)   # +3,3% dal minimo: ribasso finito
        self.assertTrue(srv.buy_signal(1))
        self.assertTrue(self._listing(9200, "t2")["created"])
        self.assertFalse(self._listing(10500, "t3")["created"])  # mai sopra il prezzo di partenza

    def test_trailing_rearms_on_new_low(self):
        self._price(9000)
        self._price(9300)   # via su un rimbalzo
        self.assertTrue(srv.buy_signal(1))
        self._price(8000)   # nuovo minimo senza acquisto: si segue di nuovo il ribasso
        self.assertFalse(srv.buy_signal(1))
        self.assertFalse(self._listing(8000, "t1")["created"])
        self._price(7000)
        self._price(7250)   # +3,6% dal nuovo minimo
        self.assertTrue(srv.buy_signal(1))
        self.assertTrue(self._listing(7200, "t2")["created"])

    def test_no_rearm_after_max_wait(self):
        self._price(9000)
        self.store.x("UPDATE buy_trail SET armed_ts=? WHERE player_id=1", (time.time() - 25 * 3600,))
        self._price(9000)   # attesa massima: via
        self.assertTrue(srv.buy_signal(1))
        self._price(8500)   # nuovo minimo, ma l'attesa e' finita: si compra comunque
        self.assertTrue(srv.buy_signal(1))

    def test_cap_near_market(self):
        self._price(7000)
        self._price(7400)   # via; tetto 7400 + 3% = 7600, non il max della regola
        self.assertFalse(self._listing(7700, "t1")["created"])
        self.assertTrue(self._listing(7600, "t2")["created"])

    def test_no_sell_and_rule_closed(self):
        self._price(9000)
        self._price(9300)
        res = self._listing(9200, "t1")
        prop = self.store.proposal(res["proposal_id"])
        self.assertEqual(prop["sell_price"], 0)
        self.store.set_status(prop["id"], "approved")
        srv.handle_result({"proposal_id": prop["id"], "ok": True, "item_id": "555"})
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        self.assertEqual(self.store.q("SELECT kind FROM trades WHERE item_id='555'", one=True)["kind"], "keep")
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertEqual(self.store.spent_today(), 9200)

    def test_keep_search(self):
        srv._week_cache[777] = (time.time(), {"card": {"id": 2, "rating": 88, "image": "/api/card/2/image"}})
        s = srv.save_search({"name": "Tieni", "filters": {}, "mode": "keep", "keep_price": 20000, "repeat_min": 60,
                             "player": {"futbin_id": 777, "slug": "x", "name": "Due", "revision": "Gold"}})
        self.assertEqual(s["player"]["ea_id"], 2)
        self.assertEqual(s["repeat_min"], 0)
        self.assertTrue(srv.keep_follow(s)["ok"])
        r = self.store.rule(2)
        self.assertEqual((r["enabled"], r["keep"], r["max_buy"], r["sell_price"]), (1, 1, 20000, 0))
        # modifica senza giocatore nel corpo: resta quello salvato
        s = srv.save_search({"name": "Tieni 2", "filters": {}}, s["id"])
        self.assertEqual((s["player"]["ea_id"], s["mode"], s["keep_price"]), (2, "keep", 20000))
        # cambio di modalita' dall'app (solo modalita' e prezzo): nome e filtri restano
        s = srv.save_search({"name": "Tieni 3", "filters": {"rating_min": 88}}, s["id"])
        s = srv.save_search({"mode": "now", "keep_price": 21000}, s["id"])
        self.assertEqual((s["name"], s["filters"], s["mode"], s["keep_price"]),
                         ("Tieni 3", {"rating_min": 88}, "now", 21000))

    def test_kept_card_stays_on_top(self):
        # dopo l'acquisto la regola si spegne, ma il giocatore resta in cima (non va in Bloccata)
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "keep", 1, 9200, "it1"))
        srv.keep_done(1)
        ex = next(p for p in self.store.players() if p["id"] == 1)["exec"]
        self.assertEqual(ex["group"], -1)
        self.assertTrue(ex["mine"] and ex["kept"])
        self.assertFalse(ex["held"])
        self.assertEqual(ex["kept_price"], 9200)
        # tolto a mano e riaggiunto: l'acquisto vecchio non conta piu'
        self.store.x("UPDATE players SET added_at=? WHERE id=1", (time.time() + 1,))
        ex = next(p for p in self.store.players() if p["id"] == 1)["exec"]
        self.assertNotEqual(ex["group"], -1)

    def test_auto_sell_kept_card(self):
        # "Vendi" -> "Vendita automatica" su una carta da tenere: minimo, segue il rialzo, vende quando finisce
        self.store.set_settings({"trading_enabled": True, "sell_trail_pct": 3, "stop_loss_enabled": True,
                                 "stop_loss_pct": 10})
        self.store.save_rule({**self.store.rule(1), "enabled": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "keep", 1, 9500, "k1"))
        code, res = srv.set_sell_at(1, 10000, "trail")
        self.assertEqual(code, 200, res)
        self.assertEqual(self.store.q("SELECT kind FROM trades WHERE item_id='k1'", one=True)["kind"], "own")
        sells = lambda: self.store.q("SELECT * FROM proposals WHERE kind='sell'")
        self._price(9800)   # sotto il minimo: aspetta
        self._price(10200)  # al minimo: segue il rialzo
        self._price(10600)
        self.assertEqual(sells(), [])
        self._price(10200)  # -3,8% dal massimo: vende, gia' approvata
        p = sells()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["status"], "approved")
        self.assertGreaterEqual(p[0]["sell_price"], 10000)

    def test_auto_sell_stop_loss(self):
        self.store.set_settings({"trading_enabled": True, "sell_trail_pct": 3, "stop_loss_enabled": True,
                                 "stop_loss_pct": 10})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "keep", 1, 10000, "k2"))
        self.assertEqual(srv.set_sell_at(1, 11000, "trail")[0], 200)
        self._price(8900)   # -11% sull'acquisto: stop loss
        p = self.store.q("SELECT * FROM proposals WHERE kind='sell'")
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["stop_loss"], 1)

    def test_keep_valuation(self):
        now = time.time()
        sold = [(datetime.fromtimestamp(now - i * 3600), 10000 + (i % 10) * 100) for i in range(40)]
        points = [(now - i * 3600, 10500) for i in range(40, 0, -1)]
        v = srv._keep_valuation(sold, "vendite Futbin", points, 10500)
        self.assertLessEqual(v["floor"], v["good"])
        self.assertLessEqual(v["good"], v["fair"])
        self.assertLessEqual(v["best"], v["floor"])
        self.assertGreaterEqual(v["best"], srv.round_price(v["week_min"]))
        self.assertEqual(v["start"], v["best"])

    def test_keep_rise_stop_blocks_without_prune(self):
        # mercato +10% dal mercato di avvio: Bloccata + notifica, non cancellata dalla pulizia
        self.store.set_settings({"rise_stop_pct": 10, "blocked_autoremove": True, "blocked_remove_pct": 5})
        self._price(10000)  # mercato di partenza = keep_base
        self.assertEqual(self.store.target_state(1)["keep_base"], 10000)
        self.assertEqual(self.store.rule(1)["enabled"], 1)
        self._price(11100)  # +11%: record_price → monitor_targets → Bloccata
        self.assertEqual(self.store.rule(1)["enabled"], 0)
        self.assertEqual(self.store.target_state(1)["status"], "stopped")
        self.assertEqual(srv.prune_blocked(), [])  # keep: mai tolta da Bloccata
        self.assertIsNotNone(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))

    def test_keep_purchase_in_history(self):
        # acquisti da tenere (Ricerca manuale, Solo acquisto, Acquista ora): visibili in Storico > Le mie carte
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "keep", 1, 9000, "k1"))
        cards = srv.card_positions()["cards"]
        self.assertEqual([(c["item_id"], c["status"], c["keep"]) for c in cards], [("k1", "held", True)])
        # venduta poi con Solo vendita: il costo pagato entra nel saldo
        self.store.x("UPDATE trades SET kind='own' WHERE item_id='k1'")
        srv.record_sold("k1", 1, 12000)
        self.assertEqual(srv.sales_pnl()["all"]["cost"], 9000)
        # e resta in Le mie carte come venduta, col profitto; le carte della rosa senza costo no
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time() - 60, "own", 1, 0, "r1"))
        cards = srv.card_positions()["cards"]
        self.assertEqual([(c["item_id"], c["status"], c["profit"]) for c in cards],
                         [("k1", "sold", srv.net_after_tax(12000) - 9000)])


if __name__ == "__main__":
    unittest.main()
