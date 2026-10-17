"""Timing personalizzato dalle vendite e cancello orario sull'auto."""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
import futbin_scan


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


class PersonalTimingTests(unittest.TestCase):
    def test_empty_if_too_few_sales(self):
        sold = [(datetime(2026, 10, 1, h), 10000 + h * 10) for h in range(10)]
        self.assertEqual(futbin_scan.personal_timing(sold), {})

    def test_picks_cheapest_and_dearest_hour(self):
        base = datetime(2026, 10, 6, 0, 0)  # martedì
        sold = []
        for day in range(7):
            for _ in range(3):
                sold.append((base + timedelta(days=day, hours=4), 8000))   # barato alle 4
                sold.append((base + timedelta(days=day, hours=20), 12000))  # caro alle 20
                sold.append((base + timedelta(days=day, hours=12), 10000))
        out = futbin_scan.personal_timing(sold, min_sales=20, min_per_bucket=2)
        self.assertEqual(out["personal_cheapest_hour"], 4)
        self.assertEqual(out["personal_dearest_hour"], 20)
        self.assertIn("personal_cheapest_day", out)
        self.assertGreaterEqual(out["personal_samples"], 20)


class AutoTimingGateTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x(
            "INSERT INTO players(id, name, rating, added_at) VALUES(?,?,?,?)",
            (1, "Prova", 80, time.time()),
        )

    def tearDown(self):
        close_store(self.store)

    def test_allows_when_timing_off(self):
        ok, msg = srv.auto_timing_allows("buy", 1, price=10000)
        self.assertTrue(ok)
        self.assertEqual(msg, "")

    def test_blocks_outside_personal_hour(self):
        now_h = time.localtime().tm_hour
        other = (now_h + 6) % 24
        self.store.set_settings({"auto_timing_personal": True})
        self.store.save_timing(1, personal={"cheapest_hour": other, "dearest_hour": other})
        ok, msg = srv.auto_timing_allows("buy", 1, price=10000)
        self.assertFalse(ok)
        self.assertIn("fuori orario", msg)

    def test_allows_near_personal_hour(self):
        now_h = time.localtime().tm_hour
        self.store.set_settings({"auto_timing_personal": True})
        self.store.save_timing(1, personal={"cheapest_hour": now_h, "dearest_hour": now_h})
        ok, msg = srv.auto_timing_allows("buy", 1, price=10000)
        self.assertTrue(ok)
        self.assertEqual(msg, "")

    def test_or_of_hub_and_personal(self):
        now_h = time.localtime().tm_hour
        far = (now_h + 8) % 24
        self.store.set_settings({"auto_timing_hub": True, "auto_timing_personal": True})
        self.store.save_timing(1, hub={"cheapest_hour": far, "dearest_hour": far},
                               personal={"cheapest_hour": now_h, "dearest_hour": far})
        ok, _ = srv.auto_timing_allows("buy", 1, price=10000)
        self.assertTrue(ok)

    def test_rule_overrides_global(self):
        far = (time.localtime().tm_hour + 6) % 24
        self.store.set_settings({"auto_timing_personal": True})
        self.store.save_timing(1, personal={"cheapest_hour": far, "dearest_hour": far})
        self.store.save_rule({**self.store.rule(1), "auto_timing": 0})  # nessun orario per questa carta
        self.assertTrue(srv.auto_timing_allows("buy", 1, price=10000)[0])
        self.store.set_settings({"auto_timing_personal": False})
        self.store.save_rule({**self.store.rule(1), "auto_timing": srv.TIMING_PERSONAL})  # solo questa carta
        self.assertFalse(srv.auto_timing_allows("buy", 1, price=10000)[0])
        info = self.store.auto_timing_info(1, self.store.rule(1))
        self.assertEqual((info["hub"], info["personal"], info["own"]), (False, True, True))
        self.assertEqual(info["buy_hours"], [far])


if __name__ == "__main__":
    unittest.main()
