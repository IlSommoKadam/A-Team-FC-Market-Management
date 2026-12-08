"""Target mostrati nella scheda mercato."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_budget_and_proposals import close_store, fresh_store
import fcmarket_server as srv


class CardMarketTargetTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating) VALUES(?,?,?)", (7, "Diego", 80))
        self.store.save_rule({**self.store.rule(7), "enabled": 1, "max_buy": 20000,
                              "sell_price": 26000, "min_profit": 3000})
        now = time.time()
        self.store.x("INSERT INTO prices(player_id, ts, price) VALUES(?,?,?)", (7, now - 60, 24000))
        self.store.x("INSERT INTO prices(player_id, ts, price) VALUES(?,?,?)", (7, now, 23500))

    def tearDown(self):
        close_store(self.store)

    @mock.patch.object(srv, "attach_market_timing")
    def test_completed_sell_does_not_replace_current_rule_target(self, _timing):
        now = time.time()
        self.store.x(
            "INSERT INTO proposals(kind, player_id, status, price, sell_price, expected_profit, created, expires) "
            "VALUES('sell', 7, 'done', 29750, 27000, -4100, ?, ?)", (now, now + 60))
        market = srv.card_market(7)
        self.assertEqual((market["buy"], market["sell"], market["target_from"]), (20000, 26000, "regola"))
        self.assertEqual(market["profit"], srv.net_after_tax(26000) - 20000)

    @mock.patch.object(srv, "attach_market_timing")
    def test_active_buy_proposal_is_still_the_current_target(self, _timing):
        now = time.time()
        self.store.x(
            "INSERT INTO proposals(kind, player_id, status, price, sell_price, expected_profit, created, expires) "
            "VALUES('buy', 7, 'pending', 19000, 26000, 5700, ?, ?)", (now, now + 60))
        market = srv.card_market(7)
        self.assertEqual((market["buy"], market["sell"]), (19000, 26000))
        self.assertEqual(market["target_from"], "proposta acquisto (pending)")


if __name__ == "__main__":
    unittest.main()
