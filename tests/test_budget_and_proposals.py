"""Budget e cancelli delle proposte, su un database temporaneo."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv


def fresh_store():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    store = srv.Store(path)
    srv.S = store
    # I test storici isolano i rispettivi gate. I test dedicati alla stabilità
    # riattivano esplicitamente il filtro con la soglia di produzione.
    store.x("INSERT OR REPLACE INTO settings(key, value) VALUES('entry_min_history_h', '0')")
    return store


def close_store(store):
    path = store.db.execute("PRAGMA database_list").fetchone()[2]
    store.db.close()
    try:
        os.remove(path)
    except OSError:
        pass


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()

    def tearDown(self):
        close_store(self.store)

    def _buy(self, status, price, kind="buy"):
        self.store.x(
            "INSERT INTO proposals(kind, player_id, status, price, created) VALUES(?,?,?,?,?)",
            (kind, 1, status, price, time.time()),
        )

    def test_unknown_coins(self):
        out = self.store.budget()
        self.assertIsNone(out["available"])
        self.assertIsNone(out["reserve"])

    def test_reserve_and_committed_buys(self):
        self.store.script["coins"] = 100000
        out = self.store.budget()
        self.assertEqual(out["reserve"], 20000)
        self.assertEqual(out["available"], 80000)

        self._buy("pending", 15000)
        self.assertEqual(self.store.budget()["available"], 65000)
        self._buy("approved", 5000)
        self._buy("executing", 5000)
        self.assertEqual(self.store.budget()["available"], 55000)

        for status in ("rejected", "done", "failed", "expired"):
            self._buy(status, 40000)
        self._buy("pending", 40000, kind="sell")
        self.assertEqual(self.store.budget()["available"], 55000)

    def test_available_does_not_go_negative(self):
        self.store.script["coins"] = 100000
        self.store.set_settings({"reserve_pct": 0})
        self._buy("pending", 150000)
        self.assertEqual(self.store.budget()["available"], 0)


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x(
            "INSERT INTO players(id, name, rating, added_at) VALUES(?,?,?,?)",
            (1, "Prova", 80, time.time()),
        )
        self._rule()
        self.store.script["coins"] = 100000
        # mercato vivo fresco: il gate rifiuta acquisti ciechi o gia' in perdita sul vivo
        self._live(15000)
        # piano classico fresco (niente attesa rivalidazione percentili nei test opportunità)
        self.store.set_settings({"target_refresh_h": 0})

    def tearDown(self):
        close_store(self.store)

    def _rule(self, **extra):
        rule = {
            "player_id": 1, "enabled": 1, "max_buy": 20000, "sell_price": 30000,
            "min_profit": 1000, "max_holding": 1, "list_duration": 3600,
            "auto_buy": srv.AUTO_INHERIT, "auto_sell": srv.AUTO_INHERIT,
        }
        rule.update(extra)
        self.store.save_rule(rule)

    def _live(self, price, pid=1, age=0):
        ts = time.time() - age
        self.store.site[pid] = {"price": price, "prices": {"futgg": price}, "ts": ts}
        self.store.x("DELETE FROM prices WHERE player_id=?", (pid,))
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(?,?,?,?,?)",
                     (pid, ts, price, 0, "siti"))

    def _opp(self, trade_id="t1", bin_=10000, player_id=1):
        return srv.handle_opportunity({"player_id": player_id, "bin": bin_, "trade_id": trade_id})

    def test_rejections(self):
        self.assertEqual(self._opp(player_id=99)["reason"], "giocatore non in watchlist")

        self._rule(enabled=0)
        self.assertEqual(self._opp()["reason"], "regola disattivata")

        self._rule(max_buy=5000)
        self.assertEqual(self._opp()["reason"], "sopra max_buy")

        self._rule()
        self.store.set_settings({"max_coins_per_buy": 8000})
        self.assertEqual(self._opp()["reason"], "sopra max_coins_per_buy")
        self.store.set_settings({"max_buy_linked": True})  # collegato al max totale: la cifra non conta
        self.assertEqual(srv.max_single(self.store.settings()), 0)
        self.assertEqual(self.store.budget()["max_single"], 0)
        self.store.set_settings({"max_buy_linked": False})
        self.assertEqual(srv.max_single(self.store.settings()), 8000)

        self.store.set_settings({"max_coins_per_buy": 50000, "daily_spend_limit": 200000})
        self.store.x(
            "INSERT INTO trades(ts, kind, player_id, price) VALUES(?,?,?,?)",
            (time.time(), "buy", 1, 195000),
        )
        self.assertEqual(self._opp()["reason"], "limite spesa giornaliero")
        self.store.x("DELETE FROM trades")

        self.store.holdings[1] = 1
        self.assertEqual(self._opp()["reason"], "posizione aperta: aspetta la vendita")
        self.store.holdings[1] = 0

        self.store.script["coins"] = 5000
        self.assertEqual(self._opp()["reason"], "crediti insufficienti")

        self.store.script["coins"] = 100000
        self._rule(max_buy=90000)
        self.store.set_settings({"max_coins_per_buy": 100000})
        self.assertIn("oltre il budget", self._opp(bin_=85000)["reason"])

        self._rule()
        self.store.set_settings({"max_coins_per_buy": 50000})
        first = self._opp(trade_id="dup")
        self.assertTrue(first["created"])
        self.assertEqual(self._opp(trade_id="dup")["reason"], "gia' proposta")
        self.assertEqual(self._opp(trade_id="other")["reason"], "proposta gia' in corso per il giocatore")

    def test_unknown_sell_and_low_profit(self):
        # senza prezzi: sell_price 0 non puo' inventare una vendita automatica
        self.store.site.clear()
        self.store.x("DELETE FROM prices")
        self._rule(sell_price=0)
        self.assertEqual(self._opp()["reason"], "prezzo di vendita sconosciuto")

        self._live(15000)
        self._rule(sell_price=11000, min_profit=1000)
        reason = self._opp()["reason"]
        self.assertTrue(reason.startswith("profitto "), reason)

    def test_pending_when_auto_off(self):
        out = self._opp(trade_id="t-pending")
        self.assertTrue(out["created"])
        prop = self.store.proposal(out["proposal_id"])
        self.assertEqual(prop["status"], "pending")

    def test_trading_stop(self):
        # stop generale: la proposta in attesa si annulla, niente nuove (neanche simulate), niente approvazioni
        self.store.set_settings({"target_refresh_h": 0})
        pending = self._opp(trade_id="t-stop1")["proposal_id"]
        self.store.set_settings({"trading_enabled": False})
        self.assertEqual(self.store.proposal(pending)["status"], "rejected")
        self.assertEqual(self._opp(trade_id="t-stop2")["reason"], "compravendita fermata")
        self._rule(simulate=1)
        self.assertEqual(self._opp(trade_id="t-stop3")["reason"], "compravendita fermata")
        self.assertEqual(srv.decide(pending, "approve")[0], 409)
        self.assertEqual(srv.sell_now(1)[0], 409)
        self.store.set_settings({"trading_enabled": True})
        self._rule()
        self.assertTrue(self._opp(trade_id="t-stop4")["created"])

    def test_approved_when_rule_auto_buy(self):
        # store nuovo: un acquisto gia' in corso bloccherebbe il ramo auto
        close_store(self.store)
        self.store = fresh_store()
        self.store.x(
            "INSERT INTO players(id, name, rating, added_at) VALUES(?,?,?,?)",
            (1, "Prova", 80, time.time()),
        )
        self._rule(auto_buy=1)
        self.store.script["coins"] = 100000
        self.store.set_settings({"target_refresh_h": 0})
        self._live(15000)
        out = self._opp(trade_id="t-auto")
        self.assertTrue(out["created"], out)
        prop = self.store.proposal(out["proposal_id"])
        self.assertEqual(prop["status"], "approved")

    def test_live_gate_rejects_stop_zone_and_unrealistic_exit(self):
        self.store.set_settings({"stop_loss_pct": 5, "site_prices": False})
        # BIN gia' in zona stop rispetto al vivo (come check_sell_signal: M <= bin*(1-pct))
        self._live(9000)
        out = self._opp(trade_id="t-stop", bin_=10000)
        self.assertFalse(out.get("created"))
        self.assertIn("stop loss", out["reason"])
        # mercato vivo sotto la vendita regola: uscita realistica non copre il minimo
        self._rule(sell_price=20000, min_profit=4000, max_buy=20000)
        self._live(12000)
        out = self._opp(trade_id="t-exit", bin_=10000)
        self.assertFalse(out.get("created"))
        self.assertIn("mercato vivo", out["reason"])
        # prezzo troppo vecchio e niente refresh: rifiuta
        self._live(15000, age=900)
        out = self._opp(trade_id="t-stale", bin_=10000)
        self.assertFalse(out.get("created"))
        self.assertEqual(out["reason"], "prezzo non fresco per acquisto")

    def test_stop_cost_blocks_thin_profit(self):
        """Il guadagno verso l'uscita deve coprire la perdita dello stop al prezzo di ripartenza."""
        self.store.set_settings({"stop_loss_pct": 7.5, "site_prices": False, "stop_loss_enabled": True})
        self._rule(sell_price=30000, min_profit=1000, max_buy=30000)
        self._live(30000)
        # netto 3500, stop circa 3625: passa il minimo della regola e non lo stop
        out = self._opp(trade_id="t-thin", bin_=25000)
        self.assertFalse(out.get("created"))
        self.assertIn("non copre la perdita dello stop", out["reason"])
        out = self._opp(trade_id="t-thick", bin_=20000)
        self.assertTrue(out.get("created"), out)

    def test_dip_stop_cost_uses_rule_sell_not_live_market(self):
        """Shaw: rimbalzo a 35000 verso 38250, profitto 1337, stop al 3%. Il vivo è il calo, non l'uscita."""
        self.store.set_settings({"stop_loss_pct": 3, "stop_loss_enabled": True, "site_prices": False,
                                 "dip_enabled": True})
        self._rule(dip=1, max_buy=35000, sell_price=38250, min_profit=1200)
        self._live(35000)
        out = self._opp(trade_id="t-shaw", bin_=35000)
        self.assertFalse(out.get("created"))
        self.assertIn("non copre la perdita dello stop", out["reason"])
        cost = srv.stop_loss_cost(35000, 3)
        self.assertGreater(cost, 1337)
        # stesso conto del buco: il 5% di 45000 riparte a 41500
        self.assertEqual(srv.stop_resume_price(45000, 5), 41500)
        buy = srv.max_buy_covering_stop(38250, 3, 1200, 35000)
        self.assertLess(buy, 35000)
        self.assertGreaterEqual(srv.net_after_tax(38250) - buy, srv.stop_loss_cost(buy, 3))
        self._rule(dip=1, max_buy=buy, sell_price=38250, min_profit=1200)
        self._live(buy)
        out = self._opp(trade_id="t-shaw-ok", bin_=buy)
        self.assertTrue(out.get("created"), out)

    def test_cycle_skips_live_exit_profit_but_keeps_stop_zone(self):
        self.store.set_settings({"cycle_enabled": True, "stop_loss_pct": 5, "site_prices": False,
                                 "cycle_buy_day": time.localtime().tm_wday,
                                 "cycle_buy_hour": 0, "cycle_buy_hours": 24})
        self._rule(cycle=1, sell_price=20000, min_profit=1000, max_buy=20000)
        # vendita sopra il vivo: in classico fallirebbe, in ciclo passa
        self._live(12000)
        out = self._opp(trade_id="t-cycle-ok", bin_=10000)
        self.assertTrue(out.get("created"), out)
        self.store.set_status(out["proposal_id"], "rejected", "test")
        # ma se gia' in stop, anche il ciclo rifiuta
        self._live(9000)
        out = self._opp(trade_id="t-cycle-stop", bin_=10000)
        self.assertFalse(out.get("created"))
        self.assertIn("stop loss", out["reason"])

    def test_no_rebuy_while_same_player_still_listed(self):
        """Carta comprata e ancora in vendita: non se ne compra un'altra anche se l'heartbeat
        ha azzerato holdings. Dopo la vendita esce dalla watchlist (solo una nuova ricerca reinserisce)."""
        self.store.set_settings({"max_coins_per_buy": 50000, "site_prices": False})
        self._live(15000)  # snipe a 10k sotto il vivo: il gate live deve passare
        self.assertTrue(srv.buy_signal(1))
        first = self._opp(trade_id="t-buy", bin_=10000)
        self.assertTrue(first["created"], first)
        self.store.set_status(first["proposal_id"], "executing")
        srv.handle_result({"proposal_id": first["proposal_id"], "ok": True, "item_id": "item-1"})
        self.store.x(
            "INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
            (time.time(), "list", 1, 30000, "item-1"),
        )
        self.store.holdings[1] = 0
        again = self._opp(trade_id="t-again")
        self.assertFalse(again.get("created"))
        self.assertEqual(again["reason"], "posizione aperta: aspetta la vendita")
        self.assertFalse(srv.buy_signal(1))
        self.assertEqual(srv.buy_signal_detail(1)[1], "posizione aperta: aspetta la vendita")
        self.assertEqual(self.store.rule(1)["enabled"], 1)  # niente pausa della regola
        srv.record_sold("item-1", 1, 30000)
        self.assertIsNone(self.store.q("SELECT 1 FROM players WHERE id=1", one=True))
        self.assertIsNone(self.store.q("SELECT 1 FROM rules WHERE player_id=1", one=True))
        self.assertFalse(srv.buy_signal(1))
        notes = self.store.q("SELECT msg FROM log WHERE msg LIKE '%Tolto dalla watchlist dopo vendita%'")
        self.assertTrue(notes)

    def test_heartbeat_holdings_keep_open_trades(self):
        """Heartbeat con holdings vuoti non dimentica le carte ancora aperte (es. doppione in club)."""
        self.store.x(
            "INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
            (time.time(), "buy", 1, 10000, "club-1"),
        )
        self.store.holdings[1] = 1
        srv.handle_heartbeat({"holdings": {}})
        self.assertEqual(self.store.holdings.get(1), 1)
        self.assertTrue(srv.at_max_holding(1, self.store.rule(1)))
        srv.record_sold("club-1", 1, 12000)
        srv.handle_heartbeat({"holdings": {}})
        self.assertEqual(self.store.holdings.get(1, 0), 0)
        self.assertFalse(srv.at_max_holding(1, self.store.rule(1)))

    def test_result_is_idempotent(self):
        first = self._opp(trade_id="t-idempotent", bin_=10000)
        pid = first["proposal_id"]
        self.store.set_status(pid, "executing")
        one = srv.handle_result({"proposal_id": pid, "ok": True, "item_id": "item-idem"})
        two = srv.handle_result({"proposal_id": pid, "ok": True, "item_id": "item-idem"})
        self.assertTrue(one["ok"])
        self.assertTrue(two["duplicate"])
        self.assertEqual(self.store.q("SELECT COUNT(*) c FROM trades WHERE proposal_id=?", (pid,), one=True)["c"], 1)
        self.assertEqual(self.store.holdings[1], 1)

    def test_executing_timeout_releases_budget_and_accepts_late_result(self):
        first = self._opp(trade_id="t-timeout", bin_=10000)
        pid = first["proposal_id"]
        self.store.set_status(pid, "executing")
        self.store.x("UPDATE proposals SET updated=? WHERE id=?", (time.time() - 700, pid))
        self.assertEqual(self.store.budget()["committed"], 10000)
        out = self.store.expire_proposals()
        self.assertEqual(out["uncertain"], 1)
        self.assertEqual(self.store.proposal(pid)["status"], "uncertain")
        self.assertEqual(self.store.budget()["committed"], 0)
        self.assertTrue(srv.handle_result(
            {"proposal_id": pid, "ok": True, "item_id": "item-late"})["ok"])
        self.assertEqual(self.store.proposal(pid)["status"], "done")

    def test_bulk_rules_are_atomic_and_validate_watchlist(self):
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(?,?,?,?)",
                     (2, "Secondo", 81, time.time()))
        ids = self.store.save_rules_bulk([1, 2], {"simulate": 1, "enabled": 1})
        self.assertEqual(ids, [1, 2])
        self.assertEqual([self.store.rule(i)["simulate"] for i in ids], [1, 1])
        with self.assertRaises(ValueError):
            self.store.save_rules_bulk([1, 99], {"enabled": 0})
        self.assertEqual(self.store.rule(1)["enabled"], 1)


if __name__ == "__main__":
    unittest.main()
