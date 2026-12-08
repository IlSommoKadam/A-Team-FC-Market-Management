"""Pulizia automatica di Bloccata: carte col mercato oltre la vendita stimata, su un database temporaneo."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class BlockedPruneTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"blocked_autoremove": True, "blocked_remove_pct": 5})

    def tearDown(self):
        close_store(self.store)

    def _player(self, pid, enabled=0, sell=50000, max_buy=40000, price=None, ts=None):
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(?,?,90,?)", (pid, f"P{pid}", time.time()))
        self.store.save_rule({**self.store.rule(pid), "enabled": enabled, "max_buy": max_buy, "sell_price": sell})
        if price:
            self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(?,?,?,1)",
                         (pid, ts or time.time(), price))

    def _ids(self):
        return {r["id"] for r in self.store.q("SELECT id FROM players")}

    def test_removes_blocked_above_sell(self):
        self._player(1, price=56000)  # +12% sulla vendita 50.000
        self._player(2, price=51000)  # +2%: dentro il margine del 5%
        self._player(3, price=56000, enabled=1)  # attiva: non e' in Bloccata
        removed = srv.prune_blocked()
        self.assertEqual(removed, ["P1"])
        self.assertEqual(self._ids(), {2, 3})
        self.assertFalse(self.store.q("SELECT 1 FROM rules WHERE player_id=1"))

    def test_keeps_stale_price_owned_and_open_proposals(self):
        self._player(1, price=60000, ts=time.time() - 3 * 3600)  # prezzo vecchio
        self._player(2, price=60000)
        self.store.holdings[2] = 1  # posseduta
        self._player(3, price=60000)
        self.store.create_proposal("buy", 3, 40000, 50000)
        self._player(4, price=60000, sell=0)  # nessuna vendita stimata
        self.assertEqual(srv.prune_blocked(), [])
        self.assertEqual(self._ids(), {1, 2, 3, 4})

    def test_off(self):
        self.store.set_settings({"blocked_autoremove": False})
        self._player(1, price=60000)
        self.assertEqual(srv.prune_blocked(), [])
        self.assertEqual(self._ids(), {1})

    def test_force_respects_autoremove_off(self):
        """Il pulsante Rivalida (force) non svuota Bloccata se la pulizia automatica e' spenta."""
        self.store.set_settings({"blocked_autoremove": False})
        self._player(1, price=60000)
        self.assertEqual(srv.prune_blocked(force=True), [])
        self.assertEqual(self._ids(), {1})

    def test_keeps_over_budget(self):
        """Ferma solo per i crediti: conviene ancora, non si toglie col mercato alto."""
        self._player(1, price=60000)
        srv._stamp_target_refresh(1, False, note="oltre il budget", status="over_budget")
        self.assertEqual(srv.prune_blocked(force=True), [])
        self.assertEqual(self._ids(), {1})

    def test_force_keeps_stale_price(self):
        """Anche force non toglie con prezzo oltre BLOCKED_PRICE_EVERY (niente delete su dato vecchio)."""
        self.store.set_settings({"blocked_autoremove": False, "site_prices": False})
        self._player(1, price=60000, ts=time.time() - 3 * 3600)
        self.assertEqual(srv.prune_blocked(force=True), [])
        self.assertEqual(self._ids(), {1})


class ValidateWatchlistTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"blocked_autoremove": False, "blocked_remove_pct": 5,
                                 "target_refresh_h": 24, "site_prices": False})

    def tearDown(self):
        close_store(self.store)

    def test_validate_skips_non_classic_and_prunes_blocked(self):
        self.store.set_settings({"blocked_autoremove": True})
        # classico attivo: refresh fallisce senza Futbin → failed, resta in lista
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'A',90,?)", (time.time(),))
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 40000, "sell_price": 50000})
        # ciclo: saltato
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(2,'B',90,?)", (time.time(),))
        self.store.save_rule({**self.store.rule(2), "enabled": 1, "cycle": 1, "max_buy": 40000, "sell_price": 50000})
        # spenta a mano (nessuno stato di Bloccata) col mercato alto: non si rivaluta, la pulizia la toglie
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(3,'C',90,?)", (time.time(),))
        self.store.save_rule({**self.store.rule(3), "enabled": 0, "max_buy": 40000, "sell_price": 50000})
        self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(3,?,?,1)", (time.time(), 60000))

        # evita rete Futbin: stub refresh che marca fallimento controllato
        orig = srv.refresh_classic_targets
        calls = []

        def stub(pid):
            calls.append(pid)
            return {"ok": False, "reason": "carta Futbin assente"}

        srv.refresh_classic_targets = stub
        try:
            out = srv.validate_watchlist()
        finally:
            srv.refresh_classic_targets = orig

        self.assertTrue(out["ok"])
        self.assertEqual(calls, [1])  # solo il classico attivo
        self.assertEqual(out["failed"], 1)
        self.assertEqual(out["skipped"], 0)
        self.assertEqual(out["removed"], ["C"])
        # popup del pulsante: effetto per carta, solo i classici attivi
        self.assertEqual([(d["name"], d["outcome"], d["reason"]) for d in out["details"]],
                         [("A", "failed", "carta Futbin assente")])
        ids = {r["id"] for r in self.store.q("SELECT id FROM players")}
        self.assertEqual(ids, {1, 2})


