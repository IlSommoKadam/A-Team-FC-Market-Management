"""Ricerca occasioni: se Futbin da' poche carte, l'elenco si completa con EasySBC + vendite fut.gg."""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import futbin_scan as fs

NOW = datetime.now().replace(microsecond=0)


def sold_series(low, high, n=40, minutes=10):
    """Vendite alternate low/high, una ogni ``minutes`` minuti: 6/h, profitto netto alto."""
    return [(NOW - timedelta(minutes=minutes * i), low if i % 2 else high) for i in range(n)]


def esbc_player(rid, name, price, **kw):
    return {"resourceId": rid, "name": name, "cardName": name.split()[-1], "price": price,
            "priceInfo": {"source": kw.pop("source", "market")}, "untradeable": False, "versionId": 0,
            "rating": 85, "preferredPosition": "ST", "possiblePositions": ["ST"], **kw}


ESBC = {"players": [
    esbc_player(100, "Mario Rossi", 20_000),                 # gia' su Futbin (stesso nome, prezzo vicino)
    esbc_player(200, "Luca Bianchi", 21_000),
    esbc_player(300, "Paolo Verdi", 22_000, source="sbc"),  # non scambiabile
    esbc_player(400, "Gianni Neri", 90_000),                # fuori fascia
    esbc_player(500, "Dario Gialli", 24_000),
], "totalPages": 1}

FUTBIN_ROWS = [{"futbin_id": 11, "slug": "mario-rossi", "name": "Mario Rossi", "revision": "Normal",
                "list_price": 20_500}]


