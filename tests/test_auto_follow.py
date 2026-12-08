"""Inserimento automatico in watchlist dei risultati della ricerca occasioni, senza rete."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv


def row(i, ok=True, followed=False, **extra):
    base = {"futbin_id": i, "ok": ok, "followed": followed, "name": f"C{i}",
            "revision": "Rare", "daily_span_h": 48}
    base.update(extra)
    return base


class AutoFollowTests(unittest.TestCase):
    def test_follows_only_ok_new_cards_of_short_list(self):
        results = [row(1), row(2, ok=False), row(3, followed=True)] + [row(i) for i in range(4, 15)]
        with mock.patch.object(srv, "follow_scan_result", return_value={"ok": True}) as follow, \
                mock.patch.object(srv, "S"):
            added = srv.auto_follow(results)
        self.assertEqual([c.args[0] for c in follow.call_args_list], [1] + list(range(4, 11)))
        self.assertEqual(len(added), 8)

    def test_one_failure_does_not_stop_the_others(self):
        def follow(fid):
            if fid == 1:
                raise RuntimeError("Futbin giu'")
            return {"ok": fid != 2, "error": "ID EA non trovato"}
        with mock.patch.object(srv, "follow_scan_result", side_effect=follow), mock.patch.object(srv, "S"):
            self.assertEqual(srv.auto_follow([row(1), row(2), row(3)]), ["C3"])

    def test_setting_off_by_default(self):
        self.assertIs(srv.DEFAULT_SETTINGS["scan_auto_follow"], False)

    def test_skips_holographic_and_cards_without_a_daily_chart(self):
        results = [row(1, revision="Holo TOTW", daily_span_h=72),
                   row(2, daily_span_h=3),
                   row(3, revision="TOTW", daily_span_h=30)]
        with mock.patch.object(srv, "follow_scan_result", return_value={"ok": True}) as follow, \
                mock.patch.object(srv, "S"):
            added = srv.auto_follow(results)
        self.assertEqual([c.args[0] for c in follow.call_args_list], [3])
        self.assertEqual(added, ["C3"])


if __name__ == "__main__":
    unittest.main()