class ValidateBudgetAndUnblockTests(unittest.TestCase):
    """Rivalida: crediti residui (Attiva → Bloccata) e Bloccate che tornano convenienti (Bloccata → Attiva)."""

    def setUp(self):
        self.store = fresh_store()
        self.store.set_settings({"blocked_autoremove": True, "blocked_remove_pct": 5, "target_refresh_h": 24,
                                 "site_prices": False, "reserve_pct": 20, "max_buy_linked": True,
                                 "auto_retarget": False, "rise_stop_pct": 0})
        self.store.script["coins"] = 100000  # spendibile 80.000
        self.orig = srv.refresh_classic_targets
        self.targets = {}

        def stub(pid, blocked=False):
            rule = self.store.rule(pid)
            if (not rule["enabled"] and not blocked):
                return {"ok": False, "reason": "non classico"}
            if pid not in self.targets:
                srv.block_buy_watch(pid, "rivalidazione: non conveniente (test)")
                return {"ok": False, "reason": "non conveniente"}
            buy, sell = self.targets[pid]
            self.store.save_rule({**rule, "max_buy": buy, "sell_price": sell})
            srv._stamp_target_refresh(pid, True, note="rivalidato (test)", status="ok", max_buy=buy, sell=sell)
            return {"ok": True, "buy": buy, "sell": sell, "source": "test"}

        srv.refresh_classic_targets = stub

    def tearDown(self):
        srv.refresh_classic_targets = self.orig
        close_store(self.store)

    def _player(self, pid, enabled, buy, sell, price, status=None):
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(?,?,90,?)", (pid, f"P{pid}", time.time()))
        self.store.save_rule({**self.store.rule(pid), "enabled": enabled, "max_buy": buy, "sell_price": sell,
                              "min_profit": 1000})
        self.store.x("INSERT INTO prices(player_id, ts, price, listings) VALUES(?,?,?,1)", (pid, time.time(), price))
        if status:
            srv._stamp_target_refresh(pid, False, note="bloccata (test)", status=status)

    def _outcomes(self, out):
        return {d["name"]: d["outcome"] for d in out["details"]}

    def test_active_over_budget_goes_blocked(self):
        self._player(1, 1, 90000, 100000, 92000)
        self._player(2, 1, 40000, 46000, 41000)
        self.targets = {1: (90000, 100000), 2: (40000, 46000)}
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out), {"P1": "blocked", "P2": "same"})
        self.assertFalse(self.store.rule(1)["enabled"])
        self.assertEqual(self.store.target_state(1)["status"], "over_budget")
        self.assertTrue(self.store.rule(2)["enabled"])
        self.assertEqual(out["removed"], [])  # ferma per i crediti: la pulizia non la toglie

    def test_unknown_coins_no_budget_block(self):
        self.store.script["coins"] = None
        self._player(1, 1, 90000, 100000, 92000)
        self.targets = {1: (90000, 100000)}
        srv.validate_watchlist()
        self.assertTrue(self.store.rule(1)["enabled"])

    def test_blocked_comes_back_when_convenient_and_in_budget(self):
        self._player(1, 0, 40000, 46000, 52000, status="stopped")  # mercato oltre la vendita vecchia
        self.targets = {1: (48000, 56000)}  # nuovi target dal mercato di adesso
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out), {"P1": "unblocked"})
        self.assertEqual(out["unblocked"], 1)
        self.assertEqual(out["removed"], [])  # rivalutata prima della pulizia: non si cancella
        rule = self.store.rule(1)
        self.assertTrue(rule["enabled"])
        self.assertEqual((rule["max_buy"], rule["sell_price"]), (48000, 56000))

    def test_blocked_convenient_but_over_budget_stays(self):
        self._player(1, 0, 40000, 46000, 52000, status="unprofitable")
        self.targets = {1: (85000, 99000)}
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out), {"P1": "still_blocked"})
        self.assertFalse(self.store.rule(1)["enabled"])
        self.assertEqual(self.store.target_state(1)["status"], "over_budget")
        self.assertEqual(out["removed"], [])

    def test_over_budget_comes_back_with_more_coins(self):
        self._player(1, 0, 85000, 99000, 86000, status="over_budget")
        self.targets = {1: (85000, 99000)}
        self.store.script["coins"] = 200000
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out), {"P1": "unblocked"})
        self.assertTrue(self.store.rule(1)["enabled"])

    def test_blocked_still_unprofitable_stays_then_pruned(self):
        self._player(1, 0, 40000, 46000, 52000, status="stopped")  # +13% sulla vendita
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out), {"P1": "still_blocked"})
        self.assertEqual(out["removed"], ["P1"])

    def test_manual_off_not_revalued(self):
        self._player(1, 0, 40000, 46000, 41000)  # spenta a mano, nessuno stato di Bloccata
        self.targets = {1: (40000, 46000)}
        out = srv.validate_watchlist()
        self.assertEqual(out["details"], [])
        self.assertFalse(self.store.rule(1)["enabled"])

    def test_list_shares_current_credit_and_reserve(self):
        """Due carte stanno ciascuna nei 80.000 spendibili, ma non insieme: la seconda va in pausa."""
        self._player(1, 1, 50000, 60000, 50500)   # quasi al prezzo: prima in lista
        self._player(2, 1, 40000, 48000, 52000)   # più lontana
        self.targets = {1: (50000, 60000), 2: (40000, 48000)}
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out)["P1"], "same")
        self.assertEqual(self._outcomes(out)["P2"], "blocked")
        self.assertTrue(self.store.rule(1)["enabled"])
        self.assertFalse(self.store.rule(2)["enabled"])
        self.assertEqual(self.store.target_state(2)["status"], "over_budget")
        self.assertIn("riserva", self.store.target_state(2)["note"])

    def test_reserve_alone_pauses(self):
        self.store.set_settings({"reserve_pct": 50})  # 100.000 → spendibile 50.000
        self._player(1, 1, 60000, 70000, 61000)
        self.targets = {1: (60000, 70000)}
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out)["P1"], "blocked")
        self.assertEqual(self.store.target_state(1)["status"], "over_budget")

    def test_blocked_stays_when_earlier_card_holds_the_credit(self):
        self._player(1, 1, 50000, 60000, 50500)
        self._player(2, 0, 40000, 46000, 52000, status="stopped")
        self.targets = {1: (50000, 60000), 2: (40000, 48000)}
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out)["P1"], "same")
        self.assertEqual(self._outcomes(out)["P2"], "still_blocked")
        self.assertTrue(self.store.rule(1)["enabled"])
        self.assertFalse(self.store.rule(2)["enabled"])
        self.assertEqual(self.store.target_state(2)["status"], "over_budget")

    def test_pausing_one_frees_its_pending_buy_for_the_next(self):
        self._player(1, 1, 90000, 100000, 91000)
        self._player(2, 1, 40000, 48000, 50000)
        self.store.create_proposal("buy", 1, 50000, 100000)
        self.targets = {1: (90000, 100000), 2: (40000, 48000)}
        srv.validate_watchlist()
        self.assertFalse(self.store.rule(1)["enabled"])
        self.assertEqual(self.store.q("SELECT status FROM proposals", one=True)["status"], "rejected")
        self.assertTrue(self.store.rule(2)["enabled"])

    def test_keep_over_budget_pauses(self):
        self._player(1, 1, 90000, 0, 92000)
        self.store.save_rule({**self.store.rule(1), "keep": 1, "max_buy": 90000, "sell_price": 0})
        out = srv.validate_watchlist()
        self.assertEqual(self._outcomes(out)["P1"], "blocked")
        self.assertFalse(self.store.rule(1)["enabled"])
        self.assertEqual(self.store.target_state(1)["status"], "over_budget")

    def test_monitor_revalue_pauses_over_current_credit(self):
        self._player(1, 1, 90000, 100000, 92000)
        self.targets = {1: (90000, 100000)}
        out = srv.monitor_targets(1, notify=False)
        self.assertEqual(out["status"], "over_budget")
        self.assertFalse(self.store.rule(1)["enabled"])


if __name__ == "__main__":
    unittest.main()
