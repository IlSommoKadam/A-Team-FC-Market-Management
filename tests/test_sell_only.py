"""Solo vendita (carta della rosa): verifica nella Web App, vendita al massimo dal minimo, regola chiusa dopo."""
import json
import os
import sys
import time
import unittest
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class SellOnlyTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"site_prices": False, "sell_trail_pct": 3, "sell_max_wait_h": 48,
                                 "auto_sell": False, "wl_calendar": False, "cycle_enabled": False})
        srv._week_cache[777] = (time.time(), {"card": {"id": 2, "rating": 88, "image": "/api/card/2/image"},
                                              "ea_id": 2, "sell": {"start": 20000}})
        self.search = srv.save_search({"name": "Vendi", "filters": {}, "mode": "sell", "sell_price": 0,
                                       "repeat_min": 60,
                                       "player": {"futbin_id": 777, "slug": "x", "name": "Due", "revision": "Gold"}})

    def tearDown(self):
        close_store(self.store)

    def _price(self, p):
        self.store.site[2] = {"price": p, "prices": {"futgg": p}, "ts": time.time()}
        srv.record_price(2, p)

    def _follow(self):
        res = srv.sell_follow(self.search)
        self.assertTrue(res["ok"], res)
        return res

    def test_search_saved_and_rule(self):
        self.assertEqual((self.search["mode"], self.search["repeat_min"]), ("sell", 0))
        self.assertEqual(self._follow()["sell_price"], 20000)  # vuoto: minimo dalla valutazione
        r = self.store.rule(2)
        self.assertEqual((r["enabled"], r["sell_only"], r["max_buy"], r["sell_price"], r["keep"]), (1, 1, 0, 20000, 0))
        self.assertFalse(srv.buy_signal(2))
        self.assertEqual(srv.club_check_ids(), [2])
        self.assertEqual(srv.club_check_ids(), [])  # al massimo ogni CLUB_CHECK_EVERY_SEC

    def test_sell_after_keep_follows_global_auto_sell(self):
        # acquista ora spegne auto vendi per tenere la carta: rimessa in vendita dal club segue il globale
        self.store.save_rule({**self.store.rule(2), "player_id": 2, "enabled": 0, "keep": 1, "buy_now": 1,
                              "auto_sell": 0, "cycle": 0, "max_buy": 19000})
        self._follow()
        r = self.store.rule(2)
        self.assertEqual((r["auto_sell"], r["cycle"], r["buy_now"]), (srv.AUTO_INHERIT, srv.AUTO_INHERIT, 0))
        self.store.set_settings({"auto_sell": True})
        self.assertTrue(self.store.is_auto("sell", r))

    def test_sell_keeps_manual_auto_sell_off(self):
        # auto vendi spento a mano su un giocatore non "solo acquisto": la scelta resta
        self.store.save_rule({**self.store.rule(2), "player_id": 2, "enabled": 1, "auto_sell": 0})
        self._follow()
        self.assertEqual(self.store.rule(2)["auto_sell"], 0)

    def test_club_shows_squad_and_unassigned(self):
        # la rosa attiva e i non assegnati restano nella scheda Club: una riga per giocatore, la copia piu' vendibile
        self._price(20000)
        srv.handle_club({"squad_ok": True, "cards": [
            {"item_id": "1", "def_id": 2, "name": "Due", "tradable": True, "in_squad": True, "where": "club"},
            {"item_id": "5", "def_id": 2, "name": "Due", "tradable": True, "in_squad": False,
             "where": "non assegnati"},
            {"item_id": "7", "def_id": 2, "name": "Due", "tradable": False, "in_squad": False, "where": "club"},
        ]})
        cards = srv.club_snapshot()["cards"]
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]["item_id"], cards[0]["where"], cards[0]["n"]), ("5", "non assegnati", 3))
        srv.handle_club({"squad_ok": True, "cards": [
            {"item_id": "1", "def_id": 2, "name": "Due", "tradable": True, "in_squad": True}]})
        cards = srv.club_snapshot()["cards"]
        self.assertEqual((len(cards), cards[0]["in_squad"], cards[0]["tradable"]), (1, True, True))

    def test_club_marks_listed_on_transfer(self):
        # carta gia' in vendita sulla lista trasferimenti: segno listed + prezzo, preferisce la copia vendibile
        self._price(20000)
        srv.handle_club({"squad_ok": True, "cards": [
            {"item_id": "1", "def_id": 2, "name": "Due", "tradable": True, "in_squad": False, "where": "club"},
            {"item_id": "9", "def_id": 2, "name": "Due", "tradable": True, "in_squad": False,
             "where": "lista trasferimenti", "listed": True, "list_price": 18500},
        ]})
        cards = srv.club_snapshot()["cards"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["item_id"], "1")
        self.assertTrue(cards[0]["listed"])
        self.assertEqual(cards[0]["list_price"], 18500)
        self.assertEqual(cards[0]["n"], 2)

    def test_club_sell_skips_manual_search(self):
        # scheda Club → Avvia: watchlist senza creare una riga in Ricerca manuale
        before = len(self.store.searches())
        self._price(20000)
        self.store.x("INSERT OR REPLACE INTO club(id, ts, data) VALUES(1,?,?)",
                     (time.time(), json.dumps({"cards": [{"item_id": "1", "def_id": 2, "name": "Due",
                                                          "rating": 88, "tradable": True, "loan": False,
                                                          "in_squad": False}], "squad_ok": True})))
        out = srv.club_sell_many([2])
        self.assertTrue(out["ok"], out)
        for _ in range(50):
            if self.store.rule(2).get("sell_only"):
                break
            time.sleep(0.05)
        self.assertEqual(self.store.rule(2)["sell_only"], 1)
        self.assertEqual(self.store.rule(2)["sell_price"], 20000)
        self.assertEqual(len(self.store.searches()), before)

    def test_not_in_squad(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": []})
        self.assertEqual(self.store.rule(2)["enabled"], 0)
        self.assertIn("non e' nella tua rosa", self.store.target_state(2)["note"])

    def test_untradeable(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": [{"item_id": "9", "tradable": False, "where": "club"}]})
        self.assertEqual(self.store.rule(2)["enabled"], 0)
        self.assertIn("non e' trasferibile", self.store.target_state(2)["note"])

    def test_sell_fail_untradeable_stops_rule(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": [{"item_id": "55", "tradable": True, "where": "club"}]})
        self._price(25000)
        self._price(20000)
        prop = self.store.proposal(self.store.q(
            "SELECT id FROM proposals WHERE kind='sell' AND item_id='55'", one=True)["id"])
        self.store.set_status(prop["id"], "approved")
        srv.handle_result({"proposal_id": prop["id"], "ok": False,
                            "message": "carta non trasferibile (non scambiabile o in prestito)"})
        self.assertEqual(self.store.rule(2)["enabled"], 0)
        self.assertIn("non e' trasferibile", self.store.target_state(2)["note"])

    def test_kept_card_becomes_sellable(self):
        # comprata con Acquista ora / Solo acquisto (keep), poi messa in Solo vendita: la vende la solo vendita
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "keep", 2, 200, "55"))
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": [{"item_id": "55", "tradable": True, "where": "club"}]})
        self.assertEqual(srv.own_open_count(2), 1)
        self.assertEqual(srv.owned_copies(2), 1)  # la stessa carta, non due
        self.assertEqual(self.store.spent_today(), 200)
        self.assertEqual(len(srv._held_sell_items(2)), 1)

    def test_failed_search_retries(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": None})
        self.assertEqual(self.store.rule(2)["enabled"], 1)

    def test_trailing_sell_and_close(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": [{"item_id": "55", "tradable": True, "where": "club"}]})
        self.assertEqual(srv.own_open_count(2), 1)
        self.assertEqual(srv.club_check_ids(), [])
        self._price(18000)  # sotto il minimo: niente
        self.assertEqual(srv.check_sell_signal(2), [])
        self._price(21000)  # sopra: si segue il rialzo
        self.assertEqual(srv.check_sell_signal(2), [])
        self._price(23000)
        self.assertEqual(srv.check_sell_signal(2), [])
        self._price(22000)  # -4,3% dal massimo: record_price → check_sell_signal vende
        self.assertEqual(srv.check_sell_signal(2), [])  # proposta gia' aperta
        prop = self.store.proposal(self.store.q(
            "SELECT id FROM proposals WHERE kind='sell' AND item_id='55'", one=True)["id"])
        self.assertEqual((prop["item_id"], prop["sell_price"], prop["price"]), ("55", 22000, 0))
        self.assertIsNone(prop["expected_profit"])
        self.store.set_status(prop["id"], "approved")
        srv.handle_result({"proposal_id": prop["id"], "ok": True, "item_id": "55", "sell_price": 22000})
        srv.record_sold("55", 2, 22000)
        self.assertIsNone(self.store.q("SELECT 1 FROM players WHERE id=2", one=True))
        self.assertEqual(srv.own_open_count(2), 0)
        self.assertEqual(self.store.spent_today(), 0)

    def test_rule_off_stops_selling(self):
        self._follow()
        srv.handle_club_report({"player_id": 2, "items": [{"item_id": "55", "tradable": True}]})
        self.store.save_rule({**self.store.rule(2), "enabled": 0})
        self._price(25000)
        self._price(20000)
        self.assertEqual(srv.check_sell_signal(2), [])

    def _validate(self, start):
        orig = srv.player_price_week
        srv.player_price_week = lambda *a, **k: {"sell": {"start": start}, "keep": {"start": start},
                                                 "source": "vendite Futbin"}
        try:
            return srv.validate_watchlist()
        finally:
            srv.player_price_week = orig

    def test_validate_revalues_sell_only(self):
        self._follow()
        out = self._validate(24000)
        d = next(x for x in out["details"] if x["id"] == 2)
        self.assertEqual((d["mode"], d["outcome"], d["old_sell"], d["sell"]), ("sell", "changed", 20000, 24000))
        self.assertEqual(self.store.rule(2)["sell_price"], 24000)

    def test_validate_keeps_manual_and_trailing_price(self):
        srv.save_search({"sell_price": 30000}, self.search["id"])
        self.search = self.store.search(self.search["id"])
        self._follow()
        d = next(x for x in self._validate(24000)["details"] if x["id"] == 2)
        self.assertEqual((d["outcome"], d["sell"]), ("same", 30000))  # scelto a mano: invariato
        srv.save_search({"sell_price": 0}, self.search["id"])
        self.store.x("INSERT INTO sell_trail(key, player_id, floor, armed_ts, peak, peak_ts, last) "
                     "VALUES('own:55', 2, 30000, 0, 31000, 0, 31000)")
        d = next(x for x in self._validate(24000)["details"] if x["id"] == 2)
        self.assertEqual((d["outcome"], d["sell"]), ("same", 30000))  # rialzo gia' seguito: invariato

    def test_validate_revalues_keep(self):
        s = srv.save_search({"name": "Tieni", "filters": {}, "mode": "keep", "keep_price": 0,
                             "player": {"futbin_id": 778, "slug": "x", "name": "Tre", "ea_id": 3}})
        res = srv.keep_follow({**s, "keep_price": 15000})
        self.assertTrue(res["ok"])
        d = next(x for x in self._validate(13000)["details"] if x["id"] == res["player_id"])
        self.assertEqual((d["mode"], d["outcome"], d["old_buy"], d["buy"]), ("keep", "changed", 15000, 13000))

    def test_validate_keep_lowers_even_with_saved_price(self):
        # Add List salva keep_price: prima la rivalida lo trattava come "a mano" e non abbassava
        s = srv.save_search({"name": "Tieni", "filters": {}, "mode": "keep", "keep_price": 22000,
                             "player": {"futbin_id": 778, "slug": "x", "name": "Tre", "ea_id": 3}})
        pid = srv.keep_follow(s)["player_id"]
        self.store.x("INSERT INTO buy_trail(player_id, ceiling, armed_ts, low, low_ts, last, fired_ts) "
                     "VALUES(?, 22000, ?, 21000, ?, 21000, NULL)", (pid, time.time(), time.time()))
        d = next(x for x in self._validate(20000)["details"] if x["id"] == pid)
        self.assertEqual((d["mode"], d["outcome"], d["old_buy"], d["buy"]), ("keep", "changed", 22000, 20000))
        self.assertEqual(self.store.rule(pid)["max_buy"], 20000)
        self.assertEqual(self.store.search(s["id"])["keep_price"], 20000)

    def test_validate_keep_does_not_raise(self):
        s = srv.save_search({"name": "Tieni", "filters": {}, "mode": "keep", "keep_price": 18000,
                             "player": {"futbin_id": 778, "slug": "x", "name": "Tre", "ea_id": 3}})
        pid = srv.keep_follow(s)["player_id"]
        d = next(x for x in self._validate(22000)["details"] if x["id"] == pid)
        self.assertEqual((d["outcome"], d["buy"]), ("same", 18000))

    def test_sell_valuation(self):
        now = time.time()
        sold = [(datetime.fromtimestamp(now - i * 3600), 10000 + (i % 10) * 100) for i in range(40)]
        points = [(now - i * 3600, 10500) for i in range(40, 0, -1)]
        v = srv._sell_valuation(sold, "vendite Futbin", points, 10500, {"sell_target": 10750, "sales_per_hour": 4})
        self.assertEqual(v["start"], 10750)
        self.assertLessEqual(v["fair"], v["high"])
        self.assertGreater(v["share_pct"], 0)
        self.assertFalse(v["ok"])  # mercato sotto il minimo
        self.assertEqual(srv._sell_valuation(sold, "x", points, 10500, None)["start"], v["high"])


if __name__ == "__main__":
    unittest.main()
