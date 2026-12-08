"""Ricerca occasioni generale senza carte nuove: estensione 2x, 3x... fino a scan_extend_max, senza rianalizzare."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv


class SyncThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class ScanExtendTests(unittest.TestCase):
    def run_cycle(self, ok_at_level=None, extend_max=10, pool_size=10_000):
        run = srv.new_run()
        settings = {**srv.DEFAULT_SETTINGS, "scan_top": 100, "scan_extend_max": extend_max}
        calls = []

        def fake_scan(budget, min_profit, top=20, pool=0, exclude=(), **kw):
            level = len(calls) + 1
            calls.append({"pool": pool, "exclude": set(exclude)})
            ids = [i for i in range(1, min(pool, pool_size) + 1) if i not in exclude][:top]
            ok = level == ok_at_level
            results = [{"futbin_id": i, "ea_id": i, "ok": ok and i == ids[0], "name": f"C{i}"} for i in ids]
            return results, {"checked": ids, "summary": "s"}

        S = mock.MagicMock()
        S.run_state.return_value = run
        S.settings.return_value = settings
        S.budget.return_value = {"available": 50_000}
        S.q.return_value = []
        S.repeat_notice.return_value = False
        with mock.patch.object(srv, "S", S), mock.patch.object(srv.futbin_scan, "scan", side_effect=fake_scan), \
                mock.patch.object(srv.threading, "Thread", SyncThread), \
                mock.patch.object(srv, "opp"), mock.patch.object(srv, "hist_track"), \
                mock.patch.object(srv, "persist_scan_timing"), mock.patch.object(srv, "auto_follow_dip"), \
                mock.patch.object(srv, "auto_follow"):
            srv.start_scan()
        return calls, run

    def test_extends_up_to_10x_without_reanalyzing(self):
        calls, run = self.run_cycle()
        self.assertEqual([c["pool"] for c in calls], [100 * k for k in range(1, 11)])
        self.assertEqual(calls[0]["exclude"], set())
        self.assertEqual(calls[1]["exclude"], set(range(1, 101)))
        self.assertEqual(calls[9]["exclude"], set(range(1, 901)))
        self.assertEqual(len(run["seen"]), 1000)
        self.assertEqual(len(run["results"]), 1000)  # short list di tutto il ciclo, non solo dell'ultimo giro
        self.assertEqual(run["results"][0]["rank"], 1)

    def test_stops_when_something_new_is_found(self):
        calls, run = self.run_cycle(ok_at_level=3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(run["results"][0]["futbin_id"], 201)  # la carta nei parametri del 3x in testa

    def test_found_at_1x_no_extension(self):
        calls, _ = self.run_cycle(ok_at_level=1)
        self.assertEqual(len(calls), 1)

    def test_setting_caps_levels(self):
        calls, _ = self.run_cycle(extend_max=3)
        self.assertEqual(len(calls), 3)
        calls, _ = self.run_cycle(extend_max=1)
        self.assertEqual(len(calls), 1)

    def test_stops_when_list_has_no_more_cards(self):
        calls, _ = self.run_cycle(pool_size=250)
        self.assertEqual(len(calls), 3)  # 1-100, 101-200, 201-250: giro non pieno, lista finita

    def test_new_cycle_restarts_from_1x(self):
        _, run = self.run_cycle()
        self.assertEqual(srv.DEFAULT_SETTINGS["scan_extend_max"], 10)
        self.assertIn("cycle_started", run)


if __name__ == "__main__":
    unittest.main()
