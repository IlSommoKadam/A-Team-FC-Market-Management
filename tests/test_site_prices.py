"""Prezzo di consenso dei siti e segnali di compravendita, senza rete."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import json

import fcmarket_server as srv
import futbin_scan
import site_prices
from test_budget_and_proposals import close_store, fresh_store


class ConsensusTests(unittest.TestCase):
    def test_drops_farthest_source(self):
        self.assertEqual(site_prices.drop_outlier({"futgg": 3400, "easysbc": 3300, "futbin": 3600}),
                         ("futbin", 3350, 3.03))

    def test_no_drop_when_tied_or_two(self):
        self.assertEqual(site_prices.drop_outlier({"a": 1000, "b": 1000, "c": 1000})[0], None)
        self.assertEqual(site_prices.drop_outlier({"a": 1000, "b": 1200}), (None, 1100, 20.0))
        self.assertEqual(site_prices.drop_outlier({}), (None, None, None))

    def test_status(self):
        self.assertEqual(site_prices.card_status({"a": 1, "b": 1, "c": 1}, [], "market", None), "ok")
        self.assertEqual(site_prices.card_status({"a": 1}, [], "market", None), "parziale")
        self.assertEqual(site_prices.card_status({}, ["futgg"], "market", None), "estinta")
        self.assertEqual(site_prices.card_status({"a": 1}, [], "objective", None), "non_scambiabile")
        self.assertEqual(site_prices.card_status({}, [], None, None), "dati_mancanti")

    def test_futbin_page(self):
        page = 'x lowest-price-1">1,900,000</div> y lowest-price-1">2,670,000'
        self.assertEqual(site_prices.futbin_price(page), (1_900_000, 2_670_000))
        self.assertEqual(site_prices.futbin_price("niente"), (None, None))


class SiteCheckTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',90,?)", (time.time(),))

    def tearDown(self):
        close_store(self.store)

    def _check(self, prices, dropped=None, status="ok"):
        _, price, spread = site_prices.drop_outlier(prices)
        res = {"price": price, "prices": prices, "dropped": dropped, "spread_pct": spread, "status": status}
        with mock.patch.object(site_prices, "consensus", return_value=res):
            srv.site_price_check(1, fetcher=None)

    def test_agreeing_sites_set_price_rounded(self):
        self._check({"futgg": 3400, "easysbc": 3300, "futbin": 3600}, dropped="futbin")
        lp = self.store.last_price(1)
        self.assertEqual((lp["price"], lp["source"]), (3300, "siti"))
        self.assertNotIn(1, self.store.site_warn)

    def test_uncertain_sites_still_set_price_with_warning(self):
        # nessun ripiego sulla Web App: il prezzo dei siti vale comunque, con un avviso
        self._check({"futgg": 3000, "easysbc": 5000})
        self.assertIn("discordanti", self.store.site_warn[1])
        self.assertEqual(self.store.last_price(1)["price"], 4000)
        self._check({"easysbc": 3000}, status="parziale")
        self.assertEqual(self.store.site_warn[1], "una sola fonte")
        self.assertEqual(self.store.last_price(1)["price"], 3000)
        self._check({}, status="estinta")
        self.assertEqual(self.store.site_warn[1], "carta estinta sui siti")
        self.assertEqual(self.store.last_price(1)["price"], 3000)   # niente prezzo nuovo: resta l'ultimo
        self._check({"futgg": 3000, "easysbc": 3100})   # i siti tornano d'accordo: niente avviso
        self.assertNotIn(1, self.store.site_warn)

    @mock.patch.object(srv, "save_config")   # non toccare la config vera
    def test_heartbeat_never_asks_webapp_price_with_sites_on(self, _save):
        self.store.site_warn[1] = "una sola fonte"
        # fuori fase acquisto (regola spenta, nessuna carta posseduta): nessun controllo prezzo
        self.assertFalse(srv.handle_heartbeat({})["players"][0]["webapp_check"])
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 1000})
        # siti incerti: la Web App resta per la sola compravendita
        self.assertFalse(srv.handle_heartbeat({})["players"][0]["webapp_check"])
        self.store.set_settings({"site_prices": False})
        self.assertTrue(srv.handle_heartbeat({})["players"][0]["webapp_check"])

    def test_price_watched_only_buy_phase_or_owned(self):
        self.assertFalse(self.store.price_watched(1))
        self.store.save_rule({**self.store.rule(1), "simulate": 1})
        self.assertTrue(self.store.price_watched(1))
        self.store.save_rule({**self.store.rule(1), "simulate": 0})
        self.store.holdings[1] = 1   # posseduta: serve il prezzo per venderla
        self.assertTrue(self.store.price_watched(1))

    def test_shortlist_is_top_of_ranking(self):
        rows = [{"futbin_id": i, "ok": i < 3, "rank": i + 1} for i in range(30)]
        self.store.scan.update(results=rows)
        snap = srv.scan_snapshot(limit=srv.SHORTLIST)
        self.assertEqual([r["rank"] for r in snap["results"]], list(range(1, 11)))
        self.assertEqual(snap["ok_count"], 3)


class FakeFetcher:
    """Futbin finto: ricerca per nome e pagine giocatore, conta le richieste."""

    def __init__(self, search, pages):
        self.search, self.pages, self.paths = search, pages, []

    def get(self, path):
        self.paths.append(path)
        if path.startswith("/players/search?"):
            return json.dumps(self.search)
        fid = int(path.split("/player/")[1].split("/")[0])
        if fid not in self.pages:
            raise RuntimeError(f"404 {path}")
        return self.pages[fid]


def fb_hit(fid, rating, name="Test Uno"):
    return {"name": name, "version": "Gold", "position": "ST", "ratingSquare": {"rating": str(rating)},
            "location": {"url": f"/{futbin_scan.VERSION}/player/{fid}/test-uno"}}


def fb_page(ea_id, price):
    return f'<img src="/img/players/p{ea_id}.png"> lowest-price-1">{price:,}</div>'


class FutbinLookupTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(5001,'Test Uno',88,?)", (time.time(),))
        srv.S.log = lambda *a, **k: None   # niente notifiche dai test

    def tearDown(self):
        close_store(self.store)

    def _check(self, fetcher):
        with mock.patch.object(site_prices, "futgg_price", return_value=(3400, None)),                 mock.patch.object(site_prices, "easysbc_price", return_value=(3300, "market")):
            return srv.site_price_check(5001, fetcher)

    def test_added_by_name_gets_three_sources(self):
        # due versioni dello stesso nome: la prima (altra valutazione, altro ID EA) va scartata
        f = FakeFetcher([fb_hit(10, 91), fb_hit(11, 88)], {10: fb_page(9999, 50_000), 11: fb_page(5001, 3600)})
        r = self._check(f)
        self.assertEqual(set(r["prices"]), {"futgg", "easysbc", "futbin"})
        self.assertEqual(r["dropped"], "futbin")
        self.assertEqual(len(f.paths), 2)   # ricerca + pagina con la stessa valutazione, controllata per prima
        self.assertEqual(srv.futbin_card_for(5001)["futbin_id"], 11)
        # al controllo successivo l'ID salvato si riusa: una sola richiesta, la pagina del prezzo
        f2 = FakeFetcher([], {11: fb_page(5001, 3600)})
        self.assertIn("futbin", self._check(f2)["prices"])
        self.assertEqual(len(f2.paths), 1)

    def test_not_found_is_not_retried_soon(self):
        f = FakeFetcher([fb_hit(10, 88)], {10: fb_page(9999, 3600)})
        r = self._check(f)
        self.assertNotIn("futbin", r["prices"])
        self.assertIsNone(srv.futbin_card_for(5001))
        self._check(f)
        self.assertEqual(len(f.paths), 2)   # nessuna nuova ricerca entro FUTBIN_LOOKUP_RETRY

    def test_lookup_skipped_while_futbin_busy(self):
        f = FakeFetcher([fb_hit(11, 88)], {11: fb_page(5001, 3600)})
        with srv.FUTBIN_LOCK:   # una ricerca occasioni sta usando Futbin
            r = self._check(f)
        self.assertEqual(f.paths, [])
        self.assertNotIn("futbin", r["prices"])
        self.assertNotIn(5001, self.store.futbin_miss)   # si riprova al prossimo giro

    def test_notes_id_wins(self):
        self.store.x("UPDATE players SET notes='Futbin #77 Gold', futbin_id=11 WHERE id=5001")
        self.assertEqual(srv.futbin_card_for(5001)["futbin_id"], 77)

    def test_max_pages(self):
        hits = [fb_hit(i, 88) for i in range(20, 30)]
        f = FakeFetcher(hits, {i: fb_page(1, 1000) for i in range(20, 30)})
        self._check(f)
        self.assertEqual(len(f.paths), 1 + srv.FUTBIN_LOOKUP_PAGES)


class SiteSignalTests(unittest.TestCase):
    """La Web App cerca solo su segnale dei siti: comprare sotto il max acquisto, vendere sopra la vendita."""
    def setUp(self):
        self.store = fresh_store()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',90,?)", (time.time(),))
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 10000, "sell_price": 14000})

    def tearDown(self):
        close_store(self.store)

    def _site(self, prices, ts=None):
        _, price, _ = site_prices.drop_outlier(prices)
        self.store.site[1] = {"price": price, "prices": prices, "ts": ts or time.time()}

    def test_buy_signal_when_any_site_or_mean_at_max_buy(self):
        self.assertFalse(srv.buy_signal(1))                              # nessun dato dai siti
        self._site({"futgg": 11000, "easysbc": 11500, "futbin": 12000})
        self.assertFalse(srv.buy_signal(1))
        self._site({"futgg": 9900, "easysbc": 11500, "futbin": 12000})   # basta una fonte
        self.assertTrue(srv.buy_signal(1))
        self._site({"futgg": 9900}, ts=time.time() - 3 * 3600)           # dato vecchio: niente ricerche
        self.assertFalse(srv.buy_signal(1))
        self._site({"futgg": 9900})
        self.store.save_rule({**self.store.rule(1), "enabled": 0})       # fuori fase acquisto
        self.assertFalse(srv.buy_signal(1))

    def test_sell_proposal_only_when_sites_reach_sell_price(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it1"))
        self._site({"futgg": 13000, "easysbc": 13200})
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 13000, "easysbc": 14100})
        props = srv.check_sell_signal(1)
        self.assertEqual(len(props), 1)
        prop = self.store.proposal(props[0])
        self.assertEqual((prop["kind"], prop["item_id"], prop["sell_price"]), ("sell", "it1", 14000))
        self.assertEqual(srv.check_sell_signal(1), [])                   # proposta gia' aperta
        self.store.set_status(props[0], "failed", "prezzo reale sotto")
        self.assertEqual(len(srv.check_sell_signal(1)), 1)               # al segnale dopo si riprova

    def test_stop_loss_sells_at_real_price(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 10000, "it2"))
        self._site({"futgg": 9400, "easysbc": 9400})                     # -6%: sotto la soglia del 7,5%
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 8000, "easysbc": 9500, "futbin": 9200})     # una fonte bassa non basta
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 9200, "easysbc": 9200})                     # media -8%
        props = srv.check_sell_signal(1)
        prop = self.store.proposal(props[0])
        self.assertEqual((prop["stop_loss"], prop["sell_price"]), (1, 9200))
        # lo script vende un gradino sotto l'inserzione piu' bassa: si registra quel prezzo
        self.store.set_status(props[0], "executing")
        srv.handle_result({"proposal_id": props[0], "ok": True, "item_id": "it2", "sell_price": 8900})
        self.assertEqual(self.store.proposal(props[0])["sell_price"], 8900)
        self.assertEqual(self.store.q("SELECT price FROM trades WHERE kind='list'", one=True)["price"], 8900)

    def test_stop_loss_off_and_decimal_setting(self):
        self.store.set_settings({"stop_loss_pct": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 10000, "it3"))
        self._site({"futgg": 5000, "easysbc": 5000})
        self.assertEqual(srv.check_sell_signal(1), [])
        self.store.set_settings({"stop_loss_pct": 12.5})
        self.assertEqual(self.store.settings()["stop_loss_pct"], 12.5)


if __name__ == "__main__":
    unittest.main()
