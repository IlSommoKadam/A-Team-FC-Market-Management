"""Avvia su una ricerca con il giocatore scelto: watchlist in solo acquisto al prezzo migliore, senza rete."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv

SEARCH = {"id": 7, "mode": "trade", "keep_price": 99000,
          "player": {"futbin_id": 123, "slug": "wilson", "name": "Sophia Wilson", "ea_id": None}}


class PlayerBuyFollowTests(unittest.TestCase):
    def test_uses_current_best_price_and_found_ea_id(self):
        week = {"keep": {"start": 28250}, "ea_id": 555}
        with mock.patch.object(srv, "player_price_week", return_value=week), \
                mock.patch.object(srv, "keep_follow", return_value={"ok": True}) as follow, \
                mock.patch.object(srv, "S"):
            res = srv.player_buy_follow(SEARCH)
        self.assertTrue(res["ok"])
        sent = follow.call_args.args[0]
        self.assertEqual(sent["keep_price"], 28250)  # non il prezzo salvato
        self.assertEqual(sent["player"]["ea_id"], 555)

    def test_no_price_no_watchlist(self):
        with mock.patch.object(srv, "player_price_week", return_value={"keep": None, "ea_id": 555}), \
                mock.patch.object(srv, "keep_follow") as follow, mock.patch.object(srv, "S"):
            res = srv.player_buy_follow(SEARCH)
        self.assertFalse(res["ok"])
        follow.assert_not_called()


if __name__ == "__main__":
    unittest.main()
