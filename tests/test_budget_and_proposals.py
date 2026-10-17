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
        self.assertEqual(self._opp()["reason"], "gia' in possesso max_holding")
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
        self._rule(sell_price=0)
        self.assertEqual(self._opp()["reason"], "prezzo di vendita sconosciuto")

        self._rule(sell_price=11000, min_profit=1000)
        reason = self._opp()["reason"]
        self.assertTrue(reason.startswith("profitto "), reason)

    def test_pending_when_auto_off(self):
        out = self._opp(trade_id="t-pending")
        self.assertTrue(out["created"])
        prop = self.store.proposal(out["proposal_id"])
        self.assertEqual(prop["status"], "pending")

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
        out = self._opp(trade_id="t-auto")
        self.assertTrue(out["created"])
        prop = self.store.proposal(out["proposal_id"])
        self.assertEqual(prop["status"], "approved")


if __name__ == "__main__":
    unittest.main()
