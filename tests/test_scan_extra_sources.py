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

    def test_summary_and_in_params(self):
        results, info, _, _ = self.run_scan()
        self.assertIn("Fascia 15.000–30.000", info["summary"])
        self.assertIn("3 carte trovate su 10 cercate: 1 Futbin + 2 EasySBC", info["summary"])
        # buy 19.000, sell 25.000: netto 23.750 - 19.000 = 25%, sopra il 10% della prima fascia
        self.assertTrue(all(r["ok"] for r in results))
        results, info, _, _ = self.run_scan({"versions": ["totw"]})
        self.assertIn("solo Futbin", info["summary"])

    def test_below_band_roi_is_out(self):
        with mock.patch.object(fs, "market_list", return_value=(FUTBIN_ROWS, False)), \
                mock.patch.object(fs, "sales", return_value=sold_series(20_000, 21_600)), \
                mock.patch.object(fs, "player_details", return_value={"ea_id": 100, "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(100_000, 100, platform="pc", top=10, delay=0, pages=1,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        r = results[0]  # netto 21.600 x 0,95 = 20.520: +2,6%, sotto il 10% fino a 100.000
        self.assertFalse(r["ok"])
        self.assertIn("sotto il 10% della fascia fino a 100.000", r["note"])

    def test_max_single_purchase_caps_band(self):
        with mock.patch.object(fs, "market_list", return_value=([], False)):
            _, info = fs.scan(60_000, 4_000, platform="pc", top=10, delay=0, pages=1, max_buy=50_000)
        self.assertEqual((info["min_price"], info["max_price"], info["max_by"]), (40_000, 50_000, "single"))
        self.assertIn("massimo = max singolo acquisto", info["summary"])
        self.assertIn("minimo = profitto minimo 4.000 ÷ 10%", info["summary"])
        _, info = fs.scan(30_000, 4_000, platform="pc", top=10, delay=0, max_buy=50_000)
        self.assertIn("budget 30.000 troppo basso", info["error"])
        self.assertIn("massimo = max totale", info["summary"])

    def test_roi_bands(self):
        self.assertEqual(fs.roi_band(50_000), (0.10, "fino a 100.000"))
        self.assertEqual(fs.roi_band(100_000), (0.10, "fino a 100.000"))
        self.assertEqual(fs.roi_band(200_000), (0.075, "da 100.000 a 500.000"))
        self.assertEqual(fs.roi_band(600_000), (0.05, "oltre 500.000"))
        self.assertEqual(fs.required_profit(20_000, 5_000), 5_000)
        self.assertEqual(fs.required_profit(200_000, 5_000), 15_000)
        self.assertEqual(fs.required_profit(1_000_000, 5_000), 50_000)
        self.assertEqual(fs.floor_price(5_000), 50_000)
        self.assertEqual(fs.floor_price(20_000), 266_666)  # 200.000 oltre la prima fascia: 20.000 ÷ 7,5%
        self.assertEqual(fs.bands_text(fs.DEFAULT_ROI_BANDS),
                         "10% fino a 100.000, 7,5% da 100.000 a 500.000, 5% oltre 500.000")
        self.assertEqual(fs.out_of_params(4_000, 20, 20_000, 5_000), "profitto 4.000 sotto il minimo 5.000")
        self.assertEqual(fs.out_of_params(16_000, 8, 200_000, 5_000), "")
        self.assertIn("sotto il 5% della fascia oltre 500.000", fs.out_of_params(20_000, 4, 600_000, 5_000))

    def test_band_roi_decides(self):
        # buy 20.000, sell 23.000: netto 21.850, profitto 1.850 / 9,25%: sopra il minimo 1.000, sotto il 10%
        def run(bands):
            with mock.patch.object(fs, "market_list", return_value=(FUTBIN_ROWS, False)), \
                    mock.patch.object(fs, "sales", return_value=sold_series(20_000, 23_000)), \
                    mock.patch.object(fs, "player_details", return_value={"ea_id": 100, "trend_7d_pct": 0.0}), \
                    mock.patch.object(fs, "market_timing", return_value=None):
                return fs.scan(100_000, 1_000, platform="pc", top=10, delay=0, pages=1, roi_bands=bands,
                               filters={"min_price": 15_000, "max_price": 30_000})
        results, info = run(fs.DEFAULT_ROI_BANDS)
        self.assertFalse(results[0]["ok"])
        self.assertIn("Profitto minimo 1.000, rendimento minimo 10% fino a 100.000", info["summary"])
        results, info = run(((10_000, 0.20), (100_000, 0.05), (None, 0.03)))
        self.assertTrue(results[0]["ok"])
        self.assertIn("20% fino a 10.000, 5% da 10.000 a 100.000, 3% oltre 100.000", info["summary"])

    def test_name_key(self):
        self.assertEqual(fs.name_key("  Kylian  MBAPPÉ "), "kylian mbappe")

    def test_adaptive_paging_reaches_top_despite_local_discards(self):
        """Prime pagine con carte fuori fascia/scartate: si continua fino a top sotto il cap globale."""
        junk = [{"futbin_id": 900 + i, "slug": f"x-{i}", "name": f"Junk {i}", "revision": "Normal",
                 "list_price": 5_000} for i in range(60)]  # fuori fascia 15k-30k
        good = [{"futbin_id": 1000 + i, "slug": f"g-{i}", "name": f"Good {i}", "revision": "Normal",
                 "list_price": 20_000 + i * 100} for i in range(8)]
        calls = {"n": 0}

        def fake_list(f, platform, lo, hi, page, filters):
            calls["n"] += 1
            if calls["n"] <= 2:
                return junk, True
            return good, False

        with mock.patch.object(fs, "market_list", side_effect=fake_list), \
                mock.patch.object(fs, "sales", return_value=sold_series(19_000, 25_000)), \
                mock.patch.object(fs, "player_details",
                                  side_effect=lambda f, c, p, *_: {"ea_id": c["futbin_id"], "rating": 85,
                                                               "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            results, info = fs.scan(100_000, 1_000, platform="pc", top=5, delay=0, pages=1,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        self.assertGreaterEqual(info["candidates"], 5)
        self.assertGreaterEqual(len(results), 5)
        self.assertGreaterEqual(calls["n"], 3)
        self.assertNotIn("page_cap", info)
        self.assertIn("carte trovate su 5 cercate", info["summary"])

    def test_widens_below_top_floor_when_list_end(self):
        """Fascia esaurita: second pass da meta' del prezzo minimo (es. 20k) senza min_price filtro."""
        calls = []

        def fake_list(f, platform, lo, hi, page, filters):
            calls.append((lo, hi, page))
            if lo >= 40_000:
                return ([{"futbin_id": 1, "slug": "a", "name": "Top", "revision": "Normal",
                          "list_price": 45_000}], False)
            # fascia allargata
            return ([{"futbin_id": 10 + page, "slug": f"w{page}", "name": f"Wide {page}",
                      "revision": "Normal", "list_price": lo + 100}], False)

        with mock.patch.object(fs, "market_list", side_effect=fake_list), \
                mock.patch.object(fs, "sales", return_value=sold_series(19_000, 25_000)), \
                mock.patch.object(fs, "player_details",
                                  side_effect=lambda f, c, p, *_: {"ea_id": c["futbin_id"], "rating": 85,
                                                               "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            # min_profit 4000, 10% fino a 100k → floor 40k; widen_min 20k
            _, info = fs.scan(60_000, 4_000, platform="pc", top=5, delay=0, pages=1, max_buy=60_000)
        self.assertEqual(info["min_price"], 40_000)
        self.assertEqual(info.get("widen_min"), 20_000)
        self.assertTrue(any(lo == 20_000 for lo, hi, _ in calls))
        self.assertGreaterEqual(info["candidates"], 2)
        self.assertIn("fascia allargata da 20.000", info["summary"])

    def test_no_widen_when_filter_min_price(self):
        with mock.patch.object(fs, "market_list", return_value=([], False)), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            _, info = fs.scan(100_000, 4_000, platform="pc", top=10, delay=0, pages=1,
                              filters={"min_price": 40_000, "max_price": 60_000})
        self.assertNotIn("widen_min", info)

    def test_page_cap_vs_list_end_in_summary(self):
        with mock.patch.object(fs, "market_list", return_value=([], False)), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            _, info = fs.scan(100_000, 1_000, platform="pc", top=10, delay=0, pages=1,
                              filters={"min_price": 15_000, "max_price": 30_000})
        self.assertEqual(info.get("list_end"), 0)
        # page_cap: bande ancora aperte ma cap globale raggiunto (simula more=True sempre, 0 match)
        calls = {"n": 0}

        def endless(f, platform, lo, hi, page, filters):
            calls["n"] += 1
            return ([{"futbin_id": calls["n"], "slug": "x", "name": "X", "revision": "Normal",
                      "list_price": 100}], True)  # fuori fascia

        with mock.patch.object(fs, "market_list", side_effect=endless), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            _, info = fs.scan(100_000, 1_000, platform="pc", top=10, delay=0, pages=1,
                              filters={"min_price": 15_000, "max_price": 30_000})
        self.assertIn("page_cap", info)
        self.assertIn("tetto pagine lista raggiunto", info["summary"])
        self.assertEqual(info["list_pages"], info["page_cap"])
        self.assertLessEqual(info["list_pages"], info["max_list_pages"])

    def test_resolve_scout_mode(self):
        self.assertEqual(fs.resolve_scout_mode("liquid", {}), ("liquid", ""))
        self.assertEqual(fs.resolve_scout_mode("movers", {}), ("movers", ""))
        self.assertEqual(fs.resolve_scout_mode("popular", {}), ("popular", ""))
        self.assertEqual(fs.resolve_scout_mode("trending", {}), ("trending", ""))
        self.assertEqual(fs.resolve_scout_mode("momentum", {}), ("momentum", ""))
        self.assertEqual(fs.resolve_scout_mode("weird", {}), ("liquid", ""))
        mode, note = fs.resolve_scout_mode("movers", {"playstyles": ["Rapid"]})
        self.assertEqual(mode, "liquid")
        self.assertIn("players", note.lower())

    def test_parse_futbin_price_token(self):
        self.assertEqual(fs.parse_futbin_price_token("45.5K"), 45_500)
        self.assertEqual(fs.parse_futbin_price_token("1.2M"), 1_200_000)
        self.assertEqual(fs.parse_futbin_price_token("12,000"), 12_000)

    def test_movers_sets_scout_sort_and_relaxes_sales(self):
        seen = []

        def fake_list(f, platform, lo, hi, page, filters):
            seen.append(dict(filters or {}))
            return ([], False)

        with mock.patch.object(fs, "market_list", side_effect=fake_list), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False):
            _, info = fs.scan(100_000, 1_000, platform="pc", top=3, delay=0, pages=1,
                              scout_mode="movers")
        self.assertEqual(info["scout_mode"], "movers")
        self.assertTrue(seen)
        self.assertEqual(seen[0].get("scout_sort"), "trend")
        self.assertEqual(info["min_sales_per_hour"], 2.5)  # default 5 → metà, floor 1

    def test_popular_scout_uses_list_not_market_first(self):
        popular = [
            {"futbin_id": 1, "slug": "a", "name": "A", "revision": "Normal",
             "list_price": 25_000, "source": "futbin_popular"},
            {"futbin_id": 2, "slug": "b", "name": "B", "revision": "Normal",
             "list_price": 5_000, "source": "futbin_popular"},  # fuori fascia
        ]
        market_calls = {"n": 0}

        def fake_market(*a, **k):
            market_calls["n"] += 1
            return ([], False)

        with mock.patch.object(fs, "futbin_popular", return_value=popular), \
                mock.patch.object(fs, "market_list", side_effect=fake_market), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False), \
                mock.patch.object(fs, "sales", return_value=sold_series(24_000, 30_000)), \
                mock.patch.object(fs, "player_details",
                                  return_value={"ea_id": 1, "rating": 85, "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(100_000, 1_000, platform="pc", top=1, delay=0, pages=1,
                                    scout_mode="popular",
                                    filters={"min_price": 15_000, "max_price": 30_000})
        self.assertEqual(info["scout_mode"], "popular")
        self.assertEqual(info["source"], "popular")
        self.assertEqual(info.get("scout_list"), 1)
        self.assertEqual(market_calls["n"], 0)  # una sola candidata basta: niente ripiego mercato
        self.assertTrue(results)
        self.assertEqual(results[0]["futbin_id"], 1)

    def test_popular_keeps_best_when_pool_over_top(self):
        """In fascia > scan_top: analisi delle N migliori (ordine Popular), non un taglio a caso."""
        popular = [
            {"futbin_id": i, "slug": f"p-{i}", "name": f"P{i}", "revision": "Normal",
             "list_price": 20_000 + i, "source": "futbin_popular"}
            for i in range(1, 151)  # 150 in fascia
        ]
        analyzed_ids = []

        def fake_sales(f, card, platform):
            analyzed_ids.append(card["futbin_id"])
            return sold_series(19_000, 25_000)

        with mock.patch.object(fs, "futbin_popular", return_value=popular), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False), \
                mock.patch.object(fs, "sales", side_effect=fake_sales), \
                mock.patch.object(fs, "player_details",
                                  side_effect=lambda f, c, p, *_: {"ea_id": c["futbin_id"], "rating": 85,
                                                               "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None):
            _, info = fs.scan(100_000, 100, platform="pc", top=100, delay=0,
                              scout_mode="popular", min_sales_per_hour=0.1,
                              filters={"min_price": 15_000, "max_price": 50_000})
        self.assertEqual(info.get("scout_pool"), 150)
        self.assertEqual(analyzed_ids, list(range(1, 101)))  # le 100 piu' in alto in Popular
        self.assertIn("analisi delle 100 migliori", info["summary"])

    def test_extension_skips_already_analyzed(self):
        """Estensione 2x: raccoglie 200 candidate e analizza le 100 dopo quelle gia' viste, senza richiederle."""
        popular = [
            {"futbin_id": i, "slug": f"p-{i}", "name": f"P{i}", "revision": "Normal",
             "list_price": 20_000 + i, "source": "futbin_popular"}
            for i in range(1, 251)
        ]
        analyzed_ids = []

        def fake_sales(f, card, platform):
            analyzed_ids.append(card["futbin_id"])
            return sold_series(19_000, 25_000)

        with mock.patch.object(fs, "futbin_popular", return_value=popular),                 mock.patch.object(fs, "extra_sources_ok", return_value=False),                 mock.patch.object(fs, "sales", side_effect=fake_sales),                 mock.patch.object(fs, "player_details",
                                  side_effect=lambda f, c, p, *_: {"ea_id": c["futbin_id"], "rating": 85,
                                                               "trend_7d_pct": 0.0}),                 mock.patch.object(fs, "market_timing", return_value=None):
            _, info = fs.scan(100_000, 100, platform="pc", top=100, delay=0,
                              scout_mode="popular", min_sales_per_hour=0.1, pool=200, exclude=set(range(1, 101)),
                              filters={"min_price": 15_000, "max_price": 50_000})
        self.assertEqual(analyzed_ids, list(range(101, 201)))
        self.assertEqual(info["checked"], list(range(101, 201)))
        self.assertEqual(info["skipped_seen"], 100)
        self.assertIn("su 200 cercate", info["summary"])
        self.assertIn("100 gia' analizzate nei giri precedenti", info["summary"])

    def test_over_budget_skipped_not_in_results(self):
        """Sopra budget: non in classifica/fuori parametri; lo slot va alla carta dopo."""
        popular = [
            {"futbin_id": 1, "slug": "cara", "name": "Cara", "revision": "Normal",
             "list_price": 25_000, "source": "futbin_popular"},
            {"futbin_id": 2, "slug": "ok", "name": "Ok", "revision": "Normal",
             "list_price": 22_000, "source": "futbin_popular"},
        ]

        def fake_sales(f, card, platform):
            # carta 1: target acquisto sopra budget; carta 2: ok
            if card["futbin_id"] == 1:
                return sold_series(90_000, 100_000)
            return sold_series(20_000, 26_000)

        with mock.patch.object(fs, "futbin_popular", return_value=popular), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False), \
                mock.patch.object(fs, "sales", side_effect=fake_sales), \
                mock.patch.object(fs, "player_details",
                                  side_effect=lambda f, c, p, *_: {"ea_id": c["futbin_id"], "rating": 85,
                                                               "trend_7d_pct": 0.0}), \
                mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(50_000, 100, platform="pc", top=2, delay=0,
                                    scout_mode="popular", min_sales_per_hour=0.1,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        ids = [r["futbin_id"] for r in results]
        self.assertNotIn(1, ids)
        self.assertIn(2, ids)
        self.assertTrue(all("sopra il budget" not in (r.get("note") or "") for r in results))
        self.assertGreaterEqual(info.get("skipped_budget", 0), 1)

    def test_trending_scout_uses_futgg_sales(self):
        card = {"futbin_id": -99, "ea_id": 99, "slug": "x", "name": "X", "revision": "Normal",
                "list_price": 20_000, "source": "futgg_trending"}
        used = {"futgg": False}

        def fake_sales(ea, platform):
            used["futgg"] = True
            return sold_series(19_000, 25_000), 0.0

        with mock.patch.object(fs, "scout_list_fill", return_value=[card]), \
                mock.patch.object(fs, "extra_sources_ok", return_value=False), \
                mock.patch.object(fs, "futgg_sales", side_effect=fake_sales), \
                mock.patch.object(fs, "market_timing", return_value=None):
            results, info = fs.scan(100_000, 100, platform="pc", top=1, delay=0,
                                    scout_mode="trending", min_sales_per_hour=0.1,
                                    filters={"min_price": 15_000, "max_price": 30_000})
        self.assertEqual(info["scout_mode"], "trending")
        self.assertTrue(used["futgg"])
        self.assertTrue(results)


if __name__ == "__main__":
    unittest.main()
