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
    def test_heartbeat_webapp_check_buy_vs_sell(self, _save):
        self.store.site_warn[1] = "una sola fonte"
        # fuori fase acquisto (regola spenta, nessuna carta posseduta): nessun controllo prezzo
        self.assertFalse(srv.handle_heartbeat({})["players"][0]["webapp_check"])
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 1000})
        # fase acquisto + siti on: niente priceCheck WA (solo sniping su buy_signal)
        self.assertFalse(srv.handle_heartbeat({})["players"][0]["webapp_check"])
        # carte da vendere: sempre Web App, anche con i siti accesi
        self.store.holdings[1] = 1
        self.assertTrue(srv.handle_heartbeat({})["players"][0]["webapp_check"])
        self.store.holdings.pop(1, None)
        self.store.set_settings({"site_prices": False})
        self.assertTrue(srv.handle_heartbeat({})["players"][0]["webapp_check"])

    def test_price_watched_only_buy_phase_or_owned(self):
        self.assertFalse(self.store.price_watched(1))
        self.store.save_rule({**self.store.rule(1), "simulate": 1})
        self.assertFalse(self.store.price_watched(1))  # simulazione senza regola attiva: ferma
        self.store.save_rule({**self.store.rule(1), "enabled": 1})
        self.assertTrue(self.store.price_watched(1))
        self.store.save_rule({**self.store.rule(1), "enabled": 0, "simulate": 0})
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
        self.store.set_settings({"target_refresh_h": 0})
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(1,'Test',90,?)", (time.time(),))
        self.store.save_rule({**self.store.rule(1), "enabled": 1, "max_buy": 10000, "sell_price": 14000})

    def tearDown(self):
        close_store(self.store)

    def _site(self, prices, ts=None):
        _, price, _ = site_prices.drop_outlier(prices)
        self.store.site[1] = {"price": price, "prices": prices, "ts": ts or time.time()}

    def test_watchlist_sorted_by_execution(self):
        """Prima i giocatori col mercato piu' vicino al max acquisto, poi senza prezzo, ultimi a regola off."""
        now = time.time()
        for pid, name in ((2, "Bravo"), (3, "Alfa"), (4, "Zulu")):
            self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(?,?,90,?)", (pid, name, now))
        self.store.save_rule({**self.store.rule(2), "enabled": 1, "max_buy": 10000, "sell_price": 14000})
        self.store.save_rule({**self.store.rule(4), "enabled": 1, "max_buy": 10000, "sell_price": 14000})
        self.store.site[1] = {"price": 13000, "prices": {"futgg": 13000}, "ts": now}  # +30%
        self.store.site[2] = {"price": 10500, "prices": {"futgg": 10500}, "ts": now}  # +5%
        order = [p["name"] for p in self.store.players()]
        self.assertEqual(order, ["Bravo", "Test", "Zulu", "Alfa"])  # Zulu senza prezzo, Alfa regola off
        p = self.store.players()[0]
        self.assertEqual((p["exec"]["phase"], p["exec"]["gap_pct"]), ("buy", 5.0))
        self.assertTrue(p["added_at"])

    def test_triggered_buy_sorted_before_other_active(self):
        """Trigger d'acquisto scattato: prima delle altre carte attive, anche di una vendita piu' vicina."""
        now = time.time()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(2,'Bravo',90,?)", (now,))
        self.store.save_rule({**self.store.rule(2), "enabled": 1, "max_buy": 10000, "sell_price": 14000})
        self.store.holdings[1] = 1
        self.store.site[1] = {"price": 14500, "prices": {"futgg": 14500}, "ts": now}  # vendita: -3,6%
        self.store.site[2] = {"price": 9800, "prices": {"futgg": 9800}, "ts": now}    # acquisto: -2%
        p = self.store.players()
        self.assertEqual([x["name"] for x in p], ["Bravo", "Test"])
        self.assertTrue(p[0]["exec"]["trig"])
        self.assertNotIn("trig", p[1]["exec"])

    def test_three_timers_by_gap(self):
        """Lontano: siti ogni 30 min. Entro 50%: siti ogni 5. Entro 5%: anche Web App ogni 3. Al max: trigger."""
        self._site({"futgg": 16000})                                     # +60%
        self.assertEqual((srv.buy_tier(1), self.store.price_every_min(1), srv.script_price_every_min(1)), (0, 30, 30))
        self._site({"futgg": 13000})                                     # +30%: timer 1
        self.assertEqual((srv.buy_tier(1), self.store.price_every_min(1)), (1, 5))
        self._site({"futgg": 10400})                                     # +4%: timer 2
        self.assertEqual((srv.buy_tier(1), srv.script_price_every_min(1)), (2, 3))
        self.assertFalse(srv.buy_signal(1))
        # BIN della Web App piu' recente dei siti e al max acquisto: basta lui per il trigger (timer 3)
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(1,?,?,0,'webapp')",
                     (time.time() + 1, 9900))
        self.assertTrue(srv.buy_signal(1))
        self.store.holdings[1] = 1                                       # posseduta: niente fasce d'acquisto
        self.assertEqual(srv.buy_tier(1), 0)

    def test_buy_signal_when_any_site_or_mean_at_max_buy(self):
        self.assertFalse(srv.buy_signal(1))                              # nessun dato dai siti
        self.assertEqual(srv.buy_signal_detail(1)[1], "nessun prezzo fresco")
        self._site({"futgg": 11000, "easysbc": 11500, "futbin": 12000})
        self.assertFalse(srv.buy_signal(1))                              # default 0: siti sopra il max, niente Web App
        self.store.set_settings({"snipe_near_pct": 50})
        self.assertTrue(srv.buy_signal(1))                               # entro snipe_near_pct (50%)
        self._site({"futgg": 15100, "easysbc": 15200, "futbin": 15500})
        self.assertFalse(srv.buy_signal(1))                              # oltre il 50% sopra il max
        self.assertIn("oltre soglia", srv.buy_signal_detail(1)[1])
        self.store.set_settings({"snipe_near_pct": 0})
        self._site({"futgg": 11000, "easysbc": 11500, "futbin": 12000})
        self.assertFalse(srv.buy_signal(1))                              # 0: solo con i siti al max
        self._site({"futgg": 9900, "easysbc": 11500, "futbin": 12000})   # basta una fonte
        self.assertTrue(srv.buy_signal(1))
        self._site({"futgg": 9900}, ts=time.time() - 3 * 3600)           # siti vecchi
        self.assertFalse(srv.buy_signal(1))
        # last_price fresco: fallback quando i siti sono stale (ripristina soglia default)
        self.store.set_settings({"snipe_near_pct": 50})
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(1,?,?,0,'webapp')",
                     (time.time(), 10500))
        self.assertTrue(srv.buy_signal(1))
        # gap live tipico ~32%: con 50% si cerca
        self.store.x("DELETE FROM prices WHERE player_id=1")
        self._site({"futgg": 13200})
        self.assertTrue(srv.buy_signal(1))
        self._site({"futgg": 9900}, ts=time.time() - 3 * 3600)           # siti stale
        self.store.x("DELETE FROM prices WHERE player_id=1")
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(1,?,?,0,'webapp')",
                     (time.time() - 3 * 3600, 10500))
        self.assertFalse(srv.buy_signal(1))                              # anche last_price troppo vecchio
        self._site({"futgg": 9900})
        self.store.save_rule({**self.store.rule(1), "enabled": 0})       # fuori fase acquisto
        self.assertFalse(srv.buy_signal(1))

    def test_sell_proposal_only_when_sites_reach_sell_price(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it1"))
        self._site({"futgg": 13000, "easysbc": 13200})
        self.assertEqual(srv.check_sell_signal(1), [])
        # max tocca il minimo, media ancora sotto: arma e aspetta (niente listino al floor)
        self._site({"futgg": 13000, "easysbc": 14100})
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertTrue(srv.trail_state(1))
        # mercato sotto il minimo: aspetta rimbalzo (punto 3)
        self._site({"futgg": 13000, "easysbc": 13200})
        self.assertEqual(srv.check_sell_signal(1), [])
        # rimbalzo sopra il minimo, poi pullback del 3% restando al/sopra il floor
        self._site({"futgg": 14500, "easysbc": 14500})
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 14000, "easysbc": 14000})  # -3,4% da 14500
        props = srv.check_sell_signal(1)
        self.assertEqual(len(props), 1)
        prop = self.store.proposal(props[0])
        self.assertEqual((prop["kind"], prop["item_id"], prop["sell_price"], prop["min_sell"]),
                         ("sell", "it1", 14000, 14000))
        self.assertEqual(srv.check_sell_signal(1), [])                   # proposta gia' aperta
        self.store.set_status(props[0], "failed", "prezzo reale sotto")
        self.assertEqual(len(srv.check_sell_signal(1)), 1)               # al segnale dopo si riprova

    def test_sell_waits_under_floor_then_sells_on_pullback_above_floor(self):
        """Punto 3 + Dempsey: sotto il minimo non lista al floor; vende sul pullback ancora al/sopra il minimo."""
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 45000, "it-dempsey"))
        self.store.save_rule({**self.store.rule(1), "sell_price": 55000, "max_buy": 48000})
        self._site({"futgg": 56000, "easysbc": 56000})  # sopra: arma trailing
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertEqual(srv.trail_state(1)[0]["peak"], 56000)
        self._site({"futgg": 57000, "easysbc": 50500})  # media sotto, max sopra → aspetta
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 54000, "easysbc": 53500})  # anche il max sotto → aspetta rimbalzo (no floor)
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertTrue(srv.trail_state(1))
        waits = self.store.q("SELECT reason FROM opp_log WHERE kind='sell_signal' AND reason LIKE '%aspetto rimbalzo%'")
        self.assertTrue(waits)
        self._site({"futgg": 56000, "easysbc": 56000})  # rimbalzo / nuovo picco
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 55000, "easysbc": 55000})  # -1,8% ma sotto stop 3% da 56000 → vende a 55000
        props = srv.check_sell_signal(1)
        self.assertEqual(len(props), 1)
        self.assertEqual(self.store.proposal(props[0])["sell_price"], 55000)

    def test_sell_follows_rise_and_sells_on_pullback(self):
        """Il prezzo di vendita e' il minimo: si segue il rialzo e si vende quando scende dal massimo."""
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it5"))
        self._site({"futgg": 14200, "easysbc": 14400})                   # sopra il minimo 14000: si aspetta
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 16000, "easysbc": 16200})                   # rialzo: nuovo massimo 16100
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertEqual(srv.trail_state(1)[0]["peak"], 16100)
        self._site({"futgg": 15800, "easysbc": 15800})                   # -1,9%: ancora dentro il 3%
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 15500, "easysbc": 15500})                   # -3,7%: si vende al prezzo del momento
        props = srv.check_sell_signal(1)
        prop = self.store.proposal(props[0])
        self.assertEqual((prop["sell_price"], prop["min_sell"]), (15500, 14000))
        self.store.set_status(props[0], "executing")
        srv.handle_result({"proposal_id": props[0], "ok": True, "item_id": "it5", "sell_price": 15750})
        self.assertEqual(srv.trail_state(1), [])

    def test_sell_max_wait_and_trail_off(self):
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it6"))
        self._site({"futgg": 15000, "easysbc": 15000})
        self.assertEqual(srv.check_sell_signal(1), [])
        self.store.x("UPDATE sell_trail SET armed_ts=?", (time.time() - 49 * 3600,))
        props = srv.check_sell_signal(1)                                  # attesa massima 48 h
        self.assertEqual(self.store.proposal(props[0])["sell_price"], 15000)
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it7"))
        self.store.set_settings({"sell_trail_pct": 0})                   # 0: vende subito al minimo, come prima
        props = srv.check_sell_signal(1)
        self.assertEqual(self.store.proposal(props[0])["sell_price"], 14000)

    def test_mine_on_top_and_sell_now(self):
        """Carte comprate e non vendute in cima alla watchlist, con prezzo attuale e profitto se vendute ora."""
        now = time.time()
        self.store.x("INSERT INTO players(id, name, rating, added_at) VALUES(2,'Alfa',90,?)", (now,))
        self.store.save_rule({**self.store.rule(2), "enabled": 1, "max_buy": 10000, "sell_price": 14000})
        self.store.site[2] = {"price": 10100, "prices": {"futgg": 10100}, "ts": now}
        self.assertEqual(srv.sell_now(1)[0], 409)                         # niente da vendere
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (now, "buy", 1, 10000, "it9"))
        self._site({"futgg": 12000, "easysbc": 12000})
        p = self.store.players()[0]
        self.assertEqual((p["id"], p["exec"]["group"], p["exec"]["held"]), (1, -1, True))
        c = p["my_cards"][0]
        self.assertEqual((c["market"], c["profit_now"]), (12000, srv.net_after_tax(12000) - 10000))
        code, res = srv.sell_now(1)
        self.assertEqual(code, 200)
        prop = self.store.proposal(res["proposals"][0])
        self.assertEqual((prop["status"], prop["sell_price"], prop["min_sell"]), ("approved", 12000, 10750))
        self.assertEqual(srv.sell_now(1)[0], 409)                         # gia' in corso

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

    def test_stop_loss_does_not_sell_through_a_gap(self):
        self.store.set_settings({"stop_loss_pct": 5})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 45000, "it-gap"))
        self._site({"futgg": 38000, "easysbc": 38000})  # -15%, lo stop del 5% è a 42750
        self.assertEqual(srv.check_sell_signal(1), [])
        self.assertFalse(self.store.q("SELECT 1 FROM proposals WHERE kind='sell'", one=True))
        # l'avviso dice quanto si perde vendendo ora, il pareggio e quando lo stop riprova da solo
        msg = self.store.q("SELECT msg FROM log WHERE msg LIKE 'Stop loss%' ORDER BY ts DESC", one=True)["msg"]
        self.assertIn("Vendendo ora a 38000 perdi 8900 dopo la tassa; pareggio a 47500", msg)
        self.assertIn("riprova da solo con il mercato a 41500", msg)

    def test_stop_loss_off_and_decimal_setting(self):
        self.store.set_settings({"stop_loss_pct": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 10000, "it3"))
        self._site({"futgg": 5000, "easysbc": 5000})
        self.assertEqual(srv.check_sell_signal(1), [])
        self.store.set_settings({"stop_loss_pct": 12.5})
        self.assertEqual(self.store.settings()["stop_loss_pct"], 12.5)

    def test_sell_prefers_fresh_webapp_over_site_cache(self):
        """S.site ancora fresco non deve battere un last_price WA più recente (P1 hybrid vendita)."""
        self.store.set_settings({"sell_trail_pct": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it-wa"))
        self._site({"futgg": 13000, "easysbc": 13200})  # sotto il minimo 14000: niente sell dai siti
        self.assertEqual(srv.check_sell_signal(1), [])
        # WA più recente sopra il minimo: sell_price_levels preferisce last_price
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(1,?,?,0,'webapp')",
                     (time.time(), 15500))
        props = srv.check_sell_signal(1)
        self.assertEqual(len(props), 1)
        prop = self.store.proposal(props[0])
        # trail off: vende al minimo della regola, non al picco WA
        self.assertEqual((prop["kind"], prop["item_id"], prop["sell_price"]), ("sell", "it-wa", 14000))

    def test_record_price_webapp_triggers_sell_signal(self):
        self.store.set_settings({"sell_trail_pct": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it-rec"))
        self.assertEqual(srv.check_sell_signal(1), [])
        srv.record_price(1, 15000, 2, "webapp")
        props = self.store.q("SELECT id, sell_price FROM proposals WHERE kind='sell' AND item_id='it-rec'")
        self.assertEqual(len(props), 1)
        self.assertEqual(props[0]["sell_price"], 14000)

    def test_sell_with_only_last_price_no_site(self):
        self.store.set_settings({"sell_trail_pct": 0})
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 9500, "it-lp"))
        self.store.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(1,?,?,0,'webapp')",
                     (time.time(), 14500))
        props = srv.check_sell_signal(1)
        self.assertEqual(len(props), 1)
        self.assertEqual(self.store.proposal(props[0])["sell_price"], 14000)

    def test_sell_site_last_price_keeps_multi_source_levels(self):
        """last_price dai siti non deve collassare max vs media (Dempsey via record_price)."""
        self.store.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                     (time.time(), "buy", 1, 45000, "it-dempsey2"))
        self.store.save_rule({**self.store.rule(1), "sell_price": 55000, "max_buy": 48000})
        self._site({"futgg": 56000, "easysbc": 56000})
        srv.record_price(1, 56000, 0, "siti")
        self.assertEqual(srv.check_sell_signal(1), [])
        self._site({"futgg": 57000, "easysbc": 50500})  # media sotto 55k, max ancora sopra
        srv.record_price(1, 53750, 0, "siti")
        self.assertEqual(srv.check_sell_signal(1), [])  # aspetta: site_levels, non il solo consenso
        self.assertTrue(srv.trail_state(1))


if __name__ == "__main__":
    unittest.main()