class ExtraSourcesTests(unittest.TestCase):
    def run_scan(self, filters=None, platform="ps"):
        def fake_get(self_, path):
            if "easysbc" in path:
                self.esbc_urls.append(path)
                return json.dumps(ESBC)
            raise AssertionError(f"richiesta inattesa {path}")

        self.esbc_urls = []
        futgg = mock.Mock(side_effect=lambda ea, plat: (sold_series(19_000, 25_000), -1.5))
        with mock.patch.object(fs, "market_list", return_value=(FUTBIN_ROWS, False)), \
                mock.patch.object(fs, "sales", return_value=sold_series(19_000, 25_000)), \
                mock.patch.object(fs, "player_details",
                                  return_value={"ea_id": 100, "rating": 85, "trend_7d_pct": 0.0}) as det, \
                mock.patch.object(fs, "market_timing", return_value=None), \
                mock.patch.object(fs, "futgg_sales", futgg), \
                mock.patch.object(fs.Fetcher, "get", fake_get):
            results, info = fs.scan(100_000, 1_000, platform=platform, top=10, delay=0, pages=1,
                                    filters={"min_price": 15_000, "max_price": 30_000, **(filters or {})})
        return results, info, futgg, det

    def test_fills_with_easysbc_and_futgg(self):
        results, info, futgg, det = self.run_scan()
        self.assertEqual(info["extra_candidates"], 2)
        self.assertEqual(info["candidates"], 3)
        by_src = {r["name"]: r["source"] for r in results}
        self.assertEqual(by_src, {"Mario Rossi": "futbin", "Luca Bianchi": "easysbc", "Dario Gialli": "easysbc"})
        self.assertEqual(sorted(c.args[0] for c in futgg.call_args_list), [200, 500])
        det.assert_called_once()  # dettagli Futbin solo per la carta Futbin
        extra = next(r for r in results if r["name"] == "Luca Bianchi")
        self.assertEqual((extra["futbin_id"], extra["ea_id"], extra["trend_7d_pct"]), (-200, 200, -1.5))
        # stesso analyse/filtri/gain_score delle carte Futbin
        self.assertTrue(extra["ok"])
        self.assertEqual(extra["gain_score"], fs.gain_score(extra))
        self.assertIn("priceMin=15000", self.esbc_urls[0])
        self.assertIn("priceMax=30000", self.esbc_urls[0])
        self.assertEqual([r["rank"] for r in results], [1, 2, 3])

    def test_unsupported_filters_or_pc_skip_fallback(self):
        results, info, futgg, _ = self.run_scan({"versions": ["totw"]})
        self.assertNotIn("extra_candidates", info)
        self.assertEqual(self.esbc_urls, [])
        futgg.assert_not_called()
        results, info, futgg, _ = self.run_scan(platform="pc")
        self.assertNotIn("extra_candidates", info)

    def test_position_filter_and_query(self):
        results, info, _, _ = self.run_scan({"positions": ["CB"], "leagues": ["31"]})
        self.assertEqual(info["extra_candidates"], 0)
        self.assertIn("position=CB", self.esbc_urls[0])
        self.assertIn("league=31", self.esbc_urls[0])

    def test_dedup_by_ea_id_after_details(self):
        # Futbin ha nome diverso ma stesso ID EA della carta EasySBC 200: resta solo quella Futbin
        with mock.patch.object(fs, "same_card", return_value=False):
            results, _, _, _ = self.run_scan()
        self.assertEqual(sum(1 for r in results if r.get("ea_id") == 100), 1)
        self.assertEqual(next(r for r in results if r.get("ea_id") == 100)["source"], "futbin")

    def test_summary_and_roi_tiers(self):
        results, info, _, _ = self.run_scan()
        self.assertIn("Fascia 15.000–30.000", info["summary"])
        self.assertIn("3 carte trovate su 10 cercate: 1 Futbin + 2 EasySBC", info["summary"])
        # buy 19.000, sell 25.000: netto 23.750 - 19.000 = 25% -> TOP
        self.assertTrue(all(r["tier"] == "TOP" for r in results))
        results, info, _, _ = self.run_scan({"versions": ["totw"]})
        self.assertIn("solo Futbin", info["summary"])

    def test_below_base_is_out(self):
        with mock.patch.object(fs, "market_list", return_value=(FUTBIN_ROWS, False)), \
                mock.patch.object(fs, "sales", return_value=sold_series(20_000, 21_600)), \
                mock.patch.object(fs, "player_details", return_value={"ea_id": 100, "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(100_000, 100, platform="pc", top=10, delay=0, pages=1, roi_base=0.05,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        r = results[0]  # netto 21.600 x 0,95 = 20.520: +2,6%, sotto BASE 5%
        self.assertFalse(r["ok"])
        self.assertIn("sotto BASE 5%", r["note"])
        self.assertEqual(r["tier"], "")

    def test_max_single_purchase_caps_band(self):
        with mock.patch.object(fs, "market_list", return_value=([], False)):
            _, info = fs.scan(60_000, 4_000, platform="pc", top=10, delay=0, pages=1,
                              max_roi_guess=0.10, max_buy=50_000)
        self.assertEqual((info["min_price"], info["max_price"], info["max_by"]), (40_000, 50_000, "single"))
        self.assertIn("massimo = max singolo acquisto", info["summary"])
        _, info = fs.scan(30_000, 4_000, platform="pc", top=10, delay=0, max_roi_guess=0.10, max_buy=50_000)
        self.assertIn("budget 30.000 troppo basso", info["error"])
        self.assertIn("massimo = max totale", info["summary"])

    def test_base_profit_scaled_from_top(self):
        self.assertEqual(fs.base_profit(4_000, 0.10, 0.05), 2_000)
        self.assertEqual(fs.base_profit(4_000, 0.10, 0.20), 4_000)  # BASE mai sopra TOP
        # buy 20.000, sell 23.000: netto 21.850, profitto 1.850 / 9,25% -> sotto TOP 4.000, sopra BASE 1.000/5%
        with mock.patch.object(fs, "market_list", return_value=(FUTBIN_ROWS, False)),                 mock.patch.object(fs, "sales", return_value=sold_series(20_000, 23_000)),                 mock.patch.object(fs, "player_details", return_value={"ea_id": 100, "trend_7d_pct": 0.0}),                 mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(100_000, 2_000, platform="pc", top=10, delay=0, pages=1,
                                    max_roi_guess=0.10, roi_base=0.05,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        self.assertEqual(info["min_profit_base"], 1_000)
        self.assertTrue(results[0]["ok"])
        self.assertEqual(results[0]["tier"], "BASE")
        self.assertIn("Profitto minimo TOP 2.000 (10%), BASE 1.000 (5%)", info["summary"])

    def test_name_key(self):
        self.assertEqual(fs.name_key("  Kylian  MBAPPÉ "), "kylian mbappe")


if __name__ == "__main__":
    unittest.main()
