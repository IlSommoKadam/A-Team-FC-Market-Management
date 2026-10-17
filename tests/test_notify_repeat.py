"""Niente notifiche ripetute per lo stesso giocatore (notify_repeat_hours)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class NotifyRepeatTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.sent = []
        self._tg = (srv.tg.notify_proposal, srv.tg.notify_alert)
        srv.tg.notify_proposal = lambda p: self.sent.append(("prop", p["id"]))
        srv.tg.notify_alert = lambda m: self.sent.append(("alert", m))

    def tearDown(self):
        srv.tg.notify_proposal, srv.tg.notify_alert = self._tg
        close_store(self.store)

    def test_buy_repeat_silent_unless_cheaper(self):
        a = self.store.create_proposal("buy", 1, 10000, 13000)
        b = self.store.create_proposal("buy", 1, 10000, 13000)
        c = self.store.create_proposal("buy", 1, 9500, 13000)
        d = self.store.create_proposal("buy", 2, 10000, 13000)
        silent = {p: self.store.proposal(p)["silent"] for p in (a, b, c, d)}
        self.assertEqual(silent, {a: 0, b: 1, c: 0, d: 0})
        self.assertEqual(len([s for s in self.sent if s[0] == "prop"]), 3)

    def test_sell_repeat_silent_unless_higher(self):
        a = self.store.create_proposal("sell", 1, 10000, 13000, item_id="x")
        b = self.store.create_proposal("sell", 1, 10000, 13000, item_id="x")
        c = self.store.create_proposal("sell", 1, 10000, 13500, item_id="x")
        self.assertEqual([self.store.proposal(p)["silent"] for p in (a, b, c)], [0, 1, 0])

    def test_alert_key(self):
        self.store.log("Target A: non conveniente", "alert", key="unprofitable:1")
        self.store.log("Target A: non conveniente", "alert", key="unprofitable:1")
        levels = [r["level"] for r in self.store.q("SELECT level FROM log ORDER BY id")]
        self.assertEqual(levels, ["alert", "info"])
        self.assertEqual(len(self.sent), 1)

    def test_window_and_disabled(self):
        self.store.create_proposal("buy", 1, 10000, 13000)
        self.store.x("UPDATE notified SET ts=?", (time.time() - 25 * 3600,))
        self.assertEqual(self.store.proposal(self.store.create_proposal("buy", 1, 10000, 13000))["silent"], 0)
        self.store.set_settings({"notify_repeat_hours": 0})
        self.assertEqual(self.store.proposal(self.store.create_proposal("buy", 1, 10000, 13000))["silent"], 0)


if __name__ == "__main__":
    unittest.main()
