#!/usr/bin/env python3
"""A-Team FC Market - server locale.

Fa da ponte tra lo userscript nella Web App EA (unico componente che parla con
il mercato) e l'app Android (notifiche + approvazioni). Conserva lo storico
prezzi, le regole di trading e le proposte di acquisto/vendita.

Solo libreria standard Python 3.9+. Avvio:  py fcmarket_server.py [--port 8765]
"""
import argparse
import csv
import io
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from html import unescape as html_unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import futbin_scan
import futgg_prices
import market_cycle
import market_drift
import player_card
import site_prices
import telegram_bot as tg
import tray
import updates

# Da .exe (PyInstaller): i dati stanno accanto all'eseguibile, la dashboard dentro il pacchetto.
FROZEN = getattr(sys, "frozen", False)
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
STATIC = os.path.join(getattr(sys, "_MEIPASS", BASE), "static")
USERSCRIPT_NAME = "a-team-fc-market.user.js"
LEGACY_USERSCRIPT_NAME = "fc27-market-a-team.user.js"  # vecchio URL: Tampermonkey delle installazioni esistenti controlla qui
_bundled_script_version = None


def bundled_userscript_version():
    """@version dello userscript servito da questo server (letto una volta: cambia solo con un aggiornamento)."""
    global _bundled_script_version
    if _bundled_script_version is None:
        try:
            with open(os.path.join(STATIC, USERSCRIPT_NAME), encoding="utf-8") as f:
                m = re.search(r"^// @version\s+(\S+)", f.read(4096), re.M)
            _bundled_script_version = m.group(1) if m else ""
        except OSError:
            _bundled_script_version = ""
    return _bundled_script_version


def userscript_info():
    """Versione servita e versione installata in Tampermonkey (ultima riferita dallo userscript, "" = mai visto)."""
    installed = S.script.get("version") or ""
    bundled = bundled_userscript_version()
    return {"bundled": bundled, "installed": installed, "url": "/" + USERSCRIPT_NAME,
            "outdated": bool(installed and bundled and updates.compare_version(installed, bundled) < 0)}
MAX_BODY = 8 * 1024 * 1024
DB_PATH = os.path.join(DATA, "market.db")
CONFIG_PATH = os.path.join(DATA, "config.json")
CARD_DIR = os.path.join(DATA, "cards")  # immagini delle carte scaricate
CARD_TTL = 12 * 3600  # le carte dinamiche cambiano: la scheda si riscarica dopo 12 ore
EA_TAX = 0.05

DEFAULT_SETTINGS = {
    "monitor_enabled": False,       # interruttore generale (dashboard / APK)
    # stop/avvia generale della compravendita (scheda Stato): spento, nessun acquisto ne' vendita,
    # ne' veri ne' simulati. Il monitoraggio e i prezzi continuano
    "trading_enabled": True,
    "search_delay_sec": 10,         # pausa minima tra due ricerche sul mercato
    "max_searches_per_hour": 150,   # tetto ricerche/ora (oltre lo script si ferma)
    # prezzo dai siti solo per i giocatori in fase acquisto (regola attiva o simulazione) o posseduti
    "price_check_every_min": 30,    # ogni quanto aggiornare il prezzo dei giocatori in fase acquisto
    "price_sell_check_every_min": 30,  # ... e quello delle carte possedute o in vendita (vendita, stop loss, trailing)
    # riavvio automatico della Web App (ricarica pagina + login se serve) ogni max dei due timer sopra
    "webapp_restart_auto": True,
    # prezzi watchlist da Futbin + fut.gg + EasySBC (server); la Web App controlla solo come ripiego
    "site_prices": True,
    "site_spread_max_pct": 15,      # oltre questa differenza tra le fonti il prezzo si segna come incerto
    "stop_loss_pct": 7.5,           # carta comprata: media dei siti sotto l'acquisto di tanto -> si vende (0 = spento)
    "stop_loss_enabled": True,      # interruttore dello stop loss (scheda Stato), la percentuale resta salvata
    # all'acquisto serve un prezzo vivo recente (i siti si aggiornano ogni price_check_every_min): se e' piu'
    # vecchio si tenta un refresh mirato, altrimenti niente auto-buy alla cieca
    "buy_price_fresh_sec": 600,
    # vendita al massimo (trailing take profit): il prezzo di vendita della regola e' il minimo, non l'obiettivo.
    # Arrivati li' non si vende: si segue il rialzo e si vende quando la media dei siti scende di tanto dal
    # massimo toccato (mai sotto il minimo). 0 = vende subito al prezzo di vendita, come prima
    "sell_trail_pct": 3.0,
    "sell_max_wait_h": 48,          # dopo tante ore dal primo segnale si vende comunque al prezzo del momento (0 = mai)
    # solo acquisto (carta da tenere in squadra): il prezzo della regola e' il massimo da cui si parte. Arrivati li'
    # non si compra: si segue il ribasso e si compra quando la media dei siti risale di tanto dal minimo toccato
    # (mai sopra il prezzo della regola). 0 = compra subito, come la compravendita
    "buy_trail_pct": 3.0,
    "buy_max_wait_h": 24,           # dopo tante ore dal primo segnale si compra comunque (0 = mai)
    # lo script mette in vendita un gradino sotto l'inserzione piu' bassa della Web App, fino a questa % sopra
    # il prezzo deciso: si vende per primi al prezzo piu' alto possibile (0 = esattamente al prezzo deciso)
    "sell_undercut_max_pct": 10,
    "snipe_scan_enabled": True,     # cerca occasioni sotto il max_buy delle regole
    # la Web App cerca quando i siti sono entro questa % sopra il max acquisto (0 = solo con i siti gia' al
    # max: i prezzi si seguono sui siti, la Web App entra solo a trigger scattato)
    "snipe_near_pct": 0,
    # fase acquisto a 3 velocita' (mercato rispetto al max acquisto della regola):
    # oltre price_near_pct: siti ogni price_check_every_min; entro price_near_pct: siti ogni price_near_every_min;
    # entro webapp_near_pct: anche la Web App ogni webapp_near_every_min (BIN reale, prima dei siti);
    # trigger scattato (buy_signal): ricerca occasioni Web App ogni buy_search_every_sec (+-25% casuale)
    "price_near_pct": 50,
    "price_near_every_min": 5,
    "webapp_near_pct": 5,
    "webapp_near_every_min": 3,
    "buy_search_every_sec": 45,
    "proposal_ttl_sec": 90,         # validita' di una proposta di acquisto
    "sell_proposal_ttl_sec": 1800,  # validita' di una proposta di vendita
    "max_coins_per_buy": 50000,     # max singolo acquisto: nessuna proposta ne' carta della ricerca sopra (0 = solo max totale)
    "max_buy_linked": False,        # max singolo acquisto = max totale (crediti - riserva - in corso), ignora la cifra sopra
    "daily_spend_limit": 200000,    # crediti spendibili al giorno
    # budget: crediti della Web App meno la riserva, meno gli acquisti gia' in corso
    "reserve_pct": 20,              # % dei crediti da non usare mai
    "min_trade_profit": 5000,       # profitto netto minimo per scambio (pochi scambi, profitto alto)
    # ricerca occasioni su Futbin
    "scan_buy_pct": 10,             # percentile delle vendite usato come prezzo d'acquisto
    "scan_sell_pct": 75,            # percentile delle vendite usato come prezzo di rivendita
    "scan_max_drop_7d": 10,         # esclude carte scese piu' di questa % in 7 giorni
    "entry_min_history_h": 24,      # niente acquisto durante le prime ore di price discovery
    "entry_trend_window_h": 12,     # finestra recente usata per verificare stabilita'/recupero
    "entry_max_drop_pct": 2.0,      # calo massimo tollerato nella finestra prima di sospendere gli acquisti
    # rendimento netto minimo (tassa EA inclusa, profitto / acquisto) per fascia di prezzo d'acquisto:
    # una carta e' nei parametri con almeno min_trade_profit e il rendimento della sua fascia.
    # Prezzo minimo della ricerca = profitto minimo / rendimento della prima fascia
    "scan_roi_band1_max": 100000,   # prima fascia: fino a questo prezzo
    "scan_roi_band1_pct": 10.0,
    "scan_roi_band2_max": 500000,   # seconda fascia: fino a questo prezzo
    "scan_roi_band2_pct": 7.5,
    "scan_roi_band3_pct": 5.0,      # oltre la seconda fascia
    "scan_top": 100,                # carte analizzate dalla ricerca candidati (classificate, short list di 10)
    # nessuna carta nuova nei parametri: la ricerca automatica estende subito a 2x, 3x... fino a questo multiplo
    # di scan_top, analizzando solo le carte successive (1 = niente estensione). Al ciclo dopo riparte da 1x
    "scan_extend_max": 10,
    # liquid/movers = lista mercato Futbin; popular = Futbin /popular;
    # trending = fut.gg pageviews; momentum = fut.gg momentum prezzo 24h (non = vendite/ora)
    "scan_scout_mode": "popular",
    "scan_auto_every_min": 240,     # ricerca candidati automatica ogni N minuti (0 = solo a mano)
    # a fine ricerca occasioni le carte nei parametri della short list entrano da sole in watchlist (come "Segui")
    "scan_auto_follow": False,
    # approvazione automatica (i limiti sopra valgono comunque); ogni regola puo' seguirla o forzarla
    "auto_buy": False,              # compra senza chiedere conferma
    "auto_sell": False,             # mette in vendita senza chiedere conferma
    # orario per l'auto: se uno o entrambi sono attivi, auto solo ±1h dall'ora consigliata (OR)
    "auto_timing_hub": False,       # usa Market timing Futbin (fascia/categoria)
    "auto_timing_personal": False,  # usa stima dalle vendite della carta
    # i prezzi FUT di norma scendono: calo atteso e controllo dei target dei giocatori in fase acquisto
    "price_drift_pct_day": 2,       # calo di base %/giorno (corretto da calendario e trend della carta)
    "wl_calendar": True,            # prima della Weekend League niente calo, a fine WL calo doppio
    "drift_hold_hours": 24,         # ore stimate tra acquisto e vendita
    "auto_retarget": True,          # abbassa da solo vendita e max acquisto quando il mercato scende
    # rivalida periodicamente max acquisto/vendita dai percentili delle vendite (stessi settings della ricerca).
    # Il piano resta attivo: si rivedono solo i target. 0 = solo auto_retarget sui siti, niente rivalidazione Futbin
    "target_refresh_h": 1,
    # mercato salito troppo dai target: comprerebbe solo con un crollo improvviso, e la rivendita non renderebbe
    "rise_stop_pct": 10,            # ferma la fase acquisto se il mercato sale di questa % da quando i target sono fissati (0 = no)
    # carte in Bloccata col mercato oltre la vendita stimata della regola: escono da sole dalla watchlist
    "blocked_autoremove": True,
    "blocked_remove_pct": 5,        # margine % oltre la vendita stimata prima di toglierle
    # stesso avviso o proposta per lo stesso giocatore gia' notificato: niente nuova notifica (APK, Telegram)
    # per tante ore, salvo prezzo migliore; resta nel registro e tra le proposte (0 = notifica sempre)
    "notify_repeat_hours": 24,
    # ciclo settimanale (regole con "Ciclo settimanale"): le carte Heroes/TOTW gia' uscite da una settimana
    # toccano il minimo tra mercoledi' notte e giovedi' mattina e risalgono verso la Weekend League.
    # Giorni 0 = lunedi' ... 6 = domenica, ore locali del server.
    "cycle_enabled": False,         # globale: ogni regola puo' seguirlo o forzarlo (rules.cycle -1/0/1)
    "cycle_buy_day": 2,             # finestra acquisto: mercoledi'
    "cycle_buy_hour": 22,           # dalle 22:00
    "cycle_buy_hours": 10,          # per 10 ore (fino a giovedi' 08:00)
    "cycle_sell_day": 5,            # finestra vendita: sabato
    "cycle_sell_hour": 10,          # dalle 10:00
    "cycle_sell_hours": 2,          # per 2 ore; nell'ultima ora si vende al prezzo del momento se in utile
    "cycle_rise_pct": 8.0,          # rialzo atteso senza storico sufficiente (lordo, prima della tassa)
    "cycle_min_profit": 1500,       # profitto netto minimo per scambio del ciclo
    # simulazione globale, separata per modalita': stessi controlli, nessun acquisto vero, solo notifiche.
    # Ogni regola puo' seguirla o forzarla (rules.simulate -1/0/1)
    "sim_classic": False,           # regole classiche (sniping sotto il max acquisto)
    "sim_cycle": False,             # regole col ciclo settimanale
    # storico orario Futbin delle carte trovate dalle ricerche e della watchlist (serve a validare il ciclo)
    "hist_enabled": True,
    "hist_every_h": 12,             # ogni carta si riscarica ogni N ore (Futbin da' gli ultimi 7 giorni)
    "hist_max_cards": 120,          # carte seguite al massimo (le viste piu' di recente)
    "opplog_days": 180,             # registro occasioni: giorni conservati
    "prices_retention_days": 180,   # serie prezzi locali; conserva comunque l'ultimo punto di ogni carta
    "log_retention_days": 365,      # registro testuale
    "hist_retention_days": 400,     # storico orario Futbin
    "executing_timeout_sec": 600,   # comando ritirato ma senza esito: diventa incerto e non blocca il budget
    # rimbalzo: seconda corsia. Compra un calo sotto la mediana delle vendite e rivende
    # a quella mediana, senza trailing. Non sostituisce lo sniping classico né il ciclo.
    "dip_enabled": False,           # interruttore: segue e compra. Con spento i target non si toccano
    "dip_pct": 8.0,                 # ribasso minimo sotto la mediana (il 6% non copre la tassa)
    "dip_min_profit": 1200,         # profitto netto minimo di questa corsia
    "dip_min_sph": 8.0,             # vendite/ora minime (carta liquida)
    "dip_max_drop_pct": 10.0,       # se nelle ore di lookback il prezzo è già sceso così, non si compra
    "dip_lookback_h": 24,           # ore della mediana e del controllo calo
    "dip_near_pct": 3.0,            # la Web App cerca solo se il vivo è entro questa % sopra il buy
    "dip_slots": 8,                 # carte seguite in automatico, ricalcolate a ogni ricerca
    "dip_max_open": 1,              # posizioni aperte insieme (il budget ne regge una)
}

SAFE_AUTO_SETTINGS = {
    "trading_enabled": False,
    "auto_buy": False,
    "auto_sell": False,
    "sim_classic": True,
    "sim_cycle": True,
    "monitor_enabled": True,
    "auto_timing_hub": True,
    "auto_timing_personal": True,
    "stop_loss_enabled": False,
    "blocked_autoremove": True,
    "prices_retention_days": 180,
    "log_retention_days": 365,
    "hist_retention_days": 400,
    "opplog_days": 180,
    "executing_timeout_sec": 600,
    "entry_min_history_h": 24,
    "entry_trend_window_h": 12,
    "entry_max_drop_pct": 2.0,
}

def max_single(st):
    """Tetto per singolo acquisto; 0 = nessuno oltre il max totale (collegato o cifra 0)."""
    return 0 if st["max_buy_linked"] else st["max_coins_per_buy"]


def scan_roi_bands(st):
    """Rendimenti minimi per fascia di prezzo d'acquisto, dalle impostazioni, nel formato di futbin_scan."""
    return ((st["scan_roi_band1_max"], st["scan_roi_band1_pct"] / 100),
            (st["scan_roi_band2_max"], st["scan_roi_band2_pct"] / 100),
            (None, st["scan_roi_band3_pct"] / 100))


AUTO_INHERIT = -1  # valore di rules.auto_buy / auto_sell: segue l'impostazione globale (0 = no, 1 = si')
# rules.auto_timing: -1 segue i due interruttori globali; altrimenti bit 1 = orario Futbin, bit 2 = orario carta
# (0 = nessun orario: l'auto agisce a qualsiasi ora, 3 = entrambi in OR)
TIMING_HUB, TIMING_PERSONAL = 1, 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS players(
    id INTEGER PRIMARY KEY, name TEXT, rating INTEGER, added_at REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS prices(
    id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER, ts REAL, price INTEGER, listings INTEGER);
CREATE INDEX IF NOT EXISTS ix_prices ON prices(player_id, ts);
CREATE TABLE IF NOT EXISTS rules(
    player_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, max_buy INTEGER DEFAULT 0,
    sell_price INTEGER DEFAULT 0, min_profit INTEGER DEFAULT 0, max_holding INTEGER DEFAULT 1,
    list_duration INTEGER DEFAULT 3600, auto_buy INTEGER DEFAULT -1, auto_sell INTEGER DEFAULT -1,
    simulate INTEGER DEFAULT -1, auto_timing INTEGER DEFAULT -1);
CREATE TABLE IF NOT EXISTS proposals(
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, player_id INTEGER, status TEXT,
    price INTEGER, sell_price INTEGER, expected_profit INTEGER, trade_id TEXT, item_id TEXT,
    created REAL, expires REAL, updated REAL, message TEXT, parent_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_prop_status ON proposals(status);
CREATE TABLE IF NOT EXISTS trades(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, player_id INTEGER,
    price INTEGER, item_id TEXT, proposal_id INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, level TEXT, msg TEXT);
CREATE INDEX IF NOT EXISTS ix_log_ts ON log(ts);
CREATE TABLE IF NOT EXISTS playerdb(id INTEGER PRIMARY KEY, name TEXT, rating INTEGER);
CREATE TABLE IF NOT EXISTS cards(id INTEGER PRIMARY KEY, ts REAL, data TEXT);
CREATE TABLE IF NOT EXISTS searches(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, filters TEXT, repeat_min INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS timing(
    player_id INTEGER PRIMARY KEY, hub TEXT, personal TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS targets(player_id INTEGER PRIMARY KEY, data TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS notified(key TEXT PRIMARY KEY, ts REAL, price INTEGER);
CREATE TABLE IF NOT EXISTS hist_cards(
    futbin_id INTEGER PRIMARY KEY, slug TEXT, name TEXT, revision TEXT, rating INTEGER, ea_id INTEGER,
    category TEXT, first_seen REAL, last_seen REAL, last_fetch REAL, error TEXT);
CREATE INDEX IF NOT EXISTS ix_hist_cards_ea ON hist_cards(ea_id);
CREATE TABLE IF NOT EXISTS hist(futbin_id INTEGER, ts INTEGER, price INTEGER, PRIMARY KEY(futbin_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS opp_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, player_id INTEGER, futbin_id INTEGER, name TEXT,
    revision TEXT, price INTEGER, sell INTEGER, profit INTEGER, ok INTEGER, reason TEXT, data TEXT,
    candidates INTEGER, analyzed INTEGER, scan_top INTEGER, list_pages INTEGER, page_cap INTEGER,
    list_end INTEGER, min_price INTEGER, max_price INTEGER, extra_candidates INTEGER, requests INTEGER);
CREATE INDEX IF NOT EXISTS ix_opp ON opp_log(kind, ts);
CREATE INDEX IF NOT EXISTS ix_opp_player ON opp_log(player_id);
CREATE TABLE IF NOT EXISTS sim_trades(
    id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER, trade_id TEXT, status TEXT,
    buy_ts REAL, buy_price INTEGER, sell_price INTEGER, sold_ts REAL, profit INTEGER);
CREATE TABLE IF NOT EXISTS sell_trail(
    key TEXT PRIMARY KEY, player_id INTEGER, floor INTEGER, armed_ts REAL, peak INTEGER, peak_ts REAL, last INTEGER);
CREATE TABLE IF NOT EXISTS sell_at(
    player_id INTEGER PRIMARY KEY, price INTEGER, mode TEXT, ts REAL, note TEXT);
CREATE TABLE IF NOT EXISTS club(id INTEGER PRIMARY KEY, ts REAL, data TEXT);
CREATE TABLE IF NOT EXISTS buy_trail(
    player_id INTEGER PRIMARY KEY, ceiling INTEGER, armed_ts REAL, low INTEGER, low_ts REAL, last INTEGER,
    fired_ts REAL);
CREATE TABLE IF NOT EXISTS flip_plan(
    player_id INTEGER PRIMARY KEY, sell_mode TEXT, sell_price INTEGER, ts REAL);
"""
TIMING_HUB_KEYS = ("cheapest_hour", "cheapest_day", "dearest_hour", "dearest_day")
TIMING_PERSONAL_KEYS = ("personal_cheapest_hour", "personal_cheapest_day",
                        "personal_dearest_hour", "personal_dearest_day", "personal_samples")
AUTO_TIMING_SLACK_H = 1  # tolleranza ore sull'orario consigliato per l'auto
SHORTLIST = 10  # candidati mostrati: i primi della classifica, completati con i fuori parametri
SEARCH_GENERAL = 0  # la ricerca generale (impostazioni globali) e' S.scan: la usano anche APK e /api/scan
FUTBIN_LOCK = threading.Lock()  # una ricerca Futbin alla volta, le altre aspettano in coda
FUTBIN_LOOKUP_PAGES = 4  # pagine Futbin al massimo per trovare la carta di un giocatore aggiunto per nome/ID
FUTBIN_LOOKUP_RETRY = 24 * 3600  # carta non trovata su Futbin: si riprova dopo un giorno
RESTART_MIN_USERSCRIPT = "1.2.39"  # prima versione dello userscript che riavvia la Web App su richiesta
RESTART_RESEND = 90  # riavvio chiesto e la pagina non si e' ricaricata: si richiede allo script dopo 90 s
RESTART_TIMEOUT = 600  # dopo 10 minuti senza ricarica la richiesta decade
RESTART_MIN_EVERY = 15  # riavvio automatico al massimo ogni 15 minuti, anche con timer piu' corti
CLUB_MIN_USERSCRIPT = "1.2.21"  # prima versione dello userscript che legge tutto il club
CLUB_SCAN_RESEND = 180  # lettura del club chiesta e non ancora arrivata: si richiede allo script dopo 3 minuti
CLUB_SCAN_TIMEOUT = 900  # dopo 15 minuti senza risposta la richiesta decade
CLUB_SITE_FRESH = 3 * 3600  # prezzo di consenso dei siti (giocatori in watchlist) ancora valido per la scheda Club
OPTIONS_TTL = 12 * 3600  # valori dei filtri (campionati, versioni...) riletti da Futbin dopo 12 ore
# ricerche col giocatore scelto: in watchlist con una regola dedicata, niente ricerca su Futbin.
# flip = compravendita manuale: compra come solo acquisto / acquista ora, poi vende come "Vendi" sulla carta
SINGLE_MODES = ("keep", "now", "sell", "flip")
FLIP_BUY = ("trail", "now")  # segue il ribasso e compra alla risalita / compra la prima inserzione a <= prezzo
FLIP_SELL = ("trail", "value", "now")  # vendita automatica dal minimo / al valore / subito al mercato


# --------------------------------------------------------------------------- prezzi FUT
def price_step(p):
    if p < 1000:
        return 50
    if p < 10000:
        return 100
    if p < 50000:
        return 250
    if p < 100000:
        return 500
    return 1000


def round_price(p):
    s = price_step(p)
    return max(150, int(p // s * s))


def step_down(p):
    return round_price(p - 1)


def net_after_tax(p):
    return int(p * (1 - EA_TAX))


# --------------------------------------------------------------------------- stato
def new_run():
    return {"running": False, "queued": False, "cancel": False, "progress": "", "started": 0, "finished": 0,
            "results": [], "info": {}, "error": "", "budget": None, "min_profit": None}


class Store:
    def __init__(self, path):
        os.makedirs(DATA, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(rules)")}
        for c in ("auto_buy", "auto_sell"):  # database creati prima dell'approvazione automatica
            if c not in cols:
                self.db.execute(f"ALTER TABLE rules ADD COLUMN {c} INTEGER DEFAULT {AUTO_INHERIT}")
        if "simulate" not in cols:  # database creati prima della simulazione
            self.db.execute("ALTER TABLE rules ADD COLUMN simulate INTEGER DEFAULT 0")
        if "auto_timing" not in cols:  # database creati prima dell'orario auto per carta
            self.db.execute(f"ALTER TABLE rules ADD COLUMN auto_timing INTEGER DEFAULT {AUTO_INHERIT}")
        if "cycle" not in cols:  # database creati prima del ciclo settimanale
            self.db.execute("ALTER TABLE rules ADD COLUMN cycle INTEGER DEFAULT 0")
        if "keep" not in cols:  # 1.9.27: solo acquisto, carta da tenere in squadra (niente vendita)
            self.db.execute("ALTER TABLE rules ADD COLUMN keep INTEGER DEFAULT 0")
        if "dip" not in cols:  # 1.9.28: rimbalzo. 0 sulle regole già presenti, così non diventano rimbalzo
            self.db.execute("ALTER TABLE rules ADD COLUMN dip INTEGER DEFAULT 0")
        if "sell_only" not in cols:  # solo vendita: carta della rosa, niente acquisto
            self.db.execute("ALTER TABLE rules ADD COLUMN sell_only INTEGER DEFAULT 0")
        if "buy_now" not in cols:  # acquista ora: solo acquisto senza seguire il ribasso
            self.db.execute("ALTER TABLE rules ADD COLUMN buy_now INTEGER DEFAULT 0")
        scols = {r[1] for r in self.db.execute("PRAGMA table_info(searches)")}
        for c, ddl in (("player", "TEXT"), ("mode", "TEXT DEFAULT 'trade'"), ("keep_price", "INTEGER DEFAULT 0"),
                       ("sell_price", "INTEGER DEFAULT 0"), ("item_type", "TEXT DEFAULT 'player'"),
                       ("ea_filters", "TEXT"), ("active", "INTEGER DEFAULT 0"),
                       ("flip_buy", "TEXT DEFAULT 'trail'"), ("flip_sell", "TEXT DEFAULT 'trail'")):
            if c not in scols:  # giocatore scelto (carta), modalita' compravendita, solo acquisto o solo vendita
                self.db.execute(f"ALTER TABLE searches ADD COLUMN {c} {ddl}")
        if "source" not in {r[1] for r in self.db.execute("PRAGMA table_info(prices)")}:
            self.db.execute("ALTER TABLE prices ADD COLUMN source TEXT DEFAULT 'webapp'")
        if "futbin_id" not in {r[1] for r in self.db.execute("PRAGMA table_info(players)")}:
            self.db.execute("ALTER TABLE players ADD COLUMN futbin_id INTEGER")  # trovato in automatico
        if "stop_loss" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            self.db.execute("ALTER TABLE proposals ADD COLUMN stop_loss INTEGER DEFAULT 0")  # vendita in perdita
        if "silent" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            self.db.execute("ALTER TABLE proposals ADD COLUMN silent INTEGER DEFAULT 0")  # gia' notificata: niente push
        if "min_sell" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            self.db.execute("ALTER TABLE proposals ADD COLUMN min_sell INTEGER DEFAULT 0")  # vendita: mai sotto
        if "search_id" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            # acquisto da una ricerca Web App (allenatori, oggetti club, consumabili): niente regola in watchlist
            self.db.execute("ALTER TABLE proposals ADD COLUMN search_id INTEGER")
        if "push" not in {r[1] for r in self.db.execute("PRAGMA table_info(log)")}:
            self.db.execute("ALTER TABLE log ADD COLUMN push INTEGER DEFAULT 0")  # avviso notificato (Telegram, APK)
        # Le versioni precedenti potevano contabilizzare due volte lo stesso risultato HTTP.
        self.db.execute("DELETE FROM trades WHERE proposal_id IS NOT NULL AND id NOT IN "
                        "(SELECT MIN(id) FROM trades WHERE proposal_id IS NOT NULL GROUP BY proposal_id)")
        self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_trades_proposal "
                        "ON trades(proposal_id) WHERE proposal_id IS NOT NULL")
        # colonne diagnostiche ricerca occasioni (CSV / analisi perche' non si arriva a scan_top)
        opp_cols = {r[1] for r in self.db.execute("PRAGMA table_info(opp_log)")}
        for c in ("candidates", "analyzed", "scan_top", "list_pages", "page_cap", "list_end",
                  "min_price", "max_price", "extra_candidates", "requests"):
            if c not in opp_cols:
                self.db.execute(f"ALTER TABLE opp_log ADD COLUMN {c} INTEGER")
        # 1.8.35: controllo prezzi da 15 a 30 minuti (ora solo giocatori in acquisto); una volta sola
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_check30'").fetchone():
            self.db.execute("UPDATE settings SET value='30' WHERE key='price_check_every_min' AND value='15'")
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_check30', 'true')")
        # sniping: 15/25% lasciava buy_signal sempre falso (gap siti tipici 30%+ sul max_buy percentile)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_snipe50'").fetchone():
            row = self.db.execute("SELECT value FROM settings WHERE key='snipe_near_pct'").fetchone()
            if row and json.loads(row[0]) in (15, 25):
                self.db.execute("UPDATE settings SET value=? WHERE key='snipe_near_pct'",
                                (json.dumps(50),))
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_snipe50', 'true')")
        # 1.10.8: col raggio al 50% la Web App cercava di continuo carte lontane dal max (403 di EA sugli acquisti)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_snipe0'").fetchone():
            self.db.execute("UPDATE settings SET value='0' WHERE key='snipe_near_pct'")
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_snipe0', 'true')")
        # 1.9.10: ciclo settimanale anche globale; le regole senza ciclo passano a "come globale" (spento)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_cycle_inherit'").fetchone():
            self.db.execute(f"UPDATE rules SET cycle={AUTO_INHERIT} WHERE cycle=0 OR cycle IS NULL")
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_cycle_inherit', 'true')")
        # 1.9.17: simulazione anche globale (classico/ciclo). Prima una regola simulata era spenta (enabled=0) e
        # attiva solo come simulazione: ora "attiva" e' enabled, e simulate dice come (-1 = come globale)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_sim_inherit'").fetchone():
            self.db.execute("UPDATE rules SET enabled=1 WHERE simulate=1")
            self.db.execute(f"UPDATE rules SET simulate={AUTO_INHERIT} WHERE simulate=0 OR simulate IS NULL")
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_sim_inherit', 'true')")
        # 1.9.46: rivalida classica ogni 1h (ex default 12h troppo lungo)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_refresh1h'").fetchone():
            row = self.db.execute("SELECT value FROM settings WHERE key='target_refresh_h'").fetchone()
            if row and json.loads(row[0]) == 12:
                self.db.execute("UPDATE settings SET value=? WHERE key='target_refresh_h'", (json.dumps(1),))
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_refresh1h', 'true')")
        self.db.commit()
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.version = 1
        self.script = {"last_seen": 0, "coins": None, "searches_hour": 0, "status": "", "paused_reason": ""}
        self.mobile = {"last_seen": 0}
        self.holdings = {}  # player_id -> numero carte possedute (da tradepile/unassigned)
        self.listing_exp = {}  # item_id -> ora di scadenza dell'inserzione attiva (lista trasferimenti letta dallo script)
        self.club_asked = {}  # player_id -> ora dell'ultima verifica rosa chiesta allo script (solo vendita)
        self.club_req = {"asked": 0, "sent": 0, "error": ""}  # lettura completa del club (scheda Club)
        self.restart_req = {"asked": 0, "sent": 0}  # riavvio della Web App chiesto da APK/dashboard
        self.site = {}  # player_id -> ultimo prezzo di consenso dei siti (site_prices.consensus)
        self.site_warn = {}  # player_id -> perche' il prezzo dei siti e' incerto o manca (solo avviso)
        self.futbin_miss = {}  # player_id -> ora dell'ultima ricerca dell'ID Futbin andata a vuoto
        self._signal_log = {}  # player_id -> ((ok, reason), ts) throttle registro kind=signal
        self._trail_log = {}  # trail key -> ((event, detail), ts) throttle log/opp sell_signal
        self.scan = new_run()
        self.runs = {}  # id ricerca specifica -> stato come self.scan
        self.options = {"ts": 0, "data": None}
        self.started_at = time.time()

    # ---- ricerche specifiche
    def search(self, sid):
        r = self.q("SELECT * FROM searches WHERE id=?", (sid,), one=True)
        if r:
            r["filters"] = json.loads(r["filters"] or "{}")
            r["player"] = json.loads(r["player"]) if r.get("player") else None
            r["mode"] = r.get("mode") or "trade"
            r["item_type"] = r.get("item_type") or "player"
            r["ea_filters"] = json.loads(r["ea_filters"]) if r.get("ea_filters") else {}
        return r

    def searches(self):
        out = self.q("SELECT * FROM searches ORDER BY id")
        for r in out:
            r["filters"] = json.loads(r["filters"] or "{}")
            r["player"] = json.loads(r["player"]) if r.get("player") else None
            r["mode"] = r.get("mode") or "trade"
            r["item_type"] = r.get("item_type") or "player"
            r["ea_filters"] = json.loads(r["ea_filters"]) if r.get("ea_filters") else {}
        return out

    def run_state(self, sid):
        return self.scan if not sid else self.runs.setdefault(sid, new_run())

    # ---- util
    def q(self, sql, args=(), one=False):
        with self.lock:
            cur = self.db.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()]
        return (rows[0] if rows else None) if one else rows

    def x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.lastrowid

    def bump(self):
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def wait(self, since, timeout):
        end = time.time() + min(max(timeout, 0), 30)
        with self.cond:
            while self.version <= since and not DRAIN.stopping.is_set():
                left = end - time.time()
                if left <= 0:
                    break
                self.cond.wait(left)
            return self.version

    def repeat_notice(self, key, price=None, better=None):
        """True se per questa chiave (tipo + giocatore) una notifica e' gia' partita nelle ultime
        notify_repeat_hours ore; altrimenti la registra. better(vecchio, nuovo): un prezzo migliore notifica."""
        hours = self.settings()["notify_repeat_hours"]
        now = time.time()
        with self.lock:
            old = self.q("SELECT ts, price FROM notified WHERE key=?", (key,), one=True)
            if hours and old and now - old["ts"] < hours * 3600 and not (
                    better and price is not None and old["price"] is not None and better(old["price"], price)):
                return True
            self.x("INSERT OR REPLACE INTO notified(key, ts, price) VALUES(?,?,?)", (key, now, price))
        return False

    def log(self, msg, level="info", notify=True, key=None):
        """key: avviso legato a un giocatore; se gia' notificato di recente resta solo nel registro."""
        if level == "alert" and key and self.repeat_notice(key):
            level = "info"
        # push: stessi avvisi su Telegram e popup dell'APK (notify=False resta solo nel registro)
        push = level == "alert" and notify
        self.x("INSERT INTO log(ts, level, msg, push) VALUES(?,?,?,?)", (time.time(), level, msg, int(push)))
        print(time.strftime("%H:%M:%S"), level.upper(), msg, flush=True)
        if push:
            tg.notify_alert(msg)
        self.bump()

    # ---- settings
    def settings(self):
        s = dict(DEFAULT_SETTINGS)
        stored = {r["key"]: json.loads(r["value"]) for r in self.q("SELECT key, value FROM settings")}
        for k, v in stored.items():
            if k in s:
                s[k] = v
        if "scan_auto_every_min" not in stored and "scan_auto_every_h" in stored:  # valore salvato in ore
            s["scan_auto_every_min"] = int(round(float(stored["scan_auto_every_h"]) * 60))
        s["scan_auto_every_h"] = round(s["scan_auto_every_min"] / 60, 2)  # per le APK vecchie, in ore
        return s

    def set_settings(self, data):
        if "scan_auto_every_h" in data and "scan_auto_every_min" not in data:  # APK vecchie: ore
            data = dict(data, scan_auto_every_min=round(float(data["scan_auto_every_h"]) * 60))
        if "trading_enabled" in data and bool(data["trading_enabled"]) != self.settings()["trading_enabled"]:
            self.trading_switched(bool(data["trading_enabled"]))
        for k, v in data.items():
            if k not in DEFAULT_SETTINGS:
                continue
            ref = DEFAULT_SETTINGS[k]
            if isinstance(ref, bool):
                v = bool(v)
            elif isinstance(ref, float):
                v = round(float(v), 2)
            elif isinstance(ref, str):
                v = str(v).strip()
                if k == "scan_scout_mode" and v not in (
                        "liquid", "movers", "popular", "trending", "momentum"):
                    v = "popular"
            else:
                v = int(v)
            if k in ("reserve_pct", "scan_buy_pct", "scan_sell_pct", "scan_max_drop_7d", "rise_stop_pct",
                     "blocked_remove_pct"):
                v = max(0, min(100, v))
            if k == "notify_repeat_hours":
                v = max(0, min(720, v))
            if k == "price_drift_pct_day":
                v = max(0, min(20, v))
            if k == "drift_hold_hours":
                v = max(1, min(168, v))
            if k == "site_spread_max_pct":
                v = max(1, min(100, v))
            if k == "stop_loss_pct":
                v = max(0.0, min(50.0, v))
            if k == "buy_price_fresh_sec":
                v = max(60, min(3600, int(v)))
            if k == "target_refresh_h":
                v = max(0, min(72, int(v)))
            if k == "sell_trail_pct":
                v = max(0.0, min(30.0, v))
            if k == "sell_max_wait_h":
                v = max(0, min(336, v))
            if k == "buy_trail_pct":
                v = max(0.0, min(30.0, v))
            if k == "buy_max_wait_h":
                v = max(0, min(336, v))
            if k == "sell_undercut_max_pct":
                v = max(0, min(50, v))
            if k in ("scan_roi_band1_pct", "scan_roi_band2_pct", "scan_roi_band3_pct"):
                v = max(0.5, min(100.0, v))
            if k in ("scan_roi_band1_max", "scan_roi_band2_max"):
                v = max(1000, min(15_000_000, v))
            if k == "scan_top":
                v = max(1, min(futbin_scan.MAX_TOP, v))
            if k == "scan_extend_max":
                v = max(1, min(10, v))
            if k == "snipe_near_pct":
                v = max(0, min(100, v))
            if k == "scan_auto_every_min":  # minimo 6 minuti: il ciclo controlla una volta al minuto
                v = 0 if v <= 0 else max(6, min(4320, v))
            if k in ("price_near_pct", "webapp_near_pct"):
                v = max(0, min(100, v))
            if k == "buy_search_every_sec":
                v = max(15, min(3600, v))
            if k in ("price_check_every_min", "price_sell_check_every_min", "price_near_every_min",
                     "webapp_near_every_min"):
                v = max(1, min(1440, v))
            if k in ("cycle_buy_day", "cycle_sell_day"):
                v = max(0, min(6, v))
            if k in ("cycle_buy_hour", "cycle_sell_hour"):
                v = max(0, min(23, v))
            if k in ("cycle_buy_hours", "cycle_sell_hours"):
                v = max(1, min(72, v))
            if k == "cycle_rise_pct":
                v = max(0.5, min(50.0, v))
            if k == "hist_every_h":
                v = max(1, min(72, v))
            if k == "hist_max_cards":
                v = max(0, min(500, v))
            if k == "opplog_days":
                v = max(7, min(3650, v))
            if k in ("prices_retention_days", "log_retention_days", "hist_retention_days"):
                v = 0 if v <= 0 else max(7, min(3650, v))
            if k == "executing_timeout_sec":
                v = max(120, min(86400, v))
            if k in ("entry_min_history_h", "entry_trend_window_h"):
                v = max(1, min(168, v))
            if k == "entry_max_drop_pct":
                v = max(0.0, min(25.0, v))
            if k == "dip_pct":
                v = max(5.0, min(25.0, v))
            if k == "dip_min_profit":
                v = max(0, min(100000, v))
            if k == "dip_min_sph":
                v = max(0.0, min(500.0, v))
            if k == "dip_max_drop_pct":
                v = max(0.0, min(50.0, v))
            if k == "dip_lookback_h":
                v = max(1, min(168, v))
            if k == "dip_near_pct":
                v = max(0.0, min(15.0, v))
            if k == "dip_slots":
                v = max(1, min(30, v))
            if k == "dip_max_open":
                v = max(1, min(5, v))
            self.x("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (k, json.dumps(v)))
        self.bump()

    # ---- timing salvato per giocatore (hub Futbin + personalizzato dalle vendite)
    def timing_row(self, pid):
        r = self.q("SELECT hub, personal FROM timing WHERE player_id=?", (int(pid),), one=True)
        if not r:
            return {"hub": {}, "personal": {}}
        return {"hub": json.loads(r["hub"] or "{}"), "personal": json.loads(r["personal"] or "{}")}

    def save_timing(self, pid, hub=None, personal=None):
        """Aggiorna timing: None = lascia invariato; dict vuoto = cancella quel ramo."""
        cur = self.timing_row(pid)
        if hub is not None:
            cur["hub"] = {k: hub[k] for k in TIMING_HUB_KEYS if hub.get(k) is not None}
        if personal is not None:
            cur["personal"] = {k: personal[k] for k in TIMING_HUB_KEYS if personal.get(k) is not None}
            if personal.get("samples") is not None:
                cur["personal"]["samples"] = personal["samples"]
        self.x("INSERT OR REPLACE INTO timing(player_id, hub, personal, updated) VALUES(?,?,?,?)",
               (int(pid), json.dumps(cur["hub"]), json.dumps(cur["personal"]), time.time()))

    # ---- players & rules
    def rule(self, pid):
        r = self.q("SELECT * FROM rules WHERE player_id=?", (pid,), one=True)
        return r or {"player_id": pid, "enabled": 0, "max_buy": 0, "sell_price": 0,
                     "min_profit": 0, "max_holding": 1, "list_duration": 3600,
                     "auto_buy": AUTO_INHERIT, "auto_sell": AUTO_INHERIT, "simulate": AUTO_INHERIT,
                     "auto_timing": AUTO_INHERIT, "cycle": AUTO_INHERIT, "keep": 0, "dip": 0, "sell_only": 0,
                     "buy_now": 0}

    def save_rule(self, r):
        self.x("INSERT OR REPLACE INTO rules(player_id, enabled, max_buy, sell_price, min_profit, max_holding,"
               " list_duration, auto_buy, auto_sell, simulate, auto_timing, cycle, keep, dip, sell_only, buy_now)"
               " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (int(r["player_id"]), int(bool(r["enabled"])), int(r["max_buy"] or 0), int(r["sell_price"] or 0),
                int(r["min_profit"] or 0), int(r["max_holding"] or 0), int(r["list_duration"] or 3600),
                auto_value(r.get("auto_buy")), auto_value(r.get("auto_sell")), auto_value(r.get("simulate")),
                timing_value(r.get("auto_timing")), auto_value(r.get("cycle")), int(bool(r.get("keep"))),
                1 if r.get("dip") else 0, 1 if r.get("sell_only") else 0,
                1 if r.get("keep") and r.get("buy_now") else 0))
        if not r.get("keep") or not r["enabled"]:
            self.x("DELETE FROM buy_trail WHERE player_id=?", (int(r["player_id"]),))

    def save_rules_bulk(self, ids, fields):
        """Aggiorna una selezione in modo atomico; nessuna regola orfana o modifica parziale."""
        ids = list(dict.fromkeys(int(i) for i in ids))
        if not ids:
            raise ValueError("selezione vuota")
        with self.lock:
            known = {int(r["id"]) for r in self.q(
                f"SELECT id FROM players WHERE id IN ({','.join('?' for _ in ids)})", ids)}
            missing = [pid for pid in ids if pid not in known]
            if missing:
                raise ValueError("giocatori non in watchlist: " + ", ".join(map(str, missing)))
            try:
                self.db.execute("BEGIN")
                for pid in ids:
                    r = {**self.rule(pid), **fields, "player_id": pid}
                    self.db.execute(
                        "INSERT OR REPLACE INTO rules(player_id, enabled, max_buy, sell_price, min_profit,"
                        " max_holding, list_duration, auto_buy, auto_sell, simulate, auto_timing, cycle, keep, dip,"
                        " sell_only, buy_now) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (pid, int(bool(r["enabled"])), int(r["max_buy"] or 0), int(r["sell_price"] or 0),
                         int(r["min_profit"] or 0), int(r["max_holding"] or 0), int(r["list_duration"] or 3600),
                         auto_value(r.get("auto_buy")), auto_value(r.get("auto_sell")),
                         auto_value(r.get("simulate")), timing_value(r.get("auto_timing")),
                         auto_value(r.get("cycle")), int(bool(r.get("keep"))), 1 if r.get("dip") else 0,
                         1 if r.get("sell_only") else 0, 1 if r.get("keep") and r.get("buy_now") else 0))
                    if not r.get("keep") or not r["enabled"]:
                        self.db.execute("DELETE FROM buy_trail WHERE player_id=?", (pid,))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        return ids

    def timing_mode(self, rule):
        """Orari usati per l'auto di questo giocatore: (Futbin, carta). La regola vince sul globale."""
        v = rule.get("auto_timing", AUTO_INHERIT)
        if v is None or v < 0:
            st = self.settings()
            return bool(st["auto_timing_hub"]), bool(st["auto_timing_personal"])
        return bool(v & TIMING_HUB), bool(v & TIMING_PERSONAL)

    def auto_timing_info(self, pid, rule):
        """Per la scheda: orari attivi e ore consigliate (±slack) in cui l'auto puo' agire, dai dati salvati."""
        hub_on, pers_on = self.timing_mode(rule)
        stored = self.timing_row(pid)
        hours = {"buy": [], "sell": []}
        for on, src in ((hub_on, stored["hub"]), (pers_on, stored["personal"])):
            if not on:
                continue
            for kind, field in (("buy", "cheapest_hour"), ("sell", "dearest_hour")):
                h = src.get(field)
                if h is not None and int(h) not in hours[kind]:
                    hours[kind].append(int(h))
        own = rule.get("auto_timing", AUTO_INHERIT)
        return {"hub": hub_on, "personal": pers_on, "own": own is not None and own >= 0,
                "buy_hours": hours["buy"], "sell_hours": hours["sell"], "slack": AUTO_TIMING_SLACK_H}

    def is_auto(self, kind, rule):
        """Approvazione automatica per questo giocatore: la regola vince, altrimenti l'impostazione globale."""
        v = rule.get("auto_" + kind, AUTO_INHERIT)
        if v in (0, 1):
            return bool(v)
        return bool(self.settings()["auto_" + kind])

    def is_cycle(self, rule):
        """Ciclo settimanale per questo giocatore: la regola vince, altrimenti l'impostazione globale.
        Solo acquisto (keep): mai, si compra col trailing al ribasso."""
        if rule.get("keep"):
            return False
        v = rule.get("cycle", AUTO_INHERIT)
        if v in (0, 1):
            return bool(v)
        return bool(self.settings()["cycle_enabled"])

    def is_dip(self, rule):
        """Rimbalzo: solo le regole con dip=1. Niente eredità dal globale (le carte già in watchlist restano 0).
        Solo acquisto e ciclo settimanale non sono mai rimbalzo: se entrambi i flag sono accesi vince il ciclo."""
        if rule.get("keep") or rule.get("sell_only") or self.is_cycle(rule):
            return False
        return int(rule.get("dip") or 0) == 1


    def is_sim(self, rule):
        """Simulazione per questo giocatore: la regola vince, altrimenti l'interruttore globale della sua modalita'
        (ciclo o classico)."""
        v = rule.get("simulate", AUTO_INHERIT)
        if v in (0, 1):
            return bool(v)
        return bool(self.settings()["sim_cycle" if self.is_cycle(rule) else "sim_classic"])

    def last_price(self, pid):
        return self.q("SELECT price, ts, listings, source FROM prices WHERE player_id=? ORDER BY ts DESC LIMIT 1",
                      (pid,), one=True)

    def steady_price(self, pid, n=5, window=7200):
        """Mediana degli ultimi n prezzi delle ultime 2 ore: un singolo BIN anomalo (es. carta listata
        sottoprezzo e sparita subito) non sposta target e mercato di riferimento."""
        lp = self.last_price(pid)
        if not lp or not lp["price"]:
            return lp
        rows = self.q("SELECT price FROM prices WHERE player_id=? AND ts>=? AND price>0 ORDER BY ts DESC LIMIT ?",
                      (pid, lp["ts"] - window, n))
        ps = sorted(r["price"] for r in rows) or [lp["price"]]
        return {**lp, "price": ps[len(ps) // 2]}

    def price_at(self, pid, ts):
        return self.q("SELECT price, ts FROM prices WHERE player_id=? AND ts<=? ORDER BY ts DESC LIMIT 1",
                      (pid, ts), one=True)

    def target_sell(self, pid, rule):
        if rule.get("keep"):
            return 0  # solo acquisto: la carta resta in squadra
        if rule.get("sell_price"):
            return int(rule["sell_price"])
        lp = self.last_price(pid)
        if not lp or not lp["price"]:
            return 0
        # automatico: sotto il prezzo minimo attuale, e sotto quello atteso alla vendita se il mercato scende
        expected = self.expected_price(pid, lp["price"])
        return step_down(min(lp["price"], expected["price"]))

    def expected_price(self, pid, price, hours=None):
        """Prezzo atteso tra `hours` ore (default drift_hold_hours): calo di base, calendario WL, trend Web App."""
        st = self.settings()
        hours = st["drift_hold_hours"] if hours is None else hours
        now = time.time()
        pts = self.q("SELECT ts, price FROM prices WHERE player_id=? AND ts>? ORDER BY ts", (pid, now - 48 * 3600))
        measured = market_drift.trend_pct_day([(r["ts"], r["price"]) for r in pts])
        pct = market_drift.expected_pct_day(measured, st["price_drift_pct_day"], now, st["wl_calendar"])
        return {"price": market_drift.project(price, pct, hours), "pct_day": pct, "measured_pct_day": measured,
                "phase": market_drift.wl_phase(now), "hours": hours}

    def target_state(self, pid):
        r = self.q("SELECT data FROM targets WHERE player_id=?", (int(pid),), one=True)
        return json.loads(r["data"]) if r else None

    def sim_open(self, pid):
        return self.q("SELECT COUNT(*) c FROM sim_trades WHERE player_id=? AND status='listed'", (pid,), one=True)["c"]

    def sim_trades(self, limit=30):
        return self.q("SELECT t.*, pl.name, pl.rating FROM sim_trades t LEFT JOIN players pl ON pl.id=t.player_id "
                      "ORDER BY t.id DESC LIMIT ?", (limit,))

    def sim_summary(self):
        r = self.q("SELECT COUNT(*) n, COALESCE(SUM(status='sold'),0) sold, COALESCE(SUM(status='listed'),0) open,"
                   " COALESCE(SUM(CASE WHEN status='sold' THEN profit END),0) profit FROM sim_trades", one=True)
        return r

    def price_watched(self, pid, rule=None):
        """Giocatori di cui si chiede il prezzo (siti o Web App): fase acquisto (regola attiva o simulazione)
        oppure carte possedute/in vendita, che servono a vendita e target. Gli altri restano fermi."""
        rule = rule or self.rule(pid)
        return bool(rule["enabled"] or self.holdings.get(pid) or self.sim_open(pid))

    def price_every_min(self, pid, st=None):
        """Ogni quanti minuti aggiornare il prezzo di un giocatore di price_watched: carta posseduta o in
        vendita (anche simulata) -> price_sell_check_every_min, altrimenti price_check_every_min."""
        st = st or self.settings()
        if self.holdings.get(pid) or self.sim_open(pid):
            return max(1, st["price_sell_check_every_min"])
        if buy_tier(pid, st) >= 1:
            return max(1, st["price_near_every_min"])  # timer 1: vicino al max acquisto, siti piu' spesso
        return max(1, st["price_check_every_min"])

    def players(self):
        out = []
        now = time.time()
        mine = {}  # carte comprate da qui (o della rosa in solo vendita) non ancora vendute, per giocatore
        for c in bought_cards(own=True):
            if c["status"] != "sold":
                mine.setdefault(c["player_id"], []).append(
                    {k: c[k] for k in ("status", "buy_price", "sell_price", "profit", "buy_ts", "own", "item_id",
                                       "expires")})
        for p in self.q("SELECT * FROM players ORDER BY name"):
            lp = self.last_price(p["id"])
            old = self.price_at(p["id"], now - 86400)
            ch = None
            if lp and old and old["price"]:
                ch = round((lp["price"] - old["price"]) / old["price"] * 100, 2)
            rule = self.rule(p["id"])
            # carte comprate da qui e non vendute: prezzo del momento e profitto netto (tassa EA) se vendute ora.
            # Stesso prezzo della vendita (BIN fresco della Web App, poi siti): "Ora" non diverge dal trailing
            sell_lv = sell_price_levels(p["id"]) if mine.get(p["id"]) else []
            site_now = (self.site.get(p["id"]) or {}).get("price")
            now_price = (round_price(sell_lv[-1]) if sell_lv else round_price(site_now) if site_now
                         else (lp["price"] if lp else None))
            cards = [{**c, "market": now_price,
                      # carta della rosa: profitto solo se il prezzo pagato e' noto (da tenere poi venduta)
                      "profit_now": net_after_tax(now_price) - c["buy_price"]
                      if now_price and (not c["own"] or c["buy_price"]) else None,
                      "profit_now_pct": round((net_after_tax(now_price) - c["buy_price"]) / c["buy_price"] * 100, 1)
                      if now_price and c["buy_price"] else None}
                     for c in mine.get(p["id"], [])]
            p.update({
                "last_price": lp["price"] if lp else None,
                "last_ts": lp["ts"] if lp else None,
                "listings": lp["listings"] if lp else None,
                "price_source": lp["source"] if lp else None,
                "site": self.site.get(p["id"]),
                "site_warn": self.site_warn.get(p["id"]),
                "buy_signal": buy_signal(p["id"], rule),
                "buy_signal_reason": buy_signal_detail(p["id"], rule)[1],
                "change_24h": ch,
                "rule": rule,
                "target_sell": self.target_sell(p["id"], rule),
                "auto": {"buy": self.is_auto("buy", rule), "sell": self.is_auto("sell", rule),
                         "cycle": self.is_cycle(rule), "sim": self.is_sim(rule), "dip": self.is_dip(rule)},
                "auto_timing": self.auto_timing_info(p["id"], rule),
                "holdings": self.holdings.get(p["id"], 0),
                "my_cards": cards,
                "targets": self.target_state(p["id"]),
                "sell_trail": trail_state(p["id"]),
                "sell_at": S.q("SELECT price, mode, ts FROM sell_at WHERE player_id=?", (p["id"],), one=True),
                "sim_open": self.sim_open(p["id"]),
            })
            p["exec"] = exec_info(p)
            out.append(p)
        # prima i giocatori piu' vicini a comprare o vendere (probabilita' di esecuzione), poi per nome;
        # i trigger d'acquisto scattati in cima al gruppo 0, sotto le carte comprate da qui
        out.sort(key=lambda p: (p["exec"]["group"], not p["exec"].get("trig"), p["exec"].get("rank", 0),
                                p["exec"]["gap_pct"],
                                (p["name"] or "").lower()))
        return out

    def budget(self):
        """Crediti utilizzabili: crediti Web App x (1 - riserva) meno gli acquisti in corso."""
        st = self.settings()
        coins = self.script.get("coins")
        committed = self.q("SELECT COALESCE(SUM(price),0) s FROM proposals WHERE kind='buy' "
                           "AND status IN ('pending','approved','executing')", one=True)["s"]
        out = {"coins": coins, "reserve_pct": st["reserve_pct"], "committed": committed,
               "min_trade_profit": st["min_trade_profit"], "available": None, "reserve": None,
               "max_single": max_single(st), "max_buy_linked": st["max_buy_linked"],
               # prezzo da cui parte la ricerca occasioni e rendimenti minimi per fascia, per app e dashboard
               "scan_min_price": futbin_scan.floor_price(st["min_trade_profit"], scan_roi_bands(st)),
               "scan_roi_bands": futbin_scan.bands_text(scan_roi_bands(st))}
        if coins is not None:
            out["reserve"] = int(coins * st["reserve_pct"] / 100)
            out["available"] = max(0, int(coins) - out["reserve"] - committed)
        return out

    def spent_today(self):
        t = time.localtime()
        midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
        r = self.q("SELECT COALESCE(SUM(price),0) s FROM trades WHERE kind IN ('buy','keep','own') AND ts>=?", (midnight,),
                   one=True)
        return r["s"]

    # ---- proposals
    # nome dalla watchlist; tolto dalla watchlist, dal DB giocatori (ID base: carte speciali = base + k*2^24);
    # DB giocatori non ancora caricato: dalle carte Futbin o dalle occasioni registrate (mai "null" nell'app)
    _PROP_NAME = ("COALESCE(NULLIF(pl.name,''), (SELECT d.name FROM playerdb d WHERE d.id=(p.player_id & 16777215)),"
                  " (SELECT h.name FROM hist_cards h WHERE h.ea_id=p.player_id AND h.name<>'' LIMIT 1),"
                  " (SELECT o.name FROM opp_log o WHERE o.player_id=p.player_id AND o.name<>''"
                  " ORDER BY o.id DESC LIMIT 1)) name")

    def proposal(self, pid):
        p = self.q(f"SELECT p.*, {self._PROP_NAME}, pl.rating FROM proposals p "
                   "LEFT JOIN players pl ON pl.id=p.player_id WHERE p.id=?", (pid,), one=True)
        return p

    def proposals(self, where="1=1", args=(), limit=50):
        # sold_price: per le vendite eseguite, il prezzo a cui la carta e' stata poi venduta (null finche' e' in vendita)
        return self.q(f"SELECT p.*, {self._PROP_NAME}, pl.rating, (SELECT s.price FROM trades s WHERE p.kind='sell' AND"
                      " COALESCE(p.item_id,'')<>'' AND s.kind='sold' AND s.item_id=p.item_id LIMIT 1) sold_price"
                      " FROM proposals p LEFT JOIN players pl ON pl.id=p.player_id "
                      f"WHERE {where} ORDER BY p.id DESC LIMIT ?", (*args, limit))

    def create_proposal(self, kind, player_id, price, sell_price, trade_id=None, item_id=None,
                        ttl=90, parent_id=None, message="", auto=False, stop_loss=False, min_sell=0):
        """auto=True: nasce gia' approvata e va subito allo script, senza chiedere conferma."""
        now = time.time()
        profit = net_after_tax(sell_price) - price if (sell_price and price) else None
        status, message = ("approved", message or "approvata automaticamente") if auto else ("pending", message)
        silent = False
        if not auto:
            # stesso giocatore gia' proposto di recente: la proposta c'e', la notifica no (salvo prezzo migliore)
            if kind == "buy":
                silent = self.repeat_notice(f"buy:{player_id}", price, lambda old, new: new < old)
            else:
                silent = self.repeat_notice(f"sell{'_stop' if stop_loss else ''}:{player_id}", sell_price,
                                            None if stop_loss else (lambda old, new: new > old))
        pid = self.x("INSERT INTO proposals(kind, player_id, status, price, sell_price, expected_profit, trade_id,"
                     " item_id, created, expires, updated, message, parent_id, stop_loss, silent, min_sell)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kind, player_id, status, price, sell_price, profit, trade_id, item_id,
                      now, now + ttl, now, message, parent_id, int(stop_loss), int(silent), int(min_sell or 0)))
        if not auto and not silent:
            tg.notify_proposal(self.proposal(pid))
        self.bump()
        return pid

    def set_status(self, pid, status, message=None, **extra):
        sets, args = ["status=?", "updated=?"], [status, time.time()]
        if message is not None:
            sets.append("message=?")
            args.append(message)
        for k, v in extra.items():
            sets.append(f"{k}=?")
            args.append(v)
        self.x(f"UPDATE proposals SET {', '.join(sets)} WHERE id=?", (*args, pid))
        tg.proposal_changed(pid, status)
        self.bump()

    def trading_switched(self, on):
        """Stop generale: le proposte in attesa o approvate e non ancora ritirate dallo script si annullano,
        quelle gia' in esecuzione finiscono."""
        if not on:
            for r in self.q("SELECT id FROM proposals WHERE status IN ('pending','approved')"):
                self.set_status(r["id"], "rejected", "compravendita fermata")
        self.log("▶️ Compravendita avviata" if on else
                 "⏹ Compravendita fermata: nessun acquisto né vendita, veri o simulati", "alert")

    def expire_proposals(self, now=None):
        now = now or time.time()
        rows = self.q("SELECT id FROM proposals WHERE status='pending' AND expires<?", (now,))
        # comandi approvati ma mai ritirati dallo script entro 2 minuti
        stale = self.q("SELECT id FROM proposals WHERE status='approved' AND updated<?", (now - 120,))
        timeout = self.settings()["executing_timeout_sec"]
        uncertain = self.q("SELECT id FROM proposals WHERE status='executing' AND updated<?", (now - timeout,))
        for r in rows:
            self.set_status(r["id"], "expired")
        for r in stale:
            self.set_status(r["id"], "failed", "Script non raggiungibile: comando non eseguito")
        for r in uncertain:
            self.set_status(r["id"], "uncertain",
                            "Esito non ricevuto: verifica Web App/inventario; il budget è stato liberato")
        return {"expired": len(rows), "failed": len(stale), "uncertain": len(uncertain)}

    def expire_loop(self):
        while True:
            time.sleep(3)
            self.expire_proposals()


def rule_body(d):
    """Campi di una regola dai client. Prima della 1.9.17 "Simulazione si'" bastava ad attivare una regola spenta:
    le APK vecchie mandano solo simulate=1, e la regola va accesa."""
    if d.get("simulate") in (1, True) and "enabled" not in d:
        d = dict(d, enabled=1)
    return d


def auto_value(v):
    """-1 (segue il globale), 0 o 1; accetta anche true/false."""
    if v is None or v == "":
        return AUTO_INHERIT
    v = int(v)
    return v if v in (0, 1) else AUTO_INHERIT


def timing_value(v):
    """-1 (segue il globale) o 0..3 (bit Futbin / carta)."""
    if v is None or v == "":
        return AUTO_INHERIT
    v = int(v)
    return v if 0 <= v <= TIMING_HUB | TIMING_PERSONAL else AUTO_INHERIT


S: Store = None
TOKEN = ""
UPD = updates.UpdateState()
AUTO_UPDATE = True
ARGV = sys.argv[1:]
STRICT = False       # True = token obbligatorio anche da 127.0.0.1 (server pubblico / reverse proxy)
PUBLIC_URL = ""


class AuthGuard:
    """Blocca per 15 minuti un IP dopo 20 token errati in 10 minuti."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}
        self.blocked_until = {}

    def is_blocked(self, ip):
        with self.lock:
            return self.blocked_until.get(ip, 0) > time.time()

    def fail(self, ip):
        now = time.time()
        with self.lock:
            lst = [t for t in self.fails.get(ip, []) if now - t < 600] + [now]
            self.fails[ip] = lst
            if len(lst) >= 20:
                self.blocked_until[ip] = now + 900
                self.fails[ip] = []
                print(time.strftime("%H:%M:%S"), "WARN", f"IP {ip} bloccato per 15 minuti (token errati)", flush=True)


GUARD = AuthGuard()


# --------------------------------------------------------------------------- logica
def _hour_near(now_h, target, slack=AUTO_TIMING_SLACK_H):
    if target is None:
        return False
    return min((now_h - int(target)) % 24, (int(target) - now_h) % 24) <= slack


def _hub_timing_live(price, revision="Rare"):
    """Market timing Futbin in cache (fascia/categoria), senza richiesta se fresca."""
    if not price:
        return {}
    try:
        now = time.time()
        if now - _timing_cache["ts"] > 3600 or _timing_cache["data"] is None:
            _timing_cache["data"] = futbin_scan.market_timing(futbin_scan.Fetcher(delay=0, retries=2), "ps")
            _timing_cache["ts"] = now
        return futbin_scan.timing_for(_timing_cache["data"], price, revision) or {}
    except Exception:
        return {}


def timing_from_scan_row(r):
    """Estrae dict hub/personal da un risultato di ricerca occasioni."""
    hub = {k: r[k] for k in TIMING_HUB_KEYS if r.get(k) is not None}
    personal = {}
    for k in TIMING_HUB_KEYS:
        pk = "personal_" + k
        if r.get(pk) is not None:
            personal[k] = r[pk]
    if r.get("personal_samples") is not None:
        personal["samples"] = r["personal_samples"]
    return hub, personal


def persist_scan_timing(r):
    """Salva timing se la carta e' in watchlist (serve all'auto orario)."""
    ea = r.get("ea_id")
    if not ea or not S.q("SELECT id FROM players WHERE id=?", (int(ea),), one=True):
        return
    hub, personal = timing_from_scan_row(r)
    if hub or personal:
        S.save_timing(int(ea), hub=hub or None, personal=personal or None)


def auto_timing_allows(kind, player_id, price=None, revision="Rare"):
    """Se gli orari auto sono attivi, l'ora locale deve essere vicino a quella consigliata.

    Orari dalla regola del giocatore o, se segue il globale, dalle impostazioni.
    Hub e personal sono in OR. Senza dati disponibili non blocca.
    kind: 'buy' → ora piu' economica; 'sell' → ora piu' cara.
    """
    use_hub, use_pers = S.timing_mode(S.rule(player_id))
    if not use_hub and not use_pers:
        return True, ""
    field = "cheapest_hour" if kind == "buy" else "dearest_hour"
    now_h = time.localtime().tm_hour
    stored = S.timing_row(player_id)
    had_data = False
    if use_hub:
        hub = stored["hub"] or _hub_timing_live(price or (S.last_price(player_id) or {}).get("price"), revision)
        if hub.get(field) is not None:
            had_data = True
            if _hour_near(now_h, hub[field]):
                return True, ""
    if use_pers:
        pers = stored["personal"]
        if pers.get(field) is not None:
            had_data = True
            if _hour_near(now_h, pers[field]):
                return True, ""
    if not had_data:
        return True, ""
    label = "acquisto" if kind == "buy" else "vendita"
    return False, f"fuori orario consigliato per auto {label}"


# --------------------------------------------------------------------------- registro occasioni
OPP_METRIC_COLS = ("candidates", "analyzed", "scan_top", "list_pages", "page_cap", "list_end",
                   "min_price", "max_price", "extra_candidates", "requests")
OPP_COLS = ("id", "ts", "kind", "player_id", "futbin_id", "name", "revision", "price", "sell", "profit", "ok",
            "reason", *OPP_METRIC_COLS, "data")
OPP_KINDS = {"scan": "risultato di una ricerca", "scan_run": "riepilogo di una ricerca (quante carte e perché)",
             "listing": "inserzione segnalata dallo script",
             "target": "cambio di stato dei target", "cycle": "decisione del ciclo settimanale",
             "trade": "operazione eseguita o fallita", "sold": "vendita conclusa",
             "signal": "perché la Web App cerca o non cerca l'acquisto",
             "sell_signal": "trailing/stop/attesa in vendita (armato, aspetta, trigger)"}


def opp(kind, player_id=None, futbin_id=None, name=None, revision=None, price=None, sell=None, profit=None,
        ok=None, reason="", **data):
    """Registro occasioni, per analizzarle in futuro e trovare o modificare strategie: ogni risultato di
    ricerca, inserzione segnalata, cambio di stato dei target, decisione del ciclo e operazione.
    Le metriche di scan_run (candidates, scan_top, list_end, page_cap, …) vanno in colonne dedicate per il CSV."""
    metrics = {c: data.pop(c) for c in OPP_METRIC_COLS if c in data}
    try:
        S.x("INSERT INTO opp_log(ts, kind, player_id, futbin_id, name, revision, price, sell, profit, ok, reason, data,"
            " candidates, analyzed, scan_top, list_pages, page_cap, list_end, min_price, max_price,"
            " extra_candidates, requests) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), kind, player_id, futbin_id, name, revision, price, sell, profit,
             None if ok is None else int(bool(ok)), reason or "",
             json.dumps(data, ensure_ascii=False) if data else None,
             *[metrics.get(c) for c in OPP_METRIC_COLS]))
    except sqlite3.Error as e:  # il registro non deve mai bloccare la compravendita
        print("opp_log:", e, flush=True)


def opp_rows(kind=None, days=30, limit=50000):
    since = time.time() - max(0.01, float(days)) * 86400
    if kind:
        return S.q("SELECT * FROM opp_log WHERE kind=? AND ts>=? ORDER BY id DESC LIMIT ?", (kind, since, limit))
    return S.q("SELECT * FROM opp_log WHERE ts>=? ORDER BY id DESC LIMIT ?", (since, limit))


# --------------------------------------------------------------------------- registro del server
# categorie della scheda Storico (dashboard e APK), dal testo: valgono anche per le righe vecchie
LOG_KINDS = [
    ("sim", ("🧪",)),
    ("trade", ("Comprato ", "💰 Venduto", "Messo in vendita", "Acquisto automatico", "in vendita automatica",
               "Stop loss", "Vendi ora", " fallito:", "tornata nel club", "Trigger vendita", "Trigger acquisto",
               "Mercato media", "aspetto rimbalzo")),
    ("prop", ("Occasione:", "proposta vendita", ") approvata", "Inserzione scartata")),
    ("scan", ("carte nei parametri", " interrotta:", "Inserite in watchlist in automatico")),
    ("rule", ("📅", "🎯", "⛔", "Target ", "Segui ", "watchlist", "ciclo settimanale", "carta Futbin", "🛒")),
]


def log_kind(msg):
    msg = msg or ""
    for kind, keys in LOG_KINDS:
        if any(k in msg for k in keys):
            return kind
    return "sys"


# giocatore di una riga di compravendita, dal testo dei messaggi scritti piu' su
LOG_PLAYER_RES = [re.compile(p) for p in (
    r"^Acquisto automatico #\d+: (.+?) a \d", r"^Comprato (.+?) a \d", r"^Messo in vendita (.+?) a \d",
    r"Venduto (.+?) a \d", r"^Stop loss (.+?): siti a", r"^Siti a \d+: (.+?) in vendita automatica",
    r"^Vendi ora (.+?): \d", r"^#\d+ \w+ (.+?) fallito:", r"^(.+?): non e' piu' in vendita")]


def log_player(msg):
    for rx in LOG_PLAYER_RES:
        m = rx.search(msg or "")
        if m:
            return m.group(1).strip()
    return None


def log_rows(since=None, until=None, kind=None, alerts=False, limit=3000):
    """Registro di un periodo con categoria. Per le etichette: counts per categoria (con il filtro avvisi),
    alerts = avvisi della categoria scelta, total = righe con il filtro avvisi.
    Le compravendite si contano per giocatore (counts.trade), non per riga (trade_rows)."""
    since = float(since) if since else time.time() - 86400
    until = float(until) if until else time.time() + 60
    rows = S.q("SELECT id, ts, level, msg FROM log WHERE ts>=? AND ts<? ORDER BY id DESC", (since, until))
    counts, alert_n, total, out, players = {}, 0, 0, [], set()
    for r in rows:
        r["kind"] = log_kind(r["msg"])
        if r["kind"] == "trade":
            r["player"] = log_player(r["msg"])
        is_alert = r["level"] in ("alert", "warn", "error")
        if not kind or r["kind"] == kind:
            alert_n += is_alert
        if alerts and not is_alert:
            continue
        total += 1
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        if r["kind"] == "trade":
            players.add(r["player"] or ("riga", r["id"]))
        if not kind or r["kind"] == kind:
            out.append(r)
    trade_rows = counts.get("trade", 0)
    if trade_rows:
        counts["trade"] = len(players)
    return {"rows": out[:limit], "matched": len(out), "total": total, "counts": counts, "trade_rows": trade_rows,
            "alerts": alert_n, "from": since, "to": until}


def to_csv(rows, cols):
    """CSV con ; (Excel in italiano), data leggibile in testa e il campo data JSON cosi' com'e'."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["date", *cols])
    for r in rows:
        ts = r.get("ts")
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "",
                    *[r.get(c) if r.get(c) is not None else "" for c in cols]])
    return buf.getvalue()


# --------------------------------------------------------------------------- storico orario Futbin
def hist_track(card):
    """Segue nello storico orario una carta Futbin (risultato di ricerca o giocatore in watchlist)."""
    fid = int(card.get("futbin_id") or 0)
    if fid <= 0:  # carte trovate solo su EasySBC/fut.gg: niente pagina Futbin
        return
    now = time.time()
    S.x("INSERT INTO hist_cards(futbin_id, slug, name, revision, rating, ea_id, category, first_seen, last_seen,"
        " last_fetch) VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(futbin_id) DO UPDATE SET"
        " slug=COALESCE(NULLIF(excluded.slug,'x'), slug), name=COALESCE(excluded.name, name),"
        " revision=COALESCE(excluded.revision, revision), rating=COALESCE(excluded.rating, rating),"
        " ea_id=COALESCE(excluded.ea_id, ea_id), category=COALESCE(excluded.category, category),"
        " last_seen=excluded.last_seen",
        (fid, card.get("slug") or "x", card.get("name"), card.get("revision"), card.get("rating"),
         card.get("ea_id"), card.get("category"), now, now))


def hist_sync_watchlist():
    """I giocatori della watchlist con carta Futbin nota entrano nello storico."""
    for p in S.q("SELECT id, name, rating FROM players"):
        card = futbin_card_for(p["id"])
        if card and card.get("futbin_id"):
            hist_track({"futbin_id": card["futbin_id"], "slug": card.get("slug"), "ea_id": p["id"],
                        "name": card.get("name") or p["name"], "rating": card.get("rating") or p["rating"],
                        "revision": card.get("revision"), "category": card.get("category")})


def hist_fetch(row):
    """Scarica la pagina Futbin della carta: prezzi orari degli ultimi 7 giorni (e ID EA). Ritorna i punti nuovi."""
    f = _MemoFetcher(delay=0, retries=2)
    card = {"futbin_id": row["futbin_id"], "slug": row.get("slug") or "x"}
    err, new = "", 0
    try:
        pts = futbin_scan.price_history(f, card, "ps", days=7)
        before = S.q("SELECT COUNT(*) c FROM hist WHERE futbin_id=?", (row["futbin_id"],), one=True)["c"]
        with S.lock:
            S.db.executemany("INSERT OR IGNORE INTO hist(futbin_id, ts, price) VALUES(?,?,?)",
                             [(row["futbin_id"], int(t), int(p)) for t, p in pts if p])
            S.db.commit()
        new = S.q("SELECT COUNT(*) c FROM hist WHERE futbin_id=?", (row["futbin_id"],), one=True)["c"] - before
        if not row.get("ea_id"):
            ea = futbin_scan.card_ea_id_from_page(
                f.get(f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/{futbin_scan.card_slug(card)}"),
                row.get("name"), row.get("rating"), row.get("revision") or "")
            if ea:
                S.x("UPDATE hist_cards SET ea_id=? WHERE futbin_id=?", (ea, row["futbin_id"]))
    except Exception as e:  # Futbin giu' o pagina cambiata: si riprova al prossimo giro
        err = str(e)[:200]
    S.x("UPDATE hist_cards SET last_fetch=?, error=? WHERE futbin_id=?", (time.time(), err, row["futbin_id"]))
    return new


def hist_due(st, now=None):
    now = now or time.time()
    return S.q("SELECT * FROM (SELECT * FROM hist_cards ORDER BY last_seen DESC LIMIT ?) WHERE last_fetch < ?"
               " ORDER BY last_fetch LIMIT 1", (st["hist_max_cards"], now - st["hist_every_h"] * 3600))


def prune_history(st=None, now=None):
    """Retention configurabile; per i prezzi locali conserva sempre l'ultimo punto di ogni carta."""
    st, now = st or S.settings(), now or time.time()
    if st["opplog_days"]:
        S.x("DELETE FROM opp_log WHERE ts<?", (now - st["opplog_days"] * 86400,))
    if st["hist_retention_days"]:
        S.x("DELETE FROM hist WHERE ts<?", (int(now - st["hist_retention_days"] * 86400),))
    if st["prices_retention_days"]:
        S.x("DELETE FROM prices WHERE ts<? AND id NOT IN (SELECT MAX(id) FROM prices GROUP BY player_id)",
            (now - st["prices_retention_days"] * 86400,))
    if st["log_retention_days"]:
        S.x("DELETE FROM log WHERE ts<?", (now - st["log_retention_days"] * 86400,))
    limit = int(st["hist_max_cards"])
    stale = S.q("SELECT futbin_id FROM hist_cards ORDER BY last_seen DESC LIMIT -1 OFFSET ?", (limit,))
    if stale:
        ids = [r["futbin_id"] for r in stale]
        marks = ",".join("?" for _ in ids)
        S.x(f"DELETE FROM hist WHERE futbin_id IN ({marks})", ids)
        S.x(f"DELETE FROM hist_cards WHERE futbin_id IN ({marks})", ids)


def hist_loop():
    """Storico orario Futbin: una carta alla volta, quando Futbin e' libero (le ricerche hanno la precedenza).
    Esegue anche la retention configurata."""
    time.sleep(90)
    last_prune = 0
    while True:
        pause = 60
        try:
            st = S.settings()
            if st["hist_enabled"] and st["hist_max_cards"]:
                hist_sync_watchlist()
                due = hist_due(st)
                if due and FUTBIN_LOCK.acquire(timeout=5):
                    try:
                        hist_fetch(due[0])
                    finally:
                        FUTBIN_LOCK.release()
                    pause = 8  # gentile con Futbin, ma il primo giro non deve durare giorni
            if time.time() - last_prune > 86400:
                last_prune = time.time()
                prune_history(st)
        except Exception as e:
            print("hist_loop:", e, flush=True)
        time.sleep(pause)


def hist_points(fid, days=None):
    if days:
        rows = S.q("SELECT ts, price FROM hist WHERE futbin_id=? AND ts>=? ORDER BY ts",
                   (fid, int(time.time() - days * 86400)))
    else:
        rows = S.q("SELECT ts, price FROM hist WHERE futbin_id=? ORDER BY ts", (fid,))
    return [(r["ts"], r["price"]) for r in rows]


# --------------------------------------------------------------------------- ciclo settimanale
def cycle_windows(st=None):
    st = st or S.settings()
    return ((st["cycle_buy_day"], st["cycle_buy_hour"], st["cycle_buy_hours"]),
            (st["cycle_sell_day"], st["cycle_sell_hour"], st["cycle_sell_hours"]))


def cycle_phase(st=None, t=None):
    """'buy' nella finestra di acquisto, 'sell' in quella di vendita, altrimenti 'wait'."""
    bw, sw = cycle_windows(st)
    t = time.time() if t is None else t
    if market_cycle.in_window(t, *bw):
        return "buy"
    if market_cycle.in_window(t, *sw):
        return "sell"
    return "wait"


def cycle_info(st=None):
    st = st or S.settings()
    bw, sw = cycle_windows(st)
    now = time.time()
    return {"phase": cycle_phase(st, now), "buy_label": market_cycle.window_label(*bw),
            "sell_label": market_cycle.window_label(*sw),
            "next_buy": market_cycle.next_start(now, bw[0], bw[1]),
            "next_sell": market_cycle.next_start(now, sw[0], sw[1]),
            "buy_left_h": round(market_cycle.hours_left(now, *bw), 2),
            "sell_left_h": round(market_cycle.hours_left(now, *sw), 2)}


_cycle_cache = {"ts": 0, "key": None, "data": None}
CYCLE_MIN_CARD_WEEKS = 2   # settimane della carta per usare il suo rialzo
CYCLE_MIN_GROUP_N = 5      # campioni del gruppo per usare il rialzo del gruppo


def cycle_report(refresh=False):
    """Validazione del ciclo dallo storico: resa settimana per settimana di ogni carta, riassunta per gruppo.
    In cache 10 minuti (lo storico cambia lentamente)."""
    st = S.settings()
    bw, sw = cycle_windows(st)
    key = (bw, sw)
    if not refresh and _cycle_cache["data"] and _cycle_cache["key"] == key and time.time() - _cycle_cache["ts"] < 600:
        return _cycle_cache["data"]
    now = time.time()
    followed = {r["id"]: S.rule(r["id"]) for r in S.q("SELECT id FROM players")}
    groups, cards = {}, []
    for c in S.q("SELECT * FROM hist_cards ORDER BY last_seen DESC LIMIT ?", (st["hist_max_cards"],)):
        pts = hist_points(c["futbin_id"])
        if not pts:
            continue
        ret = market_cycle.weekly_returns(pts, bw, sw)
        stable, age, change = market_cycle.stability(pts, now)
        g = market_cycle.group_of(c["revision"], c["category"] or "")
        groups.setdefault(g, []).extend(ret)
        rule = followed.get(c["ea_id"]) if c["ea_id"] else None
        cards.append({"futbin_id": c["futbin_id"], "ea_id": c["ea_id"], "name": c["name"], "revision": c["revision"],
                      "rating": c["rating"], "group": g, "eligible": g in market_cycle.CYCLE_GROUPS and stable,
                      "stable": stable, "age_days": age, "change_7d": change, "price": pts[-1][1],
                      "price_ts": pts[-1][0], "points": len(pts), "weeks": ret[-6:],
                      "summary": market_cycle.summarize(ret), "rise_pct": market_cycle.gross_rise(ret),
                      "followed": rule is not None, "cycle": bool(rule and S.is_cycle(rule)),
                      "last_fetch": c["last_fetch"], "error": c["error"] or ""})
    gsum = {g: {**market_cycle.summarize(r), "rise_pct": market_cycle.gross_rise(r),
                "weeks": len({x["week"] for x in r}), "cycle": g in market_cycle.CYCLE_GROUPS}
            for g, r in groups.items()}
    cards.sort(key=lambda c: (not c["eligible"], -(c["summary"]["median"] if c["summary"]["median"] is not None else -99),
                              -c["points"]))
    data = {"groups": gsum, "cards": cards, "tracked": len(cards),
            "points": S.q("SELECT COUNT(*) c FROM hist", one=True)["c"], "computed": now}
    _cycle_cache.update(ts=now, key=key, data=data)
    return data


def cycle_expected(pid):
    """Rialzo lordo atteso (%) per la carta: suo storico se basta, poi il gruppo, poi l'impostazione."""
    st = S.settings()
    card = futbin_card_for(pid) or {}
    rep = cycle_report()
    row = next((c for c in rep["cards"] if card.get("futbin_id") and c["futbin_id"] == card["futbin_id"]), None)
    gs = rep["groups"].get(row["group"], {}) if row else {}
    if row and row["summary"]["n"] >= CYCLE_MIN_CARD_WEEKS and row["rise_pct"] is not None:
        rise, src = row["rise_pct"], f"storico carta, {row['summary']['n']} settimane"
    elif gs.get("n", 0) >= CYCLE_MIN_GROUP_N and gs.get("rise_pct") is not None:
        rise, src = gs["rise_pct"], f"storico {row['group']}, {gs['n']} campioni"
    else:
        rise, src = st["cycle_rise_pct"], "impostazione (storico insufficiente)"
    return {"rise_pct": round(max(0.0, min(30.0, rise)), 2), "source": src, "group": row["group"] if row else None,
            "stable": row["stable"] if row else None}


def cycle_targets(pid, rule, prev, name):
    """Target di una regola col ciclo settimanale. Nella finestra di acquisto il max acquisto segue il mercato
    (in su e in giu') e la vendita = mercato + rialzo atteso; fuori finestra non si compra e i target restano.
    Con una carta in mano i target non cambiano: si vende nella finestra di vendita."""
    st = S.settings()
    now = time.time()
    phase = cycle_phase(st, now)
    info = cycle_info(st)
    out = {"checked": now, "status": "ok", "note": "", "cycle": True, "cycle_phase": phase,
           "changed": prev.get("changed"), "phase": market_drift.wl_phase(now)}
    lp = S.last_price(pid)
    held = S.sim_open(pid) if S.is_sim(rule) else S.holdings.get(pid, 0)
    exp = cycle_expected(pid)
    out.update(rise_pct=exp["rise_pct"], rise_source=exp["source"], group=exp["group"])
    if not lp or not lp["price"]:
        out.update(status="no_price", note="in attesa del primo prezzo (siti o Web App)")
    else:
        market = lp["price"]
        out.update(market=market, price_ts=lp["ts"])
        if held:
            out["note"] = (f"carta in mano: in vendita a {rule['sell_price']} nella finestra {info['sell_label']}"
                           "; nell'ultima ora al prezzo del momento se in utile")
        elif phase == "buy":
            sell = round_price(market * (1 + exp["rise_pct"] / 100))
            max_buy = min(round_price(market), round_price(net_after_tax(sell) - st["cycle_min_profit"]))
            if st["stop_loss_enabled"] and st["stop_loss_pct"] > 0:
                max_buy = max_buy_covering_stop(sell, st["stop_loss_pct"], st["cycle_min_profit"], max_buy)
            if max_buy != rule["max_buy"] or sell != rule["sell_price"] or rule["min_profit"] != st["cycle_min_profit"]:
                S.save_rule({**rule, "max_buy": max_buy, "sell_price": sell, "min_profit": st["cycle_min_profit"]})
                rule = S.rule(pid)
                out["changed"] = now
                S.log(f"📅 Ciclo {name}: mercato {market}, compra ≤ {max_buy}, vendita {sell} "
                      f"(rialzo atteso {exp['rise_pct']}%, {exp['source']})")
                opp("cycle", player_id=pid, name=name, price=max_buy, sell=sell,
                    profit=net_after_tax(sell) - max_buy, ok=True, reason="target finestra acquisto",
                    market=market, rise_pct=exp["rise_pct"], rise_source=exp["source"], group=exp["group"])
            if max_buy < market * 0.9:
                out.update(status="unprofitable",
                           note=f"rialzo atteso {exp['rise_pct']}% troppo basso: per {st['cycle_min_profit']} di "
                                f"profitto servirebbe comprare a {max_buy} col mercato a {market}")
            else:
                out["note"] = (f"finestra acquisto ancora {info['buy_left_h']:.1f} h: compra ≤ {max_buy}, "
                               f"vendi {sell} ({info['sell_label']})")
            if exp["stable"] is False:
                out["note"] += (" · ⚠ carta non stabile (uscita da poco o in calo): il ciclo non e' stato "
                                "misurato su carte cosi'")
        else:
            out.update(status="wait", note=f"ciclo settimanale: si compra solo {info['buy_label']} "
                                           f"(tra {(info['next_buy'] - now) / 3600:.0f} h)")
    out.update(sell=rule["sell_price"], max_buy=rule["max_buy"])
    return out


def cycle_follow(futbin_id, simulate=False):
    """Mette in watchlist una carta dello storico con la regola del ciclo settimanale. simulate=True forza la
    simulazione sulla carta; altrimenti segue l'interruttore globale della simulazione del ciclo."""
    c = S.q("SELECT * FROM hist_cards WHERE futbin_id=?", (futbin_id,), one=True)
    if not c:
        return {"ok": False, "error": "carta non nello storico"}
    ea = c["ea_id"]
    if not ea:
        d = futbin_scan.player_details(futbin_scan.Fetcher(delay=0), {"futbin_id": futbin_id, "slug": c["slug"]}, "ps")
        ea = d.get("ea_id")
        if ea:
            S.x("UPDATE hist_cards SET ea_id=? WHERE futbin_id=?", (ea, futbin_id))
    if not ea:
        return {"ok": False, "error": "ID EA della carta non trovato su Futbin"}
    pid = int(ea)
    known = S.q("SELECT name, rating FROM playerdb WHERE id=?", (pid,), one=True)
    name = (known or {}).get("name") or c["name"] or f"Giocatore {pid}"
    notes = f"Futbin #{futbin_id} {c['revision'] or ''} · ciclo settimanale"
    S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at, notes) VALUES(?,?,?,?,?)",
        (pid, name, (known or {}).get("rating") or c["rating"], time.time(), notes))
    S.x("UPDATE players SET notes=? WHERE id=?", (notes, pid))
    st = S.settings()
    S.save_rule({**S.rule(pid), "enabled": 1, "simulate": 1 if simulate else AUTO_INHERIT, "cycle": 1,
                 "dip": 0, "min_profit": st["cycle_min_profit"], "max_holding": 1, "list_duration": 10800})
    prefetch_card(pid)
    _cycle_cache["data"] = None
    monitor_targets(pid, notify=False)
    S.log(f"📅 Segui col ciclo settimanale {name} ({pid}){' in simulazione' if S.is_sim(S.rule(pid)) else ''}"
          + ("" if known else " — ID non ancora nel database della Web App, controlla che sia la carta giusta"))
    S.bump()
    return {"ok": True, "player_id": pid}


def target_transition(pid, name, prev, out):
    """Registro occasioni: cambio di stato dei target (fermato, salito, non conveniente, attesa ciclo...)."""
    if out.get("status") != prev.get("status"):
        opp("target", player_id=pid, name=name, price=out.get("max_buy"), sell=out.get("sell"),
            ok=out.get("status") in ("ok", "wait"), reason=out.get("status"), note=out.get("note"),
            market=out.get("market"), pct_day=out.get("pct_day"), measured_pct_day=out.get("measured_pct_day"),
            cycle=bool(out.get("cycle")), prev=prev.get("status"))


def handle_opportunity(d):
    """Lo script segnala un'inserzione sotto il max_buy: decide se proporla. Ogni esito va nel registro occasioni."""
    res = _handle_opportunity(d)
    if res.get("reason") != "gia' proposta":  # la stessa inserzione segnalata di nuovo non conta
        pid = int(d["player_id"])
        rule = S.rule(pid)
        sell = S.target_sell(pid, rule)
        bin_ = int(d["bin"])
        ok = bool(res.get("created") or res.get("simulated"))
        reason = res.get("reason") or ("auto" if res.get("auto") else "proposta")
        market = (S.last_price(pid) or {}).get("price")
        profit = net_after_tax(sell) - bin_ if sell else None
        opp("listing", player_id=pid, name=player_label(pid), price=bin_, sell=sell,
            profit=profit, ok=ok, reason=reason,
            trade_id=str(d.get("trade_id")), max_buy=rule["max_buy"], cycle=S.is_cycle(rule),
            simulate=S.is_sim(rule), expires_in=d.get("expires_in"), market=market)
        # esiti negativi anche nel log testuale (fit della compravendita), throttle per motivo
        if not ok:
            skip_key = f"listing_skip:{pid}:{reason}"
            prev = S._signal_log.get(skip_key)
            now = time.time()
            if not (prev and prev[0] == reason and now - prev[1] < SIGNAL_LOG_EVERY_SEC):
                S._signal_log[skip_key] = (reason, now)
                name = player_label(pid) or pid
                fit = f"BIN {bin_}, max_buy {rule['max_buy']}"
                if sell is not None:
                    fit += f", vendita {sell}"
                if profit is not None:
                    fit += f", netto ~{profit}"
                if market is not None:
                    fit += f", mercato {market}"
                S.log(f"Inserzione scartata {name}: {reason} [{fit}]", "info")
    return res


def player_label(pid):
    """Nome dalla watchlist; tolto dalla watchlist, dal DB giocatori (che ha solo l'ID base: le carte
    speciali sono ID base + un multiplo di 2^24)."""
    return (S.q("SELECT name FROM players WHERE id=? AND name<>''", (pid,), one=True)
            or S.q("SELECT name FROM playerdb WHERE id=?", ((pid or 0) & 0xFFFFFF,), one=True)
            or S.q("SELECT name FROM hist_cards WHERE ea_id=? AND name<>'' LIMIT 1", (pid,), one=True)
            or S.q("SELECT name FROM opp_log WHERE player_id=? AND name<>'' ORDER BY id DESC LIMIT 1", (pid,), one=True)
            or {}).get("name")


def _handle_opportunity(d):
    pid = int(d["player_id"])
    bin_ = int(d["bin"])
    trade_id = str(d["trade_id"])
    st = S.settings()
    rule = S.rule(pid)
    player = S.q("SELECT * FROM players WHERE id=?", (pid,), one=True)
    if not player:
        return {"created": False, "reason": "giocatore non in watchlist"}
    sim = S.is_sim(rule)  # simulazione: stessi controlli, nessun acquisto vero
    if not st["trading_enabled"]:
        return {"created": False, "reason": "compravendita fermata"}
    if not rule["enabled"]:
        return {"created": False, "reason": "regola disattivata"}
    if S.is_cycle(rule) and cycle_phase(st) != "buy":
        return {"created": False, "reason": "ciclo settimanale: fuori dalla finestra di acquisto"}
    if S.is_dip(rule) and dip_position_open(pid):
        return {"created": False, "reason": "rimbalzo: posizione già aperta"}
    if S.is_dip(rule) and dip_open_count() >= st["dip_max_open"]:
        return {"created": False, "reason": "rimbalzo: posizione già aperta"}
    # niente rivalidazione Futbin a caldo qui (race col listing): solo se il piano e' gia' fresco
    ready, why = classic_plan_ready(pid, rule, st)
    if not ready:
        return {"created": False, "reason": why}
    entry_ok, entry_reason, _ = market_entry_guard(
        pid, rule, (S.target_state(pid) or {}).get("entry"), st)
    if not entry_ok:
        return {"created": False, "reason": entry_reason}
    if bin_ > rule["max_buy"]:
        return {"created": False, "reason": "sopra max_buy"}
    if max_single(st) and bin_ > max_single(st):
        return {"created": False, "reason": "sopra max_coins_per_buy"}
    if not sim and S.spent_today() + bin_ > st["daily_spend_limit"]:
        return {"created": False, "reason": "limite spesa giornaliero"}
    if at_max_holding(pid, rule):
        # non e' una pausa della regola: finche' la posizione e' aperta non se ne compra un'altra.
        # Dopo la vendita remove_after_sale toglie dalla watchlist (solo una nuova ricerca reinserisce).
        # holdings da solo non basta (heartbeat ogni 15 s con pile rilette ogni 3 min azzerava il conteggio).
        return {"created": False, "reason": "posizione aperta: aspetta la vendita"
                + (" (simulazione)" if sim else "")}
    if S.script.get("coins") is not None and S.script["coins"] < bin_:
        return {"created": False, "reason": "crediti insufficienti"}
    bud = S.budget()
    if bud["available"] is not None and bin_ > bud["available"]:
        return {"created": False, "reason": f"oltre il budget ({bud['available']} con riserva {bud['reserve_pct']}%)"}
    if S.q("SELECT id FROM proposals WHERE trade_id=?", (trade_id,), one=True) or \
            S.q("SELECT id FROM sim_trades WHERE trade_id=?", (trade_id,), one=True):
        return {"created": False, "reason": "gia' proposta"}
    if not sim and S.q("SELECT id FROM proposals WHERE player_id=? AND kind='buy' AND status IN ('pending','approved','executing')",
           (pid,), one=True):
        return {"created": False, "reason": "proposta gia' in corso per il giocatore"}
    if rule.get("keep"):
        trail = S.q("SELECT * FROM buy_trail WHERE player_id=?", (pid,), one=True)
        if S.settings()["buy_trail_pct"] and not rule.get("buy_now") and not (trail and trail["fired_ts"]):
            low = f", minimo toccato {trail['low']}" if trail else ""
            return {"created": False, "reason": f"solo acquisto: seguo il ribasso{low}"}
        sell, profit = 0, None
    else:
        sell = S.target_sell(pid, rule)
        if not sell:
            return {"created": False, "reason": "prezzo di vendita sconosciuto"}
        profit = net_after_tax(sell) - bin_
        if profit < rule["min_profit"]:
            return {"created": False, "reason": f"profitto {profit} < minimo {rule['min_profit']}"}
    # mercato vivo: freschezza, non comprare gia' in stop, costo dello stop coperto dal profitto.
    # Il rimbalzo e il ciclo non usano min(vendita, mercato): la loro uscita e' il prezzo della regola.
    live_reason = buy_live_gate(pid, bin_, rule, st)
    if live_reason:
        return {"created": False, "reason": live_reason}
    if sim and rule.get("keep"):
        return simulate_keep(player, trade_id, bin_)
    if sim:
        return simulate_buy(player, trade_id, bin_, sell, profit)
    ttl = st["proposal_ttl_sec"]
    exp_in = d.get("expires_in")
    if exp_in:
        ttl = max(5, min(ttl, int(exp_in) - 5))
    auto = S.is_auto("buy", rule)
    timing_msg = ""
    if auto:
        allow, timing_msg = auto_timing_allows("buy", pid, price=bin_)
        if not allow:
            auto = False
    prop = S.create_proposal("buy", pid, bin_, sell, trade_id=trade_id, ttl=ttl, auto=auto,
                             message=timing_msg if timing_msg and not auto else "")
    what = "da tenere in squadra" if rule.get("keep") else f"vendita {sell}, profitto ~{profit}"
    live = (S.last_price(pid) or {}).get("price")
    fit = f"fit: max_buy {rule['max_buy']}" + (f", mercato {live}" if live else "")
    if sell and profit is not None:
        fit += f", uscita {sell}, netto ~{profit}"
    if auto:
        S.log(f"Acquisto automatico #{prop}: {player['name']} a {bin_} ({what}) [{fit}]", "alert")
    else:
        extra = f" [{timing_msg}]" if timing_msg else ""
        S.log(f"Occasione: {player['name']} a {bin_} ({what}) -> proposta #{prop}{extra} [{fit}]",
              "info" if S.proposal(prop)["silent"] else "alert", notify=False)
    return {"created": True, "proposal_id": prop, "auto": auto}


def simulate_keep(player, trade_id, price):
    """Simulazione di solo acquisto: registra l'acquisto (carta tenuta, mai in vendita) e chiude la regola."""
    sid = S.x("INSERT INTO sim_trades(player_id, trade_id, status, buy_ts, buy_price, sell_price) VALUES(?,?,?,?,?,?)",
              (player["id"], trade_id, "kept", time.time(), price, 0))
    opp("trade", player_id=player["id"], name=player["name"], price=price, ok=True,
        reason="acquisto simulato (da tenere)", sim_id=sid)
    S.log(f"🧪 Simulazione: comprerei {player['name']} a {price} da tenere in squadra [#{sid}]", "alert",
          key=f"sim_buy:{player['id']}")
    keep_done(player["id"])
    if S.q("SELECT 1 FROM flip_plan WHERE player_id=?", (player["id"],), one=True):
        S.x("DELETE FROM flip_plan WHERE player_id=?", (player["id"],))
        S.log(f"🧪 Simulazione: la vendita della compravendita di {player['name']} non si simula", "info")
    return {"created": False, "simulated": True, "sim_id": sid, "reason": "simulazione"}


def keep_done(pid):
    """Solo acquisto concluso: la carta e' presa, la regola si spegne (un solo acquisto)."""
    S.save_rule({**S.rule(pid), "enabled": 0})
    S.x("DELETE FROM targets WHERE player_id=?", (int(pid),))


def update_buy_trail(pid, rule=None):
    """Solo acquisto (keep), come la vendita al massimo ma al contrario. Il prezzo della regola e' il massimo:
    quando la media dei siti ci arriva non si compra subito, si segna il minimo e lo si segue finche' scende.
    Si compra (la Web App cerca inserzioni <= max acquisto) quando il mercato risale di buy_trail_pct dal minimo
    toccato (il ribasso e' finito) oppure dopo buy_max_wait_h ore dal primo segnale. Se dopo il via non si e'
    comprato e il prezzo va sotto il minimo, il via si spegne e si segue di nuovo il ribasso."""
    rule = rule or S.rule(pid)
    if not rule.get("keep") or rule.get("buy_now") or not rule["enabled"] or not rule["max_buy"]:
        return None  # acquista ora: niente ribasso da seguire
    st = S.settings()
    pct = st["buy_trail_pct"]
    levels = signal_price_levels(pid)
    if not pct or not levels:
        return None
    price = levels[-1] if len(levels) > 1 else levels[0]  # media di consenso, come la vendita
    ceiling = rule["max_buy"]
    row = S.q("SELECT * FROM buy_trail WHERE player_id=?", (pid,), one=True)
    now = time.time()
    name = player_label(pid) or pid
    if row and row["ceiling"] != ceiling:  # prezzo della regola cambiato: si riparte
        S.x("DELETE FROM buy_trail WHERE player_id=?", (pid,))
        row = None
    if not row:
        if price > ceiling:  # come la vendita: conta la media dei siti, non una fonte sola
            return None
        row = {"armed_ts": now, "low": price, "low_ts": now, "fired_ts": None}
        S.log(f"🎯 {name} a {price}, sotto il prezzo di acquisto {ceiling}: non compro ancora, seguo il ribasso "
              f"(compro se risale del {pct:g}% dal minimo)", "info")
    elif price < row["low"]:
        row.update(low=price, low_ts=now)
        waited = st["buy_max_wait_h"] and now - row["armed_ts"] >= st["buy_max_wait_h"] * 3600
        if row["fired_ts"] and not waited:
            # via dato su un rimbalzo, nessun acquisto e nuovo minimo: il ribasso non era finito, si riparte
            row["fired_ts"] = None
            S.log(f"🎯 {name}: sceso a {price}, sotto il minimo del via: il ribasso continua, lo seguo di nuovo "
                  f"(compro se risale del {pct:g}%)", "info")
    fired = row["fired_ts"]
    if not fired:
        if price >= row["low"] * (1 + pct / 100):
            fired = now
            S.log(f"🛒 {name}: risalito a {price} dal minimo {row['low']}, il ribasso e' finito: compro a <= "
                  f"{ceiling}", "alert")
        elif st["buy_max_wait_h"] and now - row["armed_ts"] >= st["buy_max_wait_h"] * 3600:
            fired = now
            S.log(f"🛒 {name}: attesa massima {st['buy_max_wait_h']} h, minimo toccato {row['low']}: compro a <= "
                  f"{ceiling}", "alert")
    S.x("INSERT OR REPLACE INTO buy_trail(player_id, ceiling, armed_ts, low, low_ts, last, fired_ts)"
        " VALUES(?,?,?,?,?,?,?)", (pid, ceiling, row["armed_ts"], row["low"], row["low_ts"], price, fired))
    return S.q("SELECT * FROM buy_trail WHERE player_id=?", (pid,), one=True)


def buy_trail_state(pid):
    """Per la scheda: stato del trailing in acquisto (None se non armato)."""
    r = S.q("SELECT * FROM buy_trail WHERE player_id=?", (int(pid),), one=True)
    if r:
        r["trigger"] = round_price(r["low"] * (1 + S.settings()["buy_trail_pct"] / 100))
    return r


def simulate_buy(player, trade_id, price, sell, profit):
    """Simulazione: registra l'acquisto che si farebbe (e la messa in vendita al prezzo della regola) e avvisa."""
    sid = S.x("INSERT INTO sim_trades(player_id, trade_id, status, buy_ts, buy_price, sell_price) VALUES(?,?,?,?,?,?)",
              (player["id"], trade_id, "listed", time.time(), price, sell))
    opp("trade", player_id=player["id"], name=player["name"], price=price, sell=sell, profit=profit, ok=True,
        reason="acquisto simulato", sim_id=sid)
    S.log(f"🧪 Simulazione: comprerei {player['name']} a {price} e lo metterei in vendita a {sell} "
          f"(profitto ~{profit}) [#{sid}]", "alert", key=f"sim_buy:{player['id']}")
    return {"created": False, "simulated": True, "sim_id": sid, "reason": "simulazione"}


def _log_sell_trail(key, pid, name, event, reason, price=None, sell=None, ok=None, **data):
    """Log + opp_log sell_signal, con throttle sullo stesso stato (come buy signal)."""
    state = (event, reason, price, sell)
    prev = S._trail_log.get(key)
    now = time.time()
    if prev and prev[0] == state and now - prev[1] < SIGNAL_LOG_EVERY_SEC:
        return
    S._trail_log[key] = (state, now)
    mkt = ""
    if data.get("mean") is not None:
        mkt = f" media {data['mean']}"
        if data.get("max") is not None and data["max"] != data["mean"]:
            mkt += f", max {data['max']}"
    S.log(f"Trigger vendita {name}:{mkt} — {reason}", "info")
    opp("sell_signal", player_id=pid, name=name, price=price, sell=sell, ok=ok, reason=reason,
        event=event, trail_key=key, **data)


def trail_sell(key, pid, floor, price, reached, name=None, market_high=None):
    """Vendita al massimo (trailing take profit). `floor` = prezzo di vendita della regola, il minimo accettato;
    `price` = media di consenso (picco e pullback); `market_high` = sito piu' alto (se None = price);
    `reached` = almeno un sito ha toccato il minimo (primo segnale).
    Al primo segnale non si vende: si segna il massimo e lo si segue finche' sale. Si vende quando la media
    scende di sell_trail_pct dal massimo toccato restando al o sopra il minimo, oppure dopo sell_max_wait_h
    ore con mercato ancora al/sopra il minimo. Se media o max sono sotto il minimo non si lista al floor
    (punto 3: niente inserzione sopra un mercato crollato): si aspetta il rimbalzo; lo stop loss resta
    l'uscita di emergenza. Prezzo di listino = mercato del momento, mai sotto il minimo."""
    st = S.settings()
    pct = st["sell_trail_pct"]
    high = int(market_high if market_high is not None else price)
    row = S.q("SELECT * FROM sell_trail WHERE key=?", (key,), one=True)
    name = name or player_label(pid) or pid
    if not pct:
        if not reached:
            return None
        # senza trailing: vendi al minimo solo se almeno un sito e' ancora al floor (niente listino a vuoto)
        if high < floor:
            _log_sell_trail(key, pid, name, "wait_under",
                            f"senza trailing: max {high} sotto il minimo {floor}, aspetto rimbalzo",
                            price=price, sell=floor, ok=False, mean=price, max=high, floor=floor)
            return None
        return floor, f"senza trailing: mercato al minimo {floor}"
    if not row and not reached:
        return None
    now = time.time()
    if not row:
        row = {"key": key, "player_id": pid, "armed_ts": now, "peak": price, "peak_ts": now}
        how = "sopra" if price >= floor else "via max siti (media ancora sotto)"
        S.log(f"🎯 {name} a {price}, {how} il minimo di vendita {floor}: non vendo ancora, seguo il rialzo "
              f"(vendo se scende del {pct:g}% dal massimo)", "info")
        _log_sell_trail(key, pid, name, "armed",
                        f"trailing armato a {price}, minimo {floor}, vendo a -{pct:g}% dal massimo",
                        price=price, sell=floor, ok=False, mean=price, max=high, floor=floor, peak=price,
                        trail_pct=pct)
    elif price > row["peak"]:
        row.update(peak=price, peak_ts=now)
        _log_sell_trail(key, pid, name, "peak",
                        f"nuovo massimo trailing {price} (minimo {floor})",
                        price=price, sell=floor, ok=False, mean=price, max=high, floor=floor, peak=price)
    S.x("INSERT OR REPLACE INTO sell_trail(key, player_id, floor, armed_ts, peak, peak_ts, last) VALUES(?,?,?,?,?,?,?)",
        (key, pid, floor, row["armed_ts"], row["peak"], row["peak_ts"], price))
    stop = max(floor, row["peak"] * (1 - pct / 100))
    # mercato sotto il minimo: non listare al floor — aspetto rimbalzo (stop loss se crolla davvero)
    if price < floor or high < floor:
        why = (f"media {price} sotto il minimo {floor}, max {high}: aspetto rimbalzo"
               if price < floor else
               f"max {high} sotto il minimo {floor} (media {price}): aspetto rimbalzo")
        _log_sell_trail(key, pid, name, "wait_under", why, price=price, sell=floor, ok=False,
                        mean=price, max=high, floor=floor, peak=row["peak"], stop=int(stop))
        return None
    out = round_price(price)  # qui price >= floor
    # pullback sotto lo stop, oppure di nuovo al minimo dopo un picco sopra (se il 3% cade sotto il floor)
    pulled = price < stop or (price <= floor and row["peak"] > floor)
    if pulled:
        drop = (row["peak"] - price) / row["peak"] * 100 if row["peak"] else 0
        reason = f"sceso dal massimo {row['peak']} a {price} (-{drop:.1f}%)"
        _log_sell_trail(key, pid, name, "pullback", reason, price=out, sell=floor, ok=True,
                        mean=price, max=high, floor=floor, peak=row["peak"], stop=int(stop))
        return out, reason
    wait = st["sell_max_wait_h"]
    if wait and now - row["armed_ts"] >= wait * 3600:
        reason = f"attesa massima {wait} h, massimo toccato {row['peak']}"
        _log_sell_trail(key, pid, name, "max_wait", reason, price=out, sell=floor, ok=True,
                        mean=price, max=high, floor=floor, peak=row["peak"], wait_h=wait)
        return out, reason
    return None


def trail_state(pid):
    """Carte in attesa del massimo per un giocatore: minimo, massimo toccato, livello di vendita."""
    pct = S.settings()["sell_trail_pct"]
    return [{"key": r["key"], "floor": r["floor"], "peak": r["peak"], "last": r["last"], "armed_ts": r["armed_ts"],
             "stop": max(r["floor"], int(r["peak"] * (1 - pct / 100)))}
            for r in S.q("SELECT * FROM sell_trail WHERE player_id=?", (int(pid),))]


def check_sim_sales(pid, price):
    """Una carta simulata in vendita a S si considera venduta quando il prezzo minimo del mercato arriva a S
    o sopra: la nostra inserzione sarebbe la piu' economica. Col ciclo settimanale solo nella finestra di
    vendita; nell'ultima ora della finestra si vende al prezzo del momento se in utile."""
    if not S.settings()["trading_enabled"]:
        return
    rule = S.rule(pid)
    last_hour = False
    if S.is_cycle(rule):
        st = S.settings()
        if cycle_phase(st) != "sell":
            return
        last_hour = market_cycle.hours_left(time.time(), *cycle_windows(st)[1]) <= 1
    for t in S.q("SELECT * FROM sim_trades WHERE player_id=? AND status='listed'", (pid,)):
        key = f"sim:{t['id']}"
        if last_hour and net_after_tax(round_price(price)) > t["buy_price"]:
            sold_at = max(round_price(price), t["sell_price"] if price >= t["sell_price"] else 0)
        else:
            hit = trail_sell(key, pid, t["sell_price"], price, t["sell_price"] <= price,
                             f"🧪 {player_label(pid) or pid}")
            if not hit:
                continue
            sold_at = hit[0]
        S.x("DELETE FROM sell_trail WHERE key=?", (key,))
        if sold_at != t["sell_price"]:
            S.x("UPDATE sim_trades SET sell_price=? WHERE id=?", (sold_at, t["id"]))
            t["sell_price"] = sold_at
        profit = net_after_tax(sold_at) - t["buy_price"]
        S.x("UPDATE sim_trades SET status='sold', sold_ts=?, profit=? WHERE id=?", (time.time(), profit, t["id"]))
        name = (S.q("SELECT name FROM players WHERE id=?", (pid,), one=True) or {}).get("name") or pid
        hours = (time.time() - t["buy_ts"]) / 3600
        S.log(f"🧪 Simulazione: venderei {name} a {t['sell_price']} (comprato a {t['buy_price']}, "
              f"profitto netto {profit}, dopo {hours:.1f} h) [#{t['id']}]", "alert", key=f"sim_sell:{pid}")
        opp("sold", player_id=pid, name=name, price=t["buy_price"], sell=t["sell_price"], profit=profit, ok=profit > 0,
            reason="simulazione", hours=round(hours, 1), cycle=S.is_cycle(rule))


TARGET_SELL_SLACK = 0.02  # vendita fino al 2% sopra il minimo atteso: sulle carte liquide si vende comunque


def trade_owned_counts():
    """Acquisti/'tieni' senza vendita registrata, per giocatore. Fonte affidabile: lo script vede solo
    non assegnati e lista trasferimenti (ogni 3 min); i doppioni in club sparivano dal conteggio."""
    rows = S.q(
        "SELECT t.player_id, COUNT(*) c FROM trades t WHERE t.kind IN ('buy','keep','own') "
        "AND NOT EXISTS (SELECT 1 FROM trades x WHERE x.kind='sold' AND x.item_id=t.item_id "
        "AND COALESCE(t.item_id,'')<>'') GROUP BY t.player_id")
    return {int(r["player_id"]): int(r["c"]) for r in rows}


def owned_copies(pid):
    """Copie ancora nostre: trades aperti e holdings dello script (il massimo dei due)."""
    pid = int(pid)
    row = S.q("SELECT COUNT(*) c FROM trades t WHERE t.player_id=? AND t.kind IN ('buy','keep','own') "
              "AND NOT EXISTS (SELECT 1 FROM trades x WHERE x.kind='sold' AND x.item_id=t.item_id "
              "AND COALESCE(t.item_id,'')<>'')", (pid,), one=True)
    return max(int(row["c"] or 0), int(S.holdings.get(pid, 0) or 0))


def merge_holdings(reported):
    """Holdings dalla Web App, alzati con i trades aperti: un heartbeat con {} non azzera le copie
    ancora nostre (carta in club / doppione non nelle pile)."""
    out = {int(k): int(v) for k, v in (reported or {}).items()}
    for pid, n in trade_owned_counts().items():
        out[pid] = max(out.get(pid, 0), n)
    return out


def at_max_holding(pid, rule):
    """True se non va comprata un'altra copia: max_holding gia' raggiunto (0 = nessuna copia).
    Non spegne la regola: e' solo il tetto copie finche' la posizione e' aperta."""
    cap = int(rule.get("max_holding") or 0)
    held = S.sim_open(pid) if S.is_sim(rule) else owned_copies(pid)
    return held >= cap


def remove_after_sale(pid):
    """Dopo una vendita conclusa: se non restano copie aperte, toglie il giocatore dalla watchlist.
    Solo una nuova ricerca (o Segui a mano) puo' reinserirlo — non si resta in osservazione acquisto.
    Non usa holdings dello script: dopo la vendita restano spesso stale fino al prossimo heartbeat."""
    pid = int(pid or 0)
    if not pid:
        return
    if not S.q("SELECT 1 FROM players WHERE id=?", (pid,), one=True):
        return
    # copie ancora aperte nei trades (max_holding > 1 / solo vendita): resta per venderle
    open_n = S.q(
        "SELECT COUNT(*) c FROM trades t WHERE t.player_id=? AND t.kind IN ('buy','keep','own') "
        "AND NOT EXISTS (SELECT 1 FROM trades x WHERE x.kind='sold' AND x.item_id=t.item_id "
        "AND COALESCE(t.item_id,'')<>'')", (pid,), one=True)
    if int((open_n or {}).get("c") or 0) or S.sim_open(pid):
        return
    name = player_label(pid) or pid
    S.holdings.pop(pid, None)
    S.x("DELETE FROM players WHERE id=?", (pid,))
    S.x("DELETE FROM rules WHERE player_id=?", (pid,))
    S.x("DELETE FROM targets WHERE player_id=?", (pid,))
    S.x("DELETE FROM sell_trail WHERE player_id=?", (pid,))
    S.x("DELETE FROM buy_trail WHERE player_id=?", (pid,))
    S.site.pop(pid, None)
    S.site_warn.pop(pid, None)
    S.log(f"Tolto dalla watchlist dopo vendita: {name} ({pid}) — solo una nuova ricerca puo' reinserirlo",
          "info", key=f"remove_after_sale:{pid}")
    S.bump()


def dip_position_open(pid):
    """Carta ancora nostra (in club o in vendita) o un acquisto non chiuso.
    Usato dal rimbalzo e dal classico: finché è vero il prezzo di vendita della regola non si abbassa.
    Conta anche i buy senza item_id (appena eseguiti / non ancora agganciati), altrimenti auto_retarget
    cammina la vendita sotto il pareggio subito dopo l'acquisto."""
    pid = int(pid)
    if S.q("SELECT 1 FROM trades t WHERE t.kind='buy' AND t.player_id=? AND COALESCE(t.item_id,'')<>'' "
           "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='sold')",
           (pid,), one=True):
        return True
    # buy senza item_id: resta aperto finche' non arriva l'id (niente match per timestamp:
    # una sola vendita chiuderebbe tutti i buy anonimi dello stesso giocatore)
    if S.q("SELECT 1 FROM trades t WHERE t.kind='buy' AND t.player_id=? AND COALESCE(t.item_id,'')=''",
           (pid,), one=True):
        return True
    return bool(S.q("SELECT 1 FROM proposals WHERE player_id=? AND kind='buy' "
                    "AND status IN ('pending','approved','executing')", (pid,), one=True))


def holding_open(pid):
    """Carta nostra non ancora venduta (anche buy senza item_id). Non include proposte pending:
    quelle servono al rimbalzo per non aprire un secondo slot, ma non devono congelare i target
    classici ne' spegnere lo stop per rialzo mentre si e' ancora in cerca."""
    if owned_copies(pid) > 0:
        return True
    pid = int(pid)
    if S.q("SELECT 1 FROM trades t WHERE t.kind='buy' AND t.player_id=? AND COALESCE(t.item_id,'')<>'' "
           "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='sold')",
           (pid,), one=True):
        return True
    return bool(S.q(
        "SELECT 1 FROM trades t WHERE t.kind='buy' AND t.player_id=? AND COALESCE(t.item_id,'')=''",
        (pid,), one=True))


def dip_open_count():
    """Quante carte rimbalzo hanno già una posizione o un acquisto in corso."""
    n = 0
    for p in S.q("SELECT id FROM players"):
        if S.is_dip(S.rule(p["id"])) and dip_position_open(p["id"]):
            n += 1
    return n


def dip_tied_coins():
    """Crediti già dentro un rimbalzo aperto. Il disponibile di cassa li ha già persi, ma lo slot
    va misurato come se quella posizione non ci fosse: altrimenti l'unico acquisto cancella le altre carte."""
    total = 0
    for p in S.q("SELECT id FROM players"):
        if not S.is_dip(S.rule(p["id"])) or not dip_position_open(p["id"]):
            continue
        trade = S.q("SELECT price FROM trades t WHERE t.kind='buy' AND t.player_id=? AND COALESCE(t.item_id,'')<>'' "
                    "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='sold') "
                    "ORDER BY t.ts DESC", (p["id"],), one=True)
        if trade and trade["price"]:
            total += int(trade["price"])
            continue
        prop = S.q("SELECT price FROM proposals WHERE player_id=? AND kind='buy' "
                   "AND status IN ('pending','approved','executing') ORDER BY id DESC", (p["id"],), one=True)
        if prop and prop["price"]:
            total += int(prop["price"])
    return total


def dip_live_change(pid, st):
    """Variazione % tra il primo e l'ultimo prezzo vivo nella finestra. None se i punti non bastano.
    Serve solo a non comprare un crollo: la mediana di acquisto resta quella delle vendite Futbin."""
    since = time.time() - st["dip_lookback_h"] * 3600
    rows = S.q("SELECT price FROM prices WHERE player_id=? AND ts>=? AND price>0 ORDER BY ts", (int(pid), since))
    if len(rows) < 4 or not rows[0]["price"]:
        return None
    return round((rows[-1]["price"] - rows[0]["price"]) / rows[0]["price"] * 100, 1)


def dip_targets(pid, rule, prev, name):
    """Compra e vendi sulla mediana delle vendite (quella della ricerca), non sui BIN appena visti.
    Quei BIN sono già il calo: usarli come nuova mediana chiederebbe un altro ribasso e la ricerca si spegne.
    Con una posizione aperta la vendita non si muove."""
    st = S.settings()
    now = time.time()
    held = dip_position_open(pid)
    anchor = prev.get("anchor_scan") or rule.get("sell_price") or None
    sell_frozen = rule["sell_price"]
    out = {"checked": now, "status": "ok", "dip": True, "note": "", "held": held,
           "changed": prev.get("changed"), "anchor_scan": anchor}
    if not anchor:
        out.update(status="no_price", note="rimbalzo: in attesa della mediana vendite",
                   max_buy=rule["max_buy"], sell=sell_frozen)
        return out
    buy, sell_at, _ = futbin_scan.dip_prices(anchor, st["dip_pct"], st["dip_min_profit"])
    if not held and sell_at and st["stop_loss_enabled"] and st["stop_loss_pct"] > 0:
        # l'8% sotto la mediana spesso non paga tassa e stop: il massimo scende, o va a 0
        buy = max_buy_covering_stop(sell_at, st["stop_loss_pct"], st["dip_min_profit"], buy)
    sell = sell_frozen if held else sell_at
    out.update(market=int(anchor), sell=sell, max_buy=buy)
    change = dip_live_change(pid, st)
    if change is not None and change <= -st["dip_max_drop_pct"]:
        out.update(status="falling",
                   note=f"rimbalzo: calo {change}% nelle ultime {st['dip_lookback_h']} h, non compro")
    new_sell = sell_frozen if held else sell
    if buy != rule["max_buy"] or new_sell != rule["sell_price"] or rule["min_profit"] != st["dip_min_profit"]:
        S.save_rule({**rule, "max_buy": buy, "sell_price": new_sell, "min_profit": st["dip_min_profit"], "dip": 1})
        out["changed"] = now
        if not held and new_sell != rule["sell_price"]:
            S.log(f"Rimbalzo {name}: mediana vendite {anchor}, compra ≤ {buy}, vendi {new_sell}")
        elif buy != rule["max_buy"]:
            S.log(f"Rimbalzo {name}: compra ≤ {buy}" + (f", vendita ferma a {new_sell}" if held else ""))
    if held:
        extra = f"vendita bloccata a {new_sell} (mediana dell'acquisto)"
        out["note"] = (out["note"] + " · " if out["note"] else "") + extra
        out["sell"] = new_sell
    return out


def entry_metrics_from_points(points, source, st=None, measured_at=None):
    """Età e trend recente di una serie prezzi [(epoch secondi, prezzo)]."""
    st = st or S.settings()
    pts = sorted((float(t), int(p)) for t, p in (points or []) if t and p)
    history_h = round((pts[-1][0] - pts[0][0]) / 3600, 1) if len(pts) >= 2 else 0.0
    trend = futbin_scan.recent_trend_pct(pts, st["entry_trend_window_h"])
    return {"history_h": history_h, "trend_pct": trend, "source": source,
            "measured_at": float(measured_at or (pts[-1][0] if pts else time.time())),
            "window_h": st["entry_trend_window_h"]}


def entry_metrics_from_details(details, st=None):
    """Metriche già estratte dalla pagina Futbin durante scan/rivalidazione."""
    st = st or S.settings()
    return {"history_h": float(details.get("market_history_h") or details.get("daily_span_h") or 0),
            "trend_pct": details.get("trend_recent_pct", details.get("trend_12h_pct")), "source": "Futbin",
            "measured_at": time.time(), "window_h": st["entry_trend_window_h"]}


def market_entry_metrics(pid, stored=None, st=None):
    """Unisce storico persistito, prezzi locali e storico orario; il trend più recente vince."""
    st = st or S.settings()
    stored = stored or (S.target_state(pid) or {}).get("entry") or {}
    now = time.time()
    rows = S.q("SELECT ts, price FROM prices WHERE player_id=? AND ts>=? AND price>0 ORDER BY ts",
               (int(pid), now - max(48, st["entry_min_history_h"] * 2) * 3600))
    candidates = []
    if stored:
        candidates.append((1, dict(stored)))
    if rows:
        candidates.append((3, entry_metrics_from_points(
            [(r["ts"], r["price"]) for r in rows], "prezzi siti/Web App", st)))
    card = S.q("SELECT futbin_id FROM hist_cards WHERE ea_id=? ORDER BY last_seen DESC LIMIT 1",
               (int(pid),), one=True)
    if card:
        pts = hist_points(card["futbin_id"], days=max(2, int(st["entry_min_history_h"] / 24) + 1))
        if pts:
            candidates.append((2, entry_metrics_from_points(pts, "storico Futbin", st)))
    if not candidates:
        return {"history_h": 0.0, "trend_pct": None, "source": "nessun dato",
                "measured_at": now, "window_h": st["entry_trend_window_h"]}
    history_h = max(float(c.get("history_h") or 0) for _, c in candidates)
    usable = [(prio, c) for prio, c in candidates if c.get("trend_pct") is not None]
    chosen = max(usable, key=lambda x: (float(x[1].get("measured_at") or 0), x[0]))[1] if usable else \
        max(candidates, key=lambda x: (float(x[1].get("measured_at") or 0), x[0]))[1]
    return {**chosen, "history_h": round(history_h, 1), "window_h": st["entry_trend_window_h"]}


def market_entry_guard(pid, rule=None, stored=None, st=None):
    """Blocca l'ingresso finché il mercato non ha 24 h di storia ed è stabile/in recupero."""
    rule, st = rule or S.rule(pid), st or S.settings()
    if rule.get("keep"):
        return True, "", {"exempt": "keep"}
    need, window, max_drop = st["entry_min_history_h"], st["entry_trend_window_h"], st["entry_max_drop_pct"]
    if need <= 0:  # utile per migrazioni/test; dashboard e APK impongono almeno un'ora
        return True, "", {"exempt": "disabled"}
    m = market_entry_metrics(pid, stored, st)
    if float(m.get("history_h") or 0) < need:
        return False, f"stabilità: storico {m.get('history_h', 0):g}/{need:g} ore", m
    if m.get("trend_pct") is None:
        return False, f"stabilità: trend {window:g} ore non ancora disponibile", m
    if float(m["trend_pct"]) < -float(max_drop):
        return False, (f"stabilità: prezzo ancora in calo ({m['trend_pct']:+g}% in {window:g} ore, "
                       f"richiesto ≥ -{max_drop:g}%)"), m
    return True, (f"mercato stabile ({m['trend_pct']:+g}% in {window:g} ore, "
                  f"storico {m['history_h']:g} ore)"), m


def _stamp_target_refresh(pid, ok, note="", **extra):
    """Aggiorna targets.refreshed_at (e stato) senza spegnere la regola."""
    prev = S.target_state(pid) or {}
    now = time.time()
    prev.update({"refreshed_at": now, "refresh_ok": bool(ok), "checked": now, **extra})
    if note:
        prev["note"] = note
    if not ok and extra.get("status") in BLOCKED_STATUSES:
        prev["status"] = extra["status"]
    S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
        (int(pid), json.dumps(prev), now))
    return prev


def classic_refresh_due(pid, st=None):
    """True se i target classici vanno rivalidati dai percentili (impostazione target_refresh_h)."""
    st = st or S.settings()
    h = st.get("target_refresh_h") or 0
    if not h:
        return False
    prev = S.target_state(pid) or {}
    return time.time() - float(prev.get("refreshed_at") or 0) >= h * 3600


def refresh_classic_targets(pid, blocked=False):
    """Rivalida max_buy/sell_price dai percentili delle vendite (scan_buy_pct / scan_sell_pct), come Segui.
    Non applica budget/max_single (restano gate runtime). Fallimento strutturale → Bloccata; errore rete:
    non avanza refreshed_at e si ritenta al prossimo ciclo. Salta se in holding.
    blocked=True: anche con la regola spenta (carta in Bloccata da rivalutare, revalue_blocked)."""
    pid = int(pid)
    rule = S.rule(pid)
    if (not rule["enabled"] and not blocked) or rule.get("keep") or rule.get("sell_only") or S.is_cycle(rule) \
            or S.is_dip(rule):
        return {"ok": False, "reason": "non classico"}
    if holding_open(pid):
        return {"ok": False, "reason": "posizione aperta"}
    st = S.settings()
    name = player_label(pid) or pid
    card = futbin_card_for(pid)
    if not card or not card.get("futbin_id"):
        block_buy_watch(pid, "rivalidazione: carta Futbin assente")
        return {"ok": False, "reason": "carta Futbin assente"}
    try:
        f = _MemoFetcher(delay=0.5, retries=1)
        sold, source = _week_sales(f, card, pid)
        details = futbin_scan.player_details(f, card, "ps", st["entry_trend_window_h"])
        entry = entry_metrics_from_details(details, st)
        entry_ok, entry_reason, entry = market_entry_guard(pid, rule, entry, st)
        if not entry_ok:
            _stamp_target_refresh(pid, False, note=entry_reason, status="waiting_market", entry=entry)
            return {"ok": False, "waiting": True, "reason": entry_reason,
                    "calc": {"sales": len(sold), "source": source, "entry": entry}}
        stats = futbin_scan.analyse(sold, st["scan_buy_pct"] / 100, st["scan_sell_pct"] / 100)
        if not stats:
            block_buy_watch(pid, "rivalidazione: vendite insufficienti")
            return {"ok": False, "reason": "vendite insufficienti", "calc": {"sales": len(sold), "source": source}}
        futbin_scan.cap_sales_7d(stats, entry.get("history_h"))
        futbin_scan.apply_drift(stats, st["price_drift_pct_day"], calendar=st["wl_calendar"],
                                hold_hours=st["drift_hold_hours"])
        buy, sell = int(stats["buy_target"]), int(stats["sell_target"])
        min_p = int(rule["min_profit"] or st["min_trade_profit"] or 0)
        profit = net_after_tax(sell) - buy
        # come si e' arrivati ai target: per il popup del pulsante Rivalida
        calc = {"source": source, "sales": len(sold), "sales_per_hour": stats["sales_per_hour"],
                "sales_7d": stats["sales_7d"], "sales_7d_h": stats.get("sales_7d_h"),
                "sold_median": stats["sold_median"],
                "buy_pct": st["scan_buy_pct"], "sell_pct": st["scan_sell_pct"],
                "buy_pctl": buy, "sell_pctl": int(stats["sell_target_raw"]),
                "drift_pct_day": stats["drift_pct_day"], "hold_hours": st["drift_hold_hours"],
                "sell_drift": sell, "min_profit": min_p, "profit_pctl": profit}
        if profit < min_p:
            buy2 = round_price(net_after_tax(sell) - min_p)
            if buy2 > 0:
                buy, profit = buy2, net_after_tax(sell) - buy2
                calc["buy_for_profit"] = buy
        calc.update(buy=buy, sell=sell, profit=profit, roi_pct=round(profit / buy * 100, 2) if buy > 0 else None)
        if buy <= 0 or profit < min_p:
            block_buy_watch(pid, f"rivalidazione: non conveniente ({source})")
            return {"ok": False, "reason": "non conveniente", "calc": calc}
        old_buy, old_sell = rule["max_buy"], rule["sell_price"]
        S.save_rule({**rule, "max_buy": buy, "sell_price": sell})
        # nuovo riferimento mercato: la prossima monitor_targets non eredita base_market vecchio
        prev = _stamp_target_refresh(pid, True, note=f"rivalidato da {source}; {entry_reason}", status="ok",
                                     max_buy=buy, sell=sell, entry=entry)
        prev.pop("base_market", None)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
            (pid, json.dumps(prev), time.time()))
        if (buy, sell) != (old_buy, old_sell):
            S.log(f"Target {name} rivalidati ({source}): max acquisto {old_buy} → {buy}, "
                  f"vendita {old_sell} → {sell}", "info", key=f"refresh:{pid}")
        return {"ok": True, "buy": buy, "sell": sell, "source": source, "old_buy": old_buy, "old_sell": old_sell,
                "calc": calc}
    except Exception as e:
        # rete/temporaneo: non Bloccata; non avanzare refreshed_at cosi' classic_refresh_due resta true
        print("refresh_classic_targets:", e, flush=True)
        prev = S.target_state(pid) or {}
        now = time.time()
        prev.update({"refresh_ok": False, "checked": now, "note": f"rivalidazione fallita: {e}"})
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
            (pid, json.dumps(prev), now))
        return {"ok": False, "reason": str(e)}


# stati dei target che tengono una carta in Bloccata con la regola spenta (non spenta a mano)
BLOCKED_STATUSES = ("stopped", "unprofitable", "over_budget")


def _pending_buy_sum(pid):
    return S.q("SELECT COALESCE(SUM(price),0) s FROM proposals WHERE kind='buy' AND player_id=? "
               "AND status IN ('pending','approved','executing')", (int(pid),), one=True)["s"]


def buy_room(pid, st=None, bud=None):
    """Quanto puo' spendere adesso un acquisto della carta: crediti − riserva − in corso (senza le proposte
    della carta stessa) e il max singolo se impostato. None con crediti sconosciuti (Web App non aperta)."""
    st = st or S.settings()
    bud = bud or S.budget()
    if bud["available"] is None:
        return None
    room = bud["available"] + _pending_buy_sum(pid)
    cap = max_single(st)
    return min(room, cap) if cap else room


def list_buy_room(pid, allocated=0, st=None):
    """Come buy_room, meno il max acquisto gia' tenuto dalle carte prima in lista (allocated).
    Il budget e' quello di adesso (crediti, riserva, proposte in corso), non una fotografia iniziale."""
    if not allocated:
        return buy_room(pid, st)
    st = st or S.settings()
    bud = S.budget()
    if bud["available"] is None:
        return None
    pool = bud["available"] - int(allocated) + _pending_buy_sum(pid)
    if pool < 0:
        pool = 0
    cap = max_single(st)
    return min(pool, cap) if cap else pool


def over_budget_note(max_buy, room, shared=False):
    extra = " − carte prima in lista" if shared else ""
    return (f"oltre il budget: max acquisto {coins(max_buy)} > spendibile {coins(room)} "
            f"(crediti − riserva − in corso{extra})")


def pause_if_over_budget(pid, allocated=0, st=None):
    """Se il max acquisto non sta nel credito rimasto, mette in pausa (Bloccata, over_budget).
    Non tocca solo vendita, ciclo, rimbalzo e chi ha gia' la carta: non stanno comprando.
    False se i crediti non si conoscono o se la carta ci sta (o era gia' ferma)."""
    st = st or S.settings()
    rule = S.rule(pid)
    if not rule["enabled"] or not rule.get("max_buy"):
        return False
    if rule.get("sell_only") or S.is_cycle(rule) or S.is_dip(rule) or holding_open(pid):
        return False
    room = list_buy_room(pid, allocated, st)
    if room is None or rule["max_buy"] <= room:
        return False
    note = over_budget_note(rule["max_buy"], room, shared=bool(allocated))
    if rule.get("keep"):
        pause_keep_watch(pid, note, status="over_budget")
    else:
        block_buy_watch(pid, note, status="over_budget")
    return True


def settle_list_credit(pid, allocated, st=None):
    """Dopo la rivalida di una carta, in ordine di lista: pausa se non sta nel credito rimasto;
    se resta in cerca, il suo max occupa il credito per le carte dopo. La simulazione si puo' fermare
    ma non trattiene crediti veri."""
    st = st or S.settings()
    pause_if_over_budget(pid, allocated, st)
    rule = S.rule(pid)
    if not rule["enabled"] or not rule.get("max_buy") or S.is_sim(rule) or holding_open(pid):
        return allocated
    if rule.get("sell_only"):
        return allocated
    # ciclo e rimbalzo non passano in Bloccata da qui, ma se possono comprare adesso occupano il credito
    if S.is_dip(rule) and not st.get("dip_enabled"):
        return allocated
    if S.is_cycle(rule) and cycle_phase() != "buy":
        return allocated
    return allocated + max(0, int(rule["max_buy"]) - int(_pending_buy_sum(pid)))


def block_buy_watch(pid, reason, status="unprofitable"):
    """Fuori target (ribasso non conveniente, rialzo oltre rise_stop, o rivalida percentili fallita):
    passa in Bloccata (regola off). Poi prune_blocked puo' toglierla. Non tocca keep/solo vendita/ciclo/dip."""
    pid = int(pid)
    rule = S.rule(pid)
    if rule.get("keep") or rule.get("sell_only") or S.is_cycle(rule) or S.is_dip(rule):
        return False
    if not rule["enabled"] and (S.target_state(pid) or {}).get("status") in BLOCKED_STATUSES:
        _stamp_target_refresh(pid, False, note=reason, status=status)  # resta in Bloccata col motivo nuovo
        return False  # gia' in Bloccata
    sim_only = S.is_sim(rule)
    S.save_rule({**rule, "enabled": 0})
    for pr in S.q("SELECT id FROM proposals WHERE player_id=? AND kind='buy' AND status='pending'", (pid,)):
        S.set_status(pr["id"], "rejected", reason)
    _stamp_target_refresh(pid, False, note=reason, status=status)
    name = player_label(pid) or pid
    S.log(f"{'🧪 ' if sim_only else ''}⛔ {name}: passato in Bloccata — {reason}",
          "alert", notify=False, key=f"blocked:{pid}")
    S.bump()
    return True


def pause_keep_watch(pid, reason, status="stopped"):
    """Solo acquisto: mercato salito troppo dal prezzo iniziale → Bloccata (regola off) e notifica.
    Resta in Bloccata finche' non si riattiva a mano: prune_blocked non la toglie (niente vendita stimata)."""
    pid = int(pid)
    rule = S.rule(pid)
    if not rule.get("keep"):
        return False
    prev = S.target_state(pid) or {}
    keep_base = prev.get("keep_base") or rule["max_buy"]
    if not rule["enabled"] and prev.get("status") in BLOCKED_STATUSES:
        _stamp_target_refresh(pid, False, note=reason, status=status, keep=True,
                              max_buy=rule["max_buy"], sell=0, keep_base=keep_base,
                              market=prev.get("market"))
        return False
    sim_only = S.is_sim(rule)
    S.save_rule({**rule, "enabled": 0})
    for pr in S.q("SELECT id FROM proposals WHERE player_id=? AND kind='buy' AND status='pending'", (pid,)):
        S.set_status(pr["id"], "rejected", reason)
    _stamp_target_refresh(pid, False, note=reason, status=status, keep=True,
                          max_buy=rule["max_buy"], sell=0, keep_base=keep_base,
                          market=prev.get("market"))
    name = player_label(pid) or pid
    S.log(f"{'🧪 ' if sim_only else ''}⛔ {name}: passato in Bloccata — {reason}",
          "alert", notify=True, key=f"blocked:{pid}")
    S.bump()
    return True


def classic_plan_ready(pid, rule=None, st=None):
    """Il piano classico e' valido per cercare/comprare: rivalidazione percentili fresca e non in Bloccata.
    Se e' scaduta aspetta il monitor (rivalida); non spegne qui."""
    rule = rule or S.rule(pid)
    st = st or S.settings()
    if rule.get("keep") or rule.get("sell_only") or S.is_cycle(rule) or S.is_dip(rule) \
            or not st.get("target_refresh_h"):
        return True, ""
    if not rule["enabled"]:
        return False, "in Bloccata"
    prev = S.target_state(pid) or {}
    if classic_refresh_due(pid, st):
        return False, "in attesa rivalidazione target"
    if prev.get("status") == "waiting_market":
        return False, prev.get("note") or "in attesa di stabilità del mercato"
    if prev.get("status") in BLOCKED_STATUSES and prev.get("refresh_ok") is False:
        return False, prev.get("note") or "in Bloccata"
    return True, ""


def monitor_targets(pid, notify=True, _skip_percentile=False):
    """Controllo unificato classico: (1) rivalida percentili se dovuta → nuovi target o Bloccata;
    (2) mercato in ribasso → auto_retarget; se fuori banda, prova percentili poi Bloccata;
    (3) mercato in rialzo → stessi percentili, poi Bloccata se oltre rise_stop_pct.
    Keep/ciclo/dip: percorsi dedicati. _skip_percentile: riesame mercato dopo un refresh anticipato."""
    pid = int(pid)
    rule = S.rule(pid)
    prev = S.target_state(pid) or {}
    if not rule["enabled"]:
        # Bloccata (rialzo o ribasso): lo stato resta visibile finche' non si riattiva
        if prev.get("status") not in BLOCKED_STATUSES:
            S.x("DELETE FROM targets WHERE player_id=?", (pid,))
        return None
    name = player_label(pid) or pid
    if rule.get("keep"):
        # solo acquisto: max_buy scende alle rivalide; rialzo oltre rise_stop_pct dal mercato di avvio → Bloccata
        # (stesso criterio della compravendita: riferimento = mercato quando i target sono fissati, non il max_buy,
        # altrimenti un mercato gia' sopra il prezzo di partenza spegnerebbe subito la regola)
        st = S.settings()
        lp = S.steady_price(pid)
        market = lp["price"] if lp else None
        if prev.get("status") == "stopped" and prev.get("keep"):
            keep_base = market  # riattivata a mano: nuovo riferimento = mercato di adesso
        elif prev.get("keep_base"):
            keep_base = prev["keep_base"]
        else:
            keep_base = market  # primo prezzo visto dopo Avvia
        stop_pct = st.get("rise_stop_pct") or 0
        if market and keep_base and stop_pct > 0:
            rise = round((market - keep_base) / keep_base * 100, 1)
            if rise >= stop_pct:
                drop = round((market - rule["max_buy"]) / market * 100) if rule["max_buy"] else 0
                note = (f"fase acquisto fermata: mercato salito a {market} (+{rise}% dal mercato di partenza "
                        f"{keep_base}), per comprare a {rule['max_buy']} servirebbe un crollo del {drop}%. "
                        "Rivedi il prezzo e riattiva a mano")
                pause_keep_watch(pid, note, status="stopped")
                out = {"checked": time.time(), "status": "stopped", "keep": True, "max_buy": rule["max_buy"],
                       "sell": 0, "market": market, "keep_base": keep_base, "rise_pct": rise, "note": note}
                target_transition(pid, name, prev, out)
                return out
        trail = buy_trail_state(pid)
        out = {"checked": time.time(), "status": "ok", "keep": True, "max_buy": rule["max_buy"], "sell": 0,
               "market": market, "keep_base": keep_base,
               "note": (f"acquista ora: compro alla prima inserzione a <= {rule['max_buy']}"
                        if rule.get("buy_now") else
                        f"solo acquisto: minimo toccato {trail['low']}, compro quando risale a {trail['trigger']}"
                        if trail and not trail["fired_ts"] else
                        f"solo acquisto: ribasso finito, compro fino al mercato + {st['buy_trail_pct']:g}%"
                        if trail else
                        f"solo acquisto: aspetto che il mercato scenda a {rule['max_buy']}")}
        plan = S.q("SELECT sell_mode, sell_price FROM flip_plan WHERE player_id=?", (pid,), one=True)
        if plan:
            out.update(flip=True, note=out["note"].replace("solo acquisto", "compravendita", 1)
                       .replace("acquista ora", "compravendita", 1)
                       + f"; poi {flip_sell_text(plan['sell_mode'], plan['sell_price'])}")
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), out["checked"]))
        return out
    if rule.get("sell_only"):  # solo vendita: il minimo lo decide l'utente, nessun retarget ne' acquisto
        lp = S.steady_price(pid)
        own = own_open_count(pid)
        out = {"checked": time.time(), "status": "ok", "sell_only": True, "max_buy": 0,
               "sell": rule["sell_price"], "market": lp["price"] if lp else None,
               "note": (f"solo vendita: {own} carta/e della rosa, vendo da {rule['sell_price']} seguendo il rialzo"
                        if own else "solo vendita: verifico nella Web App che la carta sia nella rosa e vendibile")}
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), out["checked"]))
        return out
    if S.is_cycle(rule):  # ciclo settimanale: niente calo atteso ne' stop per rialzo, i target li fissa il ciclo
        entry_ok, entry_reason, entry = market_entry_guard(pid, rule, prev.get("entry"))
        if not entry_ok:
            out = {"checked": time.time(), "status": "waiting_market", "cycle": True,
                   "max_buy": rule["max_buy"], "sell": rule["sell_price"], "entry": entry, "note": entry_reason}
            target_transition(pid, name, prev, out)
            S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
                (pid, json.dumps(out), out["checked"]))
            return out
        out = cycle_targets(pid, rule, prev, name)
        out["entry"] = entry
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), out["checked"]))
        return out
    if S.is_dip(rule):
        st = S.settings()
        if not st["dip_enabled"]:
            # spento: non ricadere nel classico (abbasserebbe la vendita e potrebbe fermare la regola)
            out = {"checked": time.time(), "status": "paused", "dip": True, "note": "rimbalzo in pausa",
                   "max_buy": rule["max_buy"], "sell": rule["sell_price"], "changed": prev.get("changed"),
                   "anchor_scan": prev.get("anchor_scan")}
            target_transition(pid, name, prev, out)
            S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
                (pid, json.dumps(out), out["checked"]))
            return out
        entry_ok, entry_reason, entry = market_entry_guard(pid, rule, prev.get("entry"), st)
        if not entry_ok:
            out = {"checked": time.time(), "status": "waiting_market", "dip": True,
                   "max_buy": rule["max_buy"], "sell": rule["sell_price"], "entry": entry,
                   "anchor_scan": prev.get("anchor_scan"), "note": entry_reason}
            target_transition(pid, name, prev, out)
            S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
                (pid, json.dumps(out), out["checked"]))
            return out
        out = dip_targets(pid, rule, prev, name)
        out["entry"] = entry
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), out["checked"]))
        return out
    st = S.settings()
    now = time.time()
    did_percentile = False
    # (1) nuovi target da percentili Futbin se scaduti
    if not _skip_percentile and classic_refresh_due(pid, st) and not holding_open(pid):
        refresh_classic_targets(pid)
        did_percentile = True
        rule = S.rule(pid)
        prev = S.target_state(pid) or {}
        if not rule["enabled"]:
            return prev  # Bloccata dalla rivalida
        # il max nuovo deve stare nei crediti di adesso (crediti − riserva − in corso)
        if pause_if_over_budget(pid, st=st):
            return S.target_state(pid) or {}
    entry_ok, entry_reason, entry = market_entry_guard(pid, rule, prev.get("entry"), st)
    if not entry_ok:
        out = {"checked": now, "status": "waiting_market", "note": entry_reason,
               "phase": market_drift.wl_phase(now), "entry": entry, "max_buy": rule["max_buy"],
               "sell": rule["sell_price"], "refreshed_at": prev.get("refreshed_at"),
               "refresh_ok": prev.get("refresh_ok")}
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
            (pid, json.dumps(out), now))
        return out
    out = {"checked": now, "status": "ok", "note": "", "phase": market_drift.wl_phase(now),
           "changed": prev.get("changed"), "refreshed_at": prev.get("refreshed_at"),
           "refresh_ok": prev.get("refresh_ok"), "entry": entry}
    lp = S.steady_price(pid)
    if not lp or not lp["price"]:
        out.update(status="no_price", note="in attesa del primo prezzo (siti o Web App)")
    else:
        market = lp["price"]
        exp = S.expected_price(pid, market)
        out.update(market=market, price_ts=lp["ts"], expected=exp["price"], pct_day=exp["pct_day"],
                   measured_pct_day=exp["measured_pct_day"])
        sell = S.target_sell(pid, rule)
        new_sell = sell
        held = holding_open(pid)
        out["held"] = held
        if rule["sell_price"] and not held:
            # con la carta già comprata la vendita non si abbassa: è il passo che ha portato
            # 59.500 a 45.750, sotto il pareggio. Lo stop loss resta l'uscita se il mercato crolla.
            ceiling = round_price(min(market, exp["price"]) * (1 + TARGET_SELL_SLACK))
            new_sell = min(sell, ceiling)
        raw_buy = net_after_tax(new_sell) - rule["min_profit"] if new_sell else 0
        new_buy = rule["max_buy"]
        # in holding non si ritocca neanche il max acquisto: la regola resta in watchlist ma non snipa
        # un'altra copia finche' owned_copies/at_max_holding la bloccano; i target vendita restano fermi
        if rule["max_buy"] and new_sell and not held:
            ceiling = min(rule["max_buy"], round_price(max(raw_buy, 150)))
            if st["stop_loss_enabled"] and st["stop_loss_pct"] > 0:
                new_buy = max_buy_covering_stop(new_sell, st["stop_loss_pct"], rule["min_profit"], ceiling)
            else:
                new_buy = ceiling
        out.update(sell=new_sell, max_buy=new_buy)
        changed = new_sell != sell or new_buy != rule["max_buy"]
        if changed and st["auto_retarget"]:
            S.save_rule({**rule, "sell_price": new_sell if rule["sell_price"] else 0, "max_buy": new_buy})
            out["changed"] = now
            what = [f"vendita {sell} → {new_sell}" if new_sell != sell else "",
                    f"max acquisto {rule['max_buy']} → {new_buy}" if new_buy != rule["max_buy"] else ""]
            S.log(f"Target {name} adeguati al mercato ({market}, atteso {exp['pct_day']}%/giorno): "
                  + ", ".join(w for w in what if w))
            rule = S.rule(pid)
        elif changed:
            out.update(status="stale", note=f"target da rivedere: vendita {new_sell}, max acquisto {new_buy}")
        # mercato di riferimento: quello di quando i target sono stati fissati (o riattivati a mano dopo uno stop)
        same = prev.get("max_buy") == new_buy and prev.get("sell") == new_sell and prev.get("status") != "stopped"
        base = prev.get("base_market") if same and prev.get("base_market") else market
        rise = round((market - base) / base * 100, 1) if base else 0
        out.update(base_market=base, rise_pct=rise)
        stop_pct = st["rise_stop_pct"]
        out_of_band_down = bool(new_sell and (raw_buy < 150 or (new_buy and new_buy < market * 0.5)))
        out_of_band_up = bool(sell and market > sell * 1.10)
        hard_rise = bool(stop_pct and new_buy and rise >= stop_pct)
        # fuori banda su o giu': prima nuovi percentili (se rivalida attiva e non appena fatta)
        if (not held and (out_of_band_down or hard_rise or out_of_band_up)
                and not _skip_percentile and not did_percentile and st.get("target_refresh_h")):
            refresh_classic_targets(pid)
            if not S.rule(pid)["enabled"]:
                return S.target_state(pid) or {}
            if pause_if_over_budget(pid, st=st):
                return S.target_state(pid) or {}
            return monitor_targets(pid, notify=notify, _skip_percentile=True)
        # (2) ribasso: ancora fuori target in basso → Bloccata
        if out_of_band_down:
            note = (f"non conveniente: col mercato a {market} e calo atteso {exp['pct_day']}%/giorno "
                    f"il profitto minimo {rule['min_profit']} non si raggiunge")
            out.update(status="unprofitable", note=note)
            if not held and prev.get("status") != "unprofitable":
                block_buy_watch(pid, note, status="unprofitable")
                out["refreshed_at"] = (S.target_state(pid) or {}).get("refreshed_at")
                out["refresh_ok"] = False
                target_transition(pid, name, prev, out)
                S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
                    (pid, json.dumps(out), now))
                return out
        # (3) rialzo: ancora fuori → Bloccata (hard) o avviso rising
        if hard_rise and not held:
            drop = round((market - new_buy) / market * 100)
            note = (f"fase acquisto fermata: mercato salito a {market} (+{rise}% da {base}), per comprare "
                    f"a {new_buy} servirebbe un crollo improvviso del {drop}%, con la rivendita a {new_sell} "
                    "a rischio. Rivedi i target e riattiva a mano")
            out.update(status="stopped", note=note)
            block_buy_watch(pid, note, status="stopped")
            out["refreshed_at"] = (S.target_state(pid) or {}).get("refreshed_at")
            out["refresh_ok"] = False
        elif out_of_band_up:
            out.update(status="rising", note=f"prezzo salito a {market}, sopra la vendita {sell}: "
                                             "valuta di alzare i target (non cambiano da soli)")
        if now - lp["ts"] > max(3 * S.price_every_min(pid, st) * 60, 3600):
            out["note"] = (out["note"] + " · " if out["note"] else "") + "prezzo non aggiornato (monitoraggio fermo?)"
    # non perdere il clock di rivalidazione percentili quando si riscrive lo stato
    if prev.get("refreshed_at") and "refreshed_at" not in out:
        out["refreshed_at"] = prev["refreshed_at"]
    if "refresh_ok" in prev and "refresh_ok" not in out:
        out["refresh_ok"] = prev["refresh_ok"]
    target_transition(pid, name, prev, out)
    S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), now))
    return out


def price_fresh_sec(st=None):
    """Finestra di freschezza prezzi siti / last_price per i segnali di sniping."""
    st = st or S.settings()
    return max(2 * st["price_check_every_min"] * 60, 3600)


def buy_market_price(pid, st=None, refresh=True):
    """Prezzo vivo per validare un acquisto. Piu' stretto di price_fresh_sec: se e' vecchio prova un
    refresh mirato dai siti (solo cache S.site + riga prices), senza monitor_targets/check_sell:
    altrimenti l'occasione potrebbe comprare con una regola gia' ritoccata o spenta dal refresh."""
    st = st or S.settings()
    fresh = st["buy_price_fresh_sec"]
    now = time.time()

    def _from_site():
        r = S.site.get(pid)
        if r and r.get("price") and now - r.get("ts", 0) <= fresh:
            return int(r["price"])
        return None

    def _from_last():
        lp = S.last_price(pid)
        if lp and lp.get("price") and now - (lp.get("ts") or 0) <= fresh:
            return int(lp["price"])
        return None

    m = _from_site() or _from_last()
    if m is not None:
        return m
    if not refresh or not st.get("site_prices"):
        return None
    try:
        card = futbin_card_for(pid)
        page = None
        fetcher = futbin_scan.Fetcher(delay=0.5, retries=1)
        # come site_price_check ma senza record_price/monitor_targets (niente retarget a meta' gate)
        if FUTBIN_LOCK.acquire(blocking=False):
            html_page = None
            try:
                if card:
                    html_page = fetcher.get(
                        f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/{futbin_scan.card_slug(card)}")
                else:
                    card, html_page = futbin_lookup(pid, fetcher)
            except Exception as e:
                print("buy_market_price futbin:", e, flush=True)
            finally:
                FUTBIN_LOCK.release()
            page = (lambda: html_page) if html_page else None
        r = site_prices.consensus(pid, page)
        S.site[pid] = r
        if r.get("price"):
            S.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(?,?,?,?,?)",
                (pid, time.time(), round_price(r["price"]), 0, "siti"))
    except Exception as e:
        print("buy_market_price refresh:", e, flush=True)
    now = time.time()
    return _from_site() or _from_last()


def keep_buy_cap(market, rule, st):
    """Solo acquisto: prezzo massimo per inserzione = mercato + buy_trail_pct, mai oltre il max della regola.
    Acquista ora: qualsiasi inserzione fino al max della regola."""
    if not st["buy_trail_pct"] or rule.get("buy_now"):
        return rule["max_buy"]
    return min(rule["max_buy"], round_price(market * (1 + st["buy_trail_pct"] / 100)))


def stop_resume_price(buy, pct):
    """Prezzo a cui lo stop rivende dopo aver tenuto il crollo: il gradino sopra stop_floor * 0,97.
    Stesso conto di check_sell_signal. 0 se lo stop non c'e'."""
    if not buy or not pct or float(pct) <= 0:
        return 0
    floor = round_price(float(buy) * (1 - float(pct) / 100))
    raw = floor * 0.97
    resume = round_price(raw)
    if resume < raw:
        resume += price_step(resume)
    return resume


def stop_loss_cost(buy, pct):
    """Monete perse se lo stop vende al prezzo di ripartenza (tassa EA gia' tolta). 0 se lo stop non c'e'."""
    resume = stop_resume_price(buy, pct)
    if not resume:
        return 0
    return max(0, int(buy) - net_after_tax(resume))


def max_buy_covering_stop(sell, pct, min_profit, ceiling):
    """Massimo acquisto, sul passo EA e non oltre ceiling, il cui netto verso sell copre
    min_profit e la perdita dello stop a quel prezzo. 0 se nessun prezzo ci arriva."""
    if not sell or not ceiling or int(ceiling) <= 0:
        return 0
    need_min = int(min_profit or 0)
    room = net_after_tax(sell) - need_min
    buy = round_price(min(int(ceiling), room)) if room > 0 else 0
    if buy > int(ceiling):
        buy = round_price(ceiling)
    seen = set()
    while buy >= 150 and buy not in seen:
        seen.add(buy)
        profit = net_after_tax(sell) - buy
        need = max(need_min, stop_loss_cost(buy, pct))
        if profit >= need and buy <= int(ceiling):
            return buy
        nxt = step_down(buy)
        if nxt >= buy:
            break
        buy = nxt
    return 0


def buy_live_gate(pid, bin_, rule, st):
    """Cancelli sull'acquisto rispetto al mercato vivo. Ritorna un motivo di rifiuto o None se ok.
    - sempre: prezzo fresco (con refresh se stale) e non gia' in zona stop-loss (come check_sell_signal)
    - classico: uscita realistica = min(vendita regola, mercato)
    - rimbalzo e ciclo: uscita = vendita della regola (il vivo sta sotto per costruzione, o la vendita e' dopo)
    - se lo stop e' acceso, il profitto di quell'uscita deve coprire la perdita dello stop al prezzo di ripartenza"""
    if rule.get("keep"):
        # solo acquisto: niente uscita a mercato, ma non si compra se lo stop scatterebbe subito
        m = buy_market_price(pid, st)
        if m is None:
            return "prezzo non fresco per acquisto"
        if st["stop_loss_enabled"] and st["stop_loss_pct"] > 0 and m <= bin_ * (1 - st["stop_loss_pct"] / 100):
            return f"gia' in stop loss (mercato {m}, acquisto {bin_})"
        # dopo il via non si paga fino al massimo della regola: al piu' mercato + buy_trail_pct
        cap = keep_buy_cap(m, rule, st)
        if bin_ > cap:
            return f"solo acquisto: {bin_} sopra il mercato {m} + {st['buy_trail_pct']:g}% ({cap})"
        return None
    m = buy_market_price(pid, st)
    if m is None:
        return "prezzo non fresco per acquisto"
    if st["stop_loss_enabled"] and st["stop_loss_pct"] > 0 and m <= bin_ * (1 - st["stop_loss_pct"] / 100):
        return f"gia' in stop loss (mercato {m}, acquisto {bin_})"
    sell = S.target_sell(pid, rule)
    if not sell:
        return None  # lo gestisce il ramo sell sconosciuto
    if S.is_dip(rule) or S.is_cycle(rule):
        exit_px = int(sell)
    else:
        exit_px = min(int(sell), int(m))
    profit = net_after_tax(exit_px) - bin_
    floor = int(rule["min_profit"] or 0)
    cost = stop_loss_cost(bin_, st["stop_loss_pct"]) if (
        st["stop_loss_enabled"] and st["stop_loss_pct"] > 0) else 0
    if profit < max(floor, cost):
        if cost > floor and profit >= floor:
            return (f"stop loss: profitto {profit} non copre la perdita dello stop ({cost}"
                    + ("" if S.is_dip(rule) or S.is_cycle(rule) else f", mercato {m}") + ")")
        if S.is_dip(rule) or S.is_cycle(rule):
            return f"profitto {profit} < minimo {max(floor, cost)}"
        return (f"mercato vivo {m}: uscita ~{exit_px} darebbe profitto {profit} "
                f"< minimo {max(floor, cost)}")
    return None


def site_levels(pid):
    """Prezzi dei siti utili ai segnali: ogni fonte e la media di consenso, se l'ultimo controllo e' recente."""
    r = S.site.get(pid)
    if not r or not r.get("price"):
        return []
    if time.time() - r.get("ts", 0) > price_fresh_sec():
        return []
    return [int(v) for v in (r.get("prices") or {}).values() if v] + [int(r["price"])]


def signal_price_levels(pid):
    """Prezzi per buy_signal: siti freschi, altrimenti last_price con la stessa freschezza (no ricerca cieca).
    Un BIN fresco della Web App (timer 2) si aggiunge ai siti: basta una fonte al max acquisto."""
    levels = site_levels(pid)
    lp = S.last_price(pid)
    lp_ok = bool(lp and lp.get("price") and time.time() - (lp.get("ts") or 0) <= price_fresh_sec())
    if levels:
        if lp_ok and (lp.get("source") or "") == "webapp" and lp["ts"] >= (S.site.get(pid) or {}).get("ts", 0):
            levels = levels + [int(lp["price"])]
        return levels
    return [int(lp["price"])] if lp_ok else []


def script_price_every_min(pid, site_on=True):
    """Ogni quanti minuti la Web App controlla il prezzo: timer 2 (vicino al max acquisto) o il ritmo normale."""
    st = S.settings()
    if site_on and buy_tier(pid, st) == 2:
        return max(1, st["webapp_near_every_min"])
    return S.price_every_min(pid, st)


def buy_tier(pid, st=None):
    """Fascia di velocita' della fase acquisto: 0 lontano (siti ogni price_check_every_min), 1 entro
    price_near_pct sopra il max acquisto (siti ogni price_near_every_min), 2 entro webapp_near_pct (anche Web App
    ogni webapp_near_every_min). Il trigger scattato (timer 3) lo da' buy_signal. Solo carte in fase acquisto."""
    st = st or S.settings()
    rule = S.rule(pid)
    if not rule["enabled"] or not rule["max_buy"] or S.holdings.get(pid) or S.sim_open(pid):
        return 0
    levels = signal_price_levels(pid)
    if not levels:
        return 0
    gap = (min(levels) - rule["max_buy"]) / rule["max_buy"] * 100
    if gap <= st["webapp_near_pct"]:
        return 2
    return 1 if gap <= st["price_near_pct"] else 0


def sell_price_levels(pid):
    """Prezzi per segnali di vendita (trailing, stop loss, vendi al valore/ora): se c'e' un last_price
    fresco dalla Web App lo usa (BIN reale); altrimenti i livelli multi-fonte dei siti (max vs media),
    e in ultima istanza qualsiasi last_price fresco (bootstrap)."""
    lp = S.last_price(pid)
    lp_ok = bool(lp and lp.get("price") and time.time() - (lp.get("ts") or 0) <= price_fresh_sec())
    if lp_ok and (lp.get("source") or "") == "webapp":
        return [int(lp["price"])]
    levels = site_levels(pid)
    if levels:
        return levels
    return [int(lp["price"])] if lp_ok else []


def kept_buy(p):
    """Ultima carta comprata con Solo acquisto / Acquista ora (vera o simulata) da quando il giocatore e' in
    watchlist: {price, sim} o None. Dopo la cancellazione manuale un reinserimento riparte pulito."""
    pid, since = p["id"], p.get("added_at") or 0
    real = S.q("SELECT ts, price FROM trades WHERE player_id=? AND kind='keep' AND ts>=? ORDER BY ts DESC LIMIT 1",
               (pid, since), one=True)
    sim = S.q("SELECT buy_ts ts, buy_price price FROM sim_trades WHERE player_id=? AND status='kept' AND buy_ts>=? "
              "ORDER BY buy_ts DESC LIMIT 1", (pid, since), one=True)
    best = max((r for r in (real, sim) if r), key=lambda r: r["ts"] or 0, default=None)
    return {"price": best["price"], "sim": best is sim} if best else None


def exec_info(p):
    """Quanto e' vicina l'esecuzione (acquisto o vendita) di un giocatore della watchlist: ordina la watchlist.
    gap_pct = distanza % del mercato dal prezzo che fa scattare l'operazione (<= 0: gia' nel prezzo).
    group: -1 carte comprate da qui e non vendute (in cima), 0 attivo con prezzo, 1 attivo senza prezzo o fuori
    finestra ciclo, 2 fermato/non conveniente, 3 regola off."""
    rule, pid = p["rule"], p["id"]
    levels = signal_price_levels(pid) or ([int(p["last_price"])] if p.get("last_price") else [])
    status = (p.get("targets") or {}).get("status")
    sell = (p.get("sell_at") or {}).get("price") or p.get("target_sell")
    mine = p.get("my_cards") or []
    if mine or p.get("holdings"):  # fase vendita: lo stesso prezzo del trailing (BIN Web App se fresco)
        levels = sell_price_levels(pid) or levels
    if mine:  # comprate da qui e non vendute: prima quelle ancora nel club (da vendere), poi quelle in vendita
        gap = round((sell - max(levels)) / sell * 100, 1) if sell and levels else 999.0
        held = any(c["status"] == "held" for c in mine)
        return {"group": -1, "gap_pct": gap, "phase": "sell", "mine": True, "held": held,
                "rank": 0 if held else 1}
    kept = kept_buy(p)
    if kept:  # solo acquisto / acquista ora concluso: la regola e' spenta ma resta in cima finche' non lo togli tu
        return {"group": -1, "gap_pct": 999.0, "phase": "kept", "mine": True, "held": False, "kept": True,
                "kept_price": kept["price"], "kept_sim": kept["sim"], "rank": 2}
    if p.get("holdings") and sell and levels:  # carta posseduta: si aspetta la vendita
        gap = round((sell - max(levels)) / sell * 100, 1)
        return {"group": 0, "gap_pct": gap, "phase": "sell"}
    if not rule["enabled"] or not rule["max_buy"]:
        return {"group": 3, "gap_pct": 999.0, "phase": "off"}
    if status in BLOCKED_STATUSES:
        return {"group": 2, "gap_pct": 999.0, "phase": "buy", "status": status}
    if status == "waiting_market":
        return {"group": 1, "gap_pct": 999.0, "phase": "buy", "status": status}
    if not levels:
        return {"group": 1, "gap_pct": 999.0, "phase": "buy"}
    gap = round((min(levels) - rule["max_buy"]) / rule["max_buy"] * 100, 1)
    out = {"group": 0, "gap_pct": gap, "phase": "buy"}
    if S.is_cycle(rule) and cycle_phase() != "buy":
        out.update(group=1, cycle_wait=True)
    elif gap <= 0:  # trigger d'acquisto scattato: subito sotto le carte comprate da qui
        out["trig"] = True
    return out


def buy_signal_detail(pid, rule=None):
    """Se la Web App deve cercare inserzioni, e perche' (per UI e registro occasioni)."""
    rule = rule or S.rule(pid)
    st = S.settings()
    near = st["dip_near_pct"] if S.is_dip(rule) else st["snipe_near_pct"]
    if not rule["enabled"] or not rule["max_buy"]:
        return False, "regola off o max_buy assente", {"near_pct": near}
    if S.is_dip(rule) and not st["dip_enabled"]:
        return False, "rimbalzo in pausa", {"near_pct": near, "max_buy": rule["max_buy"]}
    if S.is_dip(rule) and (dip_position_open(pid) or dip_open_count() >= st["dip_max_open"]):
        return False, "rimbalzo: posizione già aperta", {"near_pct": near, "max_buy": rule["max_buy"]}
    if S.is_cycle(rule) and cycle_phase() != "buy":
        return False, "ciclo: fuori finestra acquisto", {"near_pct": near}
    if at_max_holding(pid, rule):
        # regola attiva: non cerca un'altra copia finche' quella nostra non e' venduta
        return False, "posizione aperta: aspetta la vendita", {"near_pct": near, "max_buy": rule["max_buy"]}
    ready, why = classic_plan_ready(pid, rule, st)
    if not ready:
        return False, why, {"near_pct": near, "max_buy": rule["max_buy"]}
    entry_ok, entry_reason, entry = market_entry_guard(pid, rule, (S.target_state(pid) or {}).get("entry"), st)
    if not entry_ok:
        return False, entry_reason, {"near_pct": near, "max_buy": rule["max_buy"], "entry": entry}
    levels = signal_price_levels(pid)
    if not levels:
        return False, "nessun prezzo fresco", {"near_pct": near}
    market = min(levels)
    threshold = rule["max_buy"] * (1 + near / 100)
    gap = round((market - rule["max_buy"]) / rule["max_buy"] * 100, 1)
    detail = {"near_pct": near, "market": market, "max_buy": rule["max_buy"], "gap_pct": gap,
              "threshold": int(threshold)}
    if S.is_dip(rule):
        status = (S.target_state(pid) or {}).get("status")
        if status == "falling":
            return False, "rimbalzo: prezzo in calo", detail
        if market <= threshold:
            return True, "rimbalzo: nel prezzo", detail
        return False, f"rimbalzo: mercato +{gap}% oltre soglia +{near}%", detail
    if rule.get("keep") and st["buy_trail_pct"] and not rule.get("buy_now"):
        trail = buy_trail_state(pid)
        if not trail:
            return False, f"solo acquisto: mercato {market} sopra {rule['max_buy']}", detail
        if not trail["fired_ts"]:
            return False, f"solo acquisto: seguo il ribasso (minimo {trail['low']}, compro a {trail['trigger']})", detail
        # via dato, ma il mercato e' ripartito: oltre risalita + buy_trail_pct la Web App non cerca (cercava per ore)
        roof = round_price(max(trail["trigger"], rule["max_buy"]) * (1 + st["buy_trail_pct"] / 100))
        if market > roof:
            return False, f"solo acquisto: ribasso finito ma mercato {market} risalito oltre {roof}", detail
        return True, "solo acquisto: ribasso finito", detail
    if market <= threshold:
        return True, "nel raggio di ricerca", detail
    return False, f"mercato +{gap}% oltre soglia +{near}%", detail


def buy_signal(pid, rule=None):
    """La Web App cerca inserzioni quando un sito (o last_price fresco) e' al max acquisto o entro snipe_near_pct sopra."""
    return buy_signal_detail(pid, rule)[0]


SIGNAL_LOG_EVERY_SEC = 6 * 3600  # stesso stato: al massimo una riga ogni 6 ore per carta


def maybe_log_buy_signal(pid):
    """Log + registro occasioni kind=signal: perche' si cerca o no (solo regole attive / simulazione)."""
    rule = S.rule(pid)
    if not rule["enabled"] or not rule["max_buy"]:
        return
    ok, reason, detail = buy_signal_detail(pid, rule)
    state = (ok, reason)
    prev = S._signal_log.get(pid)
    now = time.time()
    if prev and prev[0] == state and now - prev[1] < SIGNAL_LOG_EVERY_SEC:
        return
    S._signal_log[pid] = (state, now)
    name = player_label(pid) or pid
    fit = ""
    if detail.get("market") is not None:
        fit = f" (mercato {detail['market']}, max_buy {detail.get('max_buy')}"
        if detail.get("gap_pct") is not None:
            fit += f", gap {detail['gap_pct']}%"
        fit += ")"
    S.log(f"Trigger acquisto {name}: {'SÌ cerca' if ok else 'no'} — {reason}{fit}", "info")
    opp("signal", player_id=pid, name=name, price=detail.get("market"),
        ok=ok, reason=reason, **detail)


def check_sell_signal(pid):
    """Carte comprate da qui e non ancora in vendita. Il prezzo di vendita della regola e' il minimo: quando il
    mercato (Web App, o siti come bootstrap) lo raggiunge si segue il rialzo (trail_sell) e la proposta nasce
    quando il rialzo finisce, al prezzo del momento. Prima di mettere in vendita lo script controlla il BIN
    reale e si mette un gradino sotto l'inserzione piu' bassa (mai sotto il minimo).
    Stop loss: se il mercato scende sotto l'acquisto di stop_loss_pct si vende al prezzo reale."""
    rule = S.rule(pid)
    # "Vendi" -> "Al valore": siti (o prezzo Web App fresco) al valore scelto, si vende come "Ora"
    target = S.q("SELECT price, mode FROM sell_at WHERE player_id=?", (pid,), one=True)
    # "Vendi" -> "Vendita automatica": minimo dal riesame, poi segue il rialzo come la regola; stop loss attivo.
    # Vale anche per le carte da tenere e con la regola spenta o in Solo acquisto.
    auto_sell = target if target and target["mode"] == "trail" else None
    if auto_sell:
        target = None
        if not _held_sell_items(pid) and not _listed_items(pid):
            S.x("DELETE FROM sell_at WHERE player_id=? AND mode='trail'", (pid,))  # venduta: attesa finita
            return []
    if target and target["mode"] == "hold":
        return []  # "Modifica vendita" -> "Annulla vendita": la carta resta nostra, nessuna nuova inserzione
    if target and target["mode"] == "list":
        # "Modifica vendita" -> nuovo valore: alla scadenza dell'inserzione si rimette in vendita a quel prezzo
        if not S.settings()["trading_enabled"] or not _held_sell_items(pid):
            return []
        code, res = sell_now(pid, target=target["price"], exact=True)
        if code != 200:
            S.log(f"Rimetto in vendita {player_label(pid) or pid} a {target['price']}: {res.get('error')}", "alert",
                  key=f"sell_at_fail:{pid}")
        return res.get("proposals", [])
    if target and target["mode"] == "now":
        # Club → "Vendi ora": la carta della rosa si vende al mercato appena lo script la trova nella Web App
        if not S.settings()["trading_enabled"] or not _held_sell_items(pid):
            return []
        code, res = sell_now(pid)
        if code != 200:
            S.log(f"Vendi ora {player_label(pid) or pid}: {res.get('error')}", "alert", key=f"sell_at_fail:{pid}")
        return res.get("proposals", [])
    lv = sell_price_levels(pid) if target and S.settings()["trading_enabled"] else []
    if lv and max(lv) >= target["price"]:
        code, res = sell_now(pid, target=target["price"])
        if code != 200:
            S.log(f"Vendi a {target['price']} {player_label(pid) or pid}: {res.get('error')}", "alert",
                  key=f"sell_at_fail:{pid}")
        return res.get("proposals", [])
    # solo vendita: le carte della rosa (kind own, costo 0) si vendono solo finche' la regola e' attiva
    own_ok = bool(rule.get("sell_only") and rule["enabled"] or auto_sell)
    items = [it for it in S.q(
        "SELECT t.kind, t.item_id, t.price, t.proposal_id FROM trades t WHERE t.kind IN ('buy','own') "
        "AND t.player_id=? AND COALESCE(t.item_id,'')<>'' "
        "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind IN ('list','sold')) "
        "AND NOT EXISTS(SELECT 1 FROM proposals p WHERE p.kind='sell' AND p.item_id=t.item_id "
        "AND p.status IN ('pending','approved','executing','done'))", (pid,)) if it["kind"] == "buy" or own_ok]
    if not items or not S.settings()["trading_enabled"]:
        return []
    levels = sell_price_levels(pid)
    if not levels:
        return []
    if rule.get("keep") and not auto_sell:
        return []  # solo acquisto: la carta resta in squadra
    st = S.settings()
    sell = auto_sell["price"] if auto_sell else S.target_sell(pid, rule)
    mean = levels[-1]  # media di consenso: lo stop loss non scatta per una sola fonte sballata
    name = player_label(pid) or pid
    cyc = S.is_cycle(rule) and not auto_sell
    sell_ok = not cyc or cycle_phase(st) == "sell"
    last_hour = cyc and sell_ok and market_cycle.hours_left(time.time(), *cycle_windows(st)[1]) <= 1
    out = []
    for it in items:
        price_out = sell
        reason = ""
        armed = S.q("SELECT 1 FROM sell_trail WHERE key=?", (it["item_id"],), one=True)
        loss = (st["stop_loss_enabled"] and st["stop_loss_pct"] > 0 and it["price"]
                and mean <= it["price"] * (1 - st["stop_loss_pct"] / 100))
        stop_floor = round_price(it["price"] * (1 - st["stop_loss_pct"] / 100)) if it["price"] else 0
        if loss and mean < stop_floor * 0.97:
            # il mercato ha bucato lo stop: vendere al prezzo crollato ha già chiuso una carta a -8900.
            # Si avvisa e la carta resta in club, con i prezzi per decidere a mano.
            now_loss = it["price"] - net_after_tax(round_price(mean))
            even = round_price(it["price"] / (1 - EA_TAX))
            while net_after_tax(even) < it["price"]:
                even += price_step(even)
            next_sale = (f", vendita al valore {target['price']}" if target else
                         f", vendita automatica da {sell}" if auto_sell else
                         f", vendita normale a {sell}" if sell else "")
            resume = round_price(stop_floor * 0.97)
            if resume < stop_floor * 0.97:
                resume += price_step(resume)
            S.log(f"Stop loss {name}: mercato a {mean}, sotto il limite {stop_floor} "
                  f"(comprato a {it['price']}). Non vendo al ribasso: la carta resta in club. "
                  f"Vendendo ora a {round_price(mean)} perdi {now_loss} dopo la tassa; pareggio a {even}. "
                  f"Lo stop loss riprova da solo con il mercato a {resume}"
                  f"{next_sale}.",
                  "alert", key=f"stop_gap:{it['item_id']}")
            continue
        if target and not loss:
            continue  # "Vendi al valore": aspetta il prezzo scelto, resta solo lo stop loss
        if loss:
            stop = True
            price_out = round_price(mean)
        elif S.is_dip(rule) and not auto_sell and sell and max(levels) >= sell:
            # niente trailing: un calo del 3% dalla mediana si mangia il margine del rimbalzo
            stop = False
            price_out = max(sell, round_price(mean))
            reason = "rimbalzo: mercato alla mediana dell'acquisto"
        elif last_hour and it["price"] and ((sell and max(levels) >= sell) or net_after_tax(round_price(mean)) > it["price"]):
            stop = False  # ciclo, ultima ora della finestra: si vende al prezzo del momento, in utile
            price_out = max(round_price(mean), sell if sell and max(levels) >= sell else 0)
            reason = "ciclo: fine finestra, prezzo del momento"
        elif sell and sell_ok and (armed or max(levels) >= sell) and not loss:
            # vendita al massimo: picco/pullback sulla media; "sotto minimo" solo se anche il max e' sotto
            hit = trail_sell(it["item_id"], pid, sell, mean, max(levels) >= sell, name,
                             market_high=max(levels))
            if not hit:
                continue
            stop = False
            price_out, reason = hit
        elif loss:
            stop = True
        else:
            continue
        auto = bool(auto_sell) or S.is_auto("sell", rule)  # vendita automatica scelta a mano: niente conferma
        timing_msg = ""
        if stop:
            price = price_out
            sp = S.create_proposal("sell", pid, it["price"], price, item_id=it["item_id"],
                                   ttl=st["sell_proposal_ttl_sec"], parent_id=it["proposal_id"], auto=auto,
                                   stop_loss=True, message=f"stop loss {st['stop_loss_pct']}%")
            S.log(f"Stop loss {name}: mercato a {mean}, comprato a {it['price']} (-{st['stop_loss_pct']}%). "
                  f"{'Vendita automatica' if auto else 'Proposta vendita'} #{sp} a {price}",
                  "info" if S.proposal(sp)["silent"] else "alert")
            out.append(sp)
            continue
        if auto and not auto_sell:
            allow, timing_msg = auto_timing_allows("sell", pid, price=sell)
            if not allow:
                auto = False
        sp = S.create_proposal("sell", pid, it["price"], price_out, item_id=it["item_id"],
                               ttl=st["sell_proposal_ttl_sec"], parent_id=it["proposal_id"], auto=auto,
                               message=timing_msg if timing_msg and not auto else reason,
                               min_sell=sell if price_out >= sell else 0)
        mkt_lbl = f"media {mean}" + (f", max {max(levels)}" if max(levels) != mean else "")
        cost = it["price"] or 0
        net = net_after_tax(price_out) - cost if cost else None
        fit = f"fit: costo {cost}, listino {price_out}" + (f", netto ~{net}" if net is not None else "")
        if sell:
            fit += f", minimo regola {sell}"
        if auto:
            S.log(f"Mercato {mkt_lbl}: {name} in vendita automatica #{sp} a {price_out}"
                  + (f" [{reason}]" if reason else "") + f" [{fit}]", "alert")
        else:
            extra = f" [{timing_msg or reason}]" if timing_msg or reason else ""
            S.log(f"Mercato {mkt_lbl}: proposta vendita #{sp} {name} a {price_out}{extra} [{fit}]",
                  "info" if S.proposal(sp)["silent"] else "alert", notify=False)
        opp("sell_signal", player_id=pid, name=name, price=mean, sell=price_out, profit=net, ok=True,
            reason=reason or "proposta vendita", event="fire", mean=mean, max=max(levels),
            floor=sell, cost=cost, auto=auto, proposal_id=sp)
        out.append(sp)
    return out


SELL_NOW_FLOOR = 0.90  # vendi ora: lo script batte l'inserzione piu' bassa, ma non oltre il 10% sotto il mercato


def sell_now(pid, target=0, exact=False):
    """Pulsante "Vendi" → "Ora" (watchlist dashboard/APK): le carte del giocatore comprate da qui e non ancora in
    vendita vanno subito allo script, gia' approvate, al prezzo del mercato. Lo script si mette un gradino sotto
    l'inserzione piu' bassa della Web App, non oltre il 10% sotto il mercato. Salta trailing e orario auto.
    `target` = valore di "Al valore" raggiunto: mai sotto quel prezzo.
    `exact` = valore di "Modifica vendita": in vendita a `target` anche senza prezzo di mercato."""
    pid = int(pid)
    if not S.settings()["trading_enabled"]:
        return 409, {"ok": False, "error": "compravendita fermata: riavviala in Stato"}
    items = _held_sell_items(pid)
    if not items:
        return 409, {"ok": False, "error": "nessuna carta da mettere in vendita (gia' in vendita o venduta)"}
    levels = sell_price_levels(pid)
    market = levels[-1] if levels else None
    if exact and target:
        market = market or target
        price = floor = round_price(target)
    elif not market:
        return 409, {"ok": False, "error": "nessun prezzo di mercato recente: aggiorna il prezzo e riprova"}
    else:
        price = max(round_price(market), target)
        floor = max(round_price(market * SELL_NOW_FLOOR), target)
    name = player_label(pid) or pid
    st = S.settings()
    S.x("DELETE FROM sell_at WHERE player_id=?", (pid,))
    out = []
    for it in items:
        # carta da tenere venduta a mano: diventa della rosa col prezzo pagato (profitto calcolato)
        S.x("UPDATE trades SET kind='own' WHERE kind='keep' AND item_id=?", (it["item_id"],))
        for pr in S.q("SELECT id FROM proposals WHERE kind='sell' AND item_id=? AND status='pending'", (it["item_id"],)):
            S.set_status(pr["id"], "rejected", "sostituita da vendi ora")
        out.append(S.create_proposal("sell", pid, it["price"], price, item_id=it["item_id"],
                                     ttl=st["sell_proposal_ttl_sec"], parent_id=it["proposal_id"], auto=True,
                                     message=f"vendi a {target}" if target else "vendi ora", min_sell=floor))
    what = (f"Rimetto in vendita {name} al valore scelto:" if exact else
            f"Vendi ora {name} (valore {target} raggiunto, mercato a {market}):" if target else f"Vendi ora {name}:")
    S.log(f"{what} {len(out)} carta/e in vendita a circa {price} (non sotto {floor})", "alert")
    return 200, {"ok": True, "proposals": out, "price": price, "min_sell": floor}


def _held_sell_items(pid):
    """Carte del giocatore comprate da qui (anche quelle da tenere, vendute solo a mano) o della rosa nel club,
    non in vendita ne' in corso di vendita."""
    return S.q("SELECT t.item_id, t.price, t.proposal_id FROM trades t WHERE t.kind IN ('buy','own','keep') "
               "AND t.player_id=? AND COALESCE(t.item_id,'')<>'' "
               "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind IN ('list','sold')) "
               "AND NOT EXISTS(SELECT 1 FROM proposals p WHERE p.kind='sell' AND p.item_id=t.item_id "
               "AND p.status IN ('approved','executing','done'))", (int(pid),))


SELL_AT_HORIZON_H = 5   # "Al valore" automatico: valore raggiungibile entro 5 ore
SELL_AT_RECENT_H = 24   # rialzi misurati sulle ultime 24 ore (i livelli prima di un crollo non tornano)
SELL_AT_HIT_PCT = 50    # valore raggiunto entro l'orizzonte in almeno la meta' dei casi recenti


def _rises_within(points, since, horizon):
    """Per ogni rilevazione da `since`: rialzo massimo (frazione, >= 0) toccato nelle `horizon` ore dopo.
    Solo le rilevazioni con l'orizzonte gia' trascorso."""
    pts = sorted((float(t), float(v)) for t, v in points if v)
    if not pts:
        return []
    end = pts[-1][0]
    out = []
    for i, (t, v) in enumerate(pts):
        if t < since or t + horizon * 3600 > end:
            continue
        nxt = [w for u, w in pts[i + 1:] if u <= t + horizon * 3600]
        if nxt:
            out.append(max(0.0, max(nxt) / v - 1))
    return out


def _sell_at_points(pid, name):
    """Andamento della carta per il riesame di "Al valore": Futbin (cercando la carta se manca), fut.gg,
    altrimenti i prezzi salvati dal server (siti e Web App). Restituisce (punti [[ts, prezzo]], fonte)."""
    card = futbin_card_for(pid)
    if not card and FUTBIN_LOCK.acquire(timeout=20):
        try:
            card, _ = futbin_lookup(pid, futbin_scan.Fetcher(delay=1, retries=2))
        except Exception as e:
            print("sell_at futbin_lookup:", e, flush=True)
        finally:
            FUTBIN_LOCK.release()
    tried = []
    if card:
        try:
            tried.append(futbin_price_points(card, days=7, f=_MemoFetcher(delay=0, retries=2)))
        except Exception as e:
            print("sell_at futbin:", e, flush=True)
    try:
        tried.append(futgg_price_points(pid, days=7))
    except Exception as e:
        print("sell_at futgg:", e, flush=True)
    rows = S.q("SELECT ts, price FROM prices WHERE player_id=? AND ts>=? AND price>0 ORDER BY ts",
               (pid, time.time() - 7 * 86400))
    tried.append(([[r["ts"], r["price"]] for r in rows], "prezzi salvati dal server"))
    week = time.time() - 7 * 86400
    tried = [([pt for pt in pts if pt[1] and pt[0] >= week], src) for pts, src in tried]
    return max(tried, key=lambda t: len(t[0]))


def sell_at_suggest(pid):
    """"Vendi" → "Al valore" → Automatico: riesame fatto adesso (senza cache) dell'andamento della carta.
    Il valore e' un prezzo raggiungibile entro SELL_AT_HORIZON_H ore, sempre sopra quello attuale: dalle
    rilevazioni delle ultime 24 ore, il rialzo massimo toccato entro 5 ore da ciascuna; si prende quello
    arrivato nella meta' dei casi. Mai oltre il massimo della settimana. L'acquisto non alza il valore:
    pareggio e profitto sono solo informazioni (in un mercato in calo il pareggio puo' non tornare)."""
    pid = int(pid)
    st = S.settings()
    row = S.q("SELECT name FROM players WHERE id=?", (pid,), one=True)
    if not row:
        return 404, {"ok": False, "error": "giocatore non in watchlist"}
    buys = [it["price"] for it in _held_sell_items(pid) if it["price"]]
    levels = sell_price_levels(pid)
    current = levels[-1] if levels else None
    points, source = _sell_at_points(pid, row.get("name") or "")
    if not current and points:
        current = points[-1][1]
    if not current:
        return 409, {"ok": False, "error": "nessun prezzo di mercato recente: aggiorna il prezzo e riprova"}
    current = round_price(current)
    why = []
    now = time.time()
    week_max = max([pt[1] for pt in points] + [current])
    last12 = [pt for pt in points if pt[0] >= now - 12 * 3600]
    pct = market_drift.trend_pct_day(last12, min_span_h=6) if len(last12) >= 3 else None
    rises = sorted(_rises_within(points, now - SELL_AT_RECENT_H * 3600 - SELL_AT_HORIZON_H * 3600,
                                 SELL_AT_HORIZON_H))
    hit = None
    if len(rises) >= 6:
        # rialzo che nelle ultime ore e' arrivato entro 5 ore in almeno la meta' dei casi
        r = rises[int((1 - SELL_AT_HIT_PCT / 100) * (len(rises) - 1))]
        price = round_price(current * (1 + r))
        why.append((f"entro {SELL_AT_HORIZON_H} h il prezzo è salito di almeno {r * 100:.1f}% nel "
                    f"{SELL_AT_HIT_PCT}% dei casi" if r > 0 else
                    f"in più della metà dei casi il prezzo non è salito entro {SELL_AT_HORIZON_H} h")
                   + f" (ultime {SELL_AT_RECENT_H} h, {len(rises)} casi, {source})")
        hit = lambda v: round(sum(1 for x in rises if current * (1 + x) >= v) / len(rises) * 100)
    else:
        price = 0
        why.append("andamento recente non disponibile: valore poco sopra il mercato")
    if pct is not None:
        why.append(f"andamento delle ultime 12 h: {pct:+.1f}%/giorno")
    if price <= current:  # sempre sopra il mercato: almeno un gradino
        price = round_price(current)
        while price <= current:
            price += price_step(price)
        if rises:
            why.append(f"rialzi recenti minimi: un gradino sopra il mercato ({coins(price)})")
    if not rises and price < current * 1.02:
        price = round_price(current * 1.02)
        while price <= current:
            price += price_step(price)
    if price > week_max > current:
        price = round_price(week_max)
        why.append(f"limitato al massimo della settimana: {coins(week_max)}")
    if hit:
        why.append(f"{coins(price)} raggiunto entro {SELL_AT_HORIZON_H} h nel {hit(price)}% dei casi recenti")
    if buys:
        need = max(buys)
        even = round_price(need / (1 - EA_TAX))
        while net_after_tax(even) < need:
            even += price_step(even)
        gain = net_after_tax(price) - need
        if gain < 0:
            why.append(f"in perdita di {coins(-gain)} sull'acquisto a {coins(need)}: il pareggio è a "
                       f"{coins(even)}" + (", sopra il massimo della settimana: difficile che torni"
                                           if even > week_max else ""))
        elif gain < st["min_trade_profit"]:
            why.append(f"profitto sotto il minimo impostato ({coins(st['min_trade_profit'])})")
    stop = (round_price(max(buys) * (1 - st["stop_loss_pct"] / 100))
            if buys and st["stop_loss_enabled"] and st["stop_loss_pct"] > 0 else None)
    return 200, {"ok": True, "price": price, "current": current, "buy": max(buys) if buys else None,
                 "stop_loss": stop, "stop_loss_pct": st["stop_loss_pct"] if stop else None,
                 "trail_pct": st["sell_trail_pct"],
                 "profit": net_after_tax(price) - max(buys) if buys else None,
                 "pct": round((price - current) / current * 100, 1), "pct_day": pct,
                 "week_max": week_max, "source": source, "advice": None, "why": why}


def _listed_items(pid):
    """Carte del giocatore comprate da qui (o della rosa) con un'inserzione attiva, non ancora vendute."""
    return S.q("SELECT t.item_id FROM trades t WHERE t.kind IN ('buy','own','keep') AND t.player_id=? "
               "AND COALESCE(t.item_id,'')<>'' "
               "AND EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='list') "
               "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='sold')", (int(pid),))


def set_sell_at(pid, price, mode="manual"):
    """"Vendi" → "Al valore": le carte nel club vanno in vendita (come "Ora") quando la media dei siti arriva al
    valore scelto. Nell'attesa la vendita normale della regola e' sospesa, lo stop loss no.
    Carta gia' in vendita ("Modifica vendita"): EA non permette di ritirare o cambiare un'inserzione attiva,
    quindi si agisce alla scadenza. mode "list" = rimessa in vendita a `price`, "hold" = nessuna nuova inserzione.
    mode "trail" = "Vendita automatica": `price` e' il minimo (0 = riesame adesso), da li' segue il rialzo e vende
    quando finisce; stop loss attivo. Le carte da tenere diventano della rosa col prezzo pagato."""
    pid = int(pid)
    if mode == "trail" and not price:
        code, sug = sell_at_suggest(pid)
        if code != 200:
            return code, sug
        price = sug["price"]
    try:
        price = round_price(int(price or 0))
    except (TypeError, ValueError):
        price = 0
    if mode == "hold":
        price = 0
    elif price <= 0:
        return 400, {"ok": False, "error": "valore non valido"}
    if not S.settings()["trading_enabled"] and mode != "hold":
        return 409, {"ok": False, "error": "compravendita fermata: riavviala in Stato"}
    if not _held_sell_items(pid) and not _listed_items(pid):
        return 409, {"ok": False, "error": "nessuna carta da vendere (venduta o non piu' nella rosa)"}
    mode = mode if mode in ("auto", "list", "hold", "trail") else "manual"
    if mode == "trail":
        S.x("UPDATE trades SET kind='own' WHERE kind='keep' AND player_id=? AND COALESCE(item_id,'')<>''", (pid,))
    S.x("INSERT OR REPLACE INTO sell_at(player_id, price, mode, ts, note) VALUES(?,?,?,?,?)",
        (pid, max(price, 0), mode, time.time(), ""))
    name = player_label(pid) or pid
    if mode == "hold":
        S.log(f"Vendita annullata {name}: alla scadenza dell'inserzione la carta resta tua", "alert")
    elif mode == "list":
        S.log(f"Vendita modificata {name}: in vendita a {price} appena l'inserzione attuale scade", "alert")
    elif mode == "trail":
        st = S.settings()
        S.log(f"Vendita automatica {name}: minimo {price}, poi segue il rialzo e vende quando finisce"
              + (f"; stop loss {st['stop_loss_pct']:g}% sull'acquisto" if st["stop_loss_enabled"] and st["stop_loss_pct"]
                 else ""), "alert")
    else:
        S.log(f"Vendi {name} al valore {price} ({'automatico' if mode == 'auto' else 'manuale'}): "
              f"va in vendita quando i siti ci arrivano", "alert")
    check_sell_signal(pid)  # valore gia' raggiunto: vende subito
    S.bump()
    return 200, {"ok": True, "price": price, "mode": mode,
                 "sold": not S.q("SELECT 1 FROM sell_at WHERE player_id=?", (pid,), one=True)}


def handle_result(d):
    with S.lock:
        prop = S.proposal(int(d["proposal_id"]))
        if not prop:
            return {"ok": False}
        if prop["status"] in ("done", "failed", "expired", "rejected"):
            return {"ok": True, "duplicate": True, "status": prop["status"]}
        if prop["status"] not in ("approved", "executing", "uncertain"):
            return {"ok": False, "error": f"stato proposta non eseguibile: {prop['status']}"}
        ok = bool(d.get("ok"))
        msg = d.get("message") or ""
        name = prop.get("name") or prop["player_id"]
        opp("trade", player_id=prop["player_id"], name=name, price=prop["price"],
            sell=d.get("sell_price") or prop["sell_price"], profit=prop.get("expected_profit"), ok=ok,
            reason=f"{prop['kind']} {'eseguito' if ok else 'fallito'}", message=msg, proposal_id=prop["id"],
            stop_loss=bool(prop.get("stop_loss")))
        if not ok:
            S.set_status(prop["id"], "failed", msg)
            S.log(f"#{prop['id']} {prop['kind']} {name} fallito: {msg}", "alert",
                  key=f"failed:{prop['kind']}:{prop['player_id']}")
            # Solo vendita: EA/script dicono non scambiabile → spegne la regola (niente nuovi tentativi)
            if prop["kind"] == "sell" and sell_untradeable_fail(msg):
                stop_sell_only(prop["player_id"], "non e' trasferibile (rifiutata da EA o dallo script)")
            return {"ok": True}
        item_id = str(d.get("item_id") or prop.get("item_id") or "")
        S.set_status(prop["id"], "done", msg or "eseguito", item_id=item_id)
        # saldo EA subito dopo buy/list (lo script lo manda nel result): evita UI ferma al valore pre-trade
        if d.get("coins") is not None:
            try:
                S.script["coins"] = int(d["coins"])
            except (TypeError, ValueError):
                pass
        elif prop["kind"] == "buy" and S.script.get("coins") is not None:
            # fallback: stima locale se lo script vecchio non manda i crediti
            S.script["coins"] = max(0, int(S.script["coins"]) - int(prop["price"] or 0))
        if prop["kind"] == "buy" and prop.get("search_id"):
            # ricerca Web App: oggetto da tenere, un acquisto e la ricerca si ferma
            S.x("INSERT OR IGNORE INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
                (time.time(), "keep", prop["player_id"], prop["price"], item_id, prop["id"]))
            S.x("UPDATE searches SET active=0 WHERE id=?", (prop["search_id"],))
            S.log(f"Comprato {name} a {prop['price']} (ricerca Web App): ricerca fermata", "alert")
        elif prop["kind"] == "buy" and S.rule(prop["player_id"]).get("keep"):
            S.x("INSERT OR IGNORE INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
                (time.time(), "keep", prop["player_id"], prop["price"], item_id, prop["id"]))
            keep_done(prop["player_id"])
            if S.q("SELECT 1 FROM flip_plan WHERE player_id=?", (prop["player_id"],), one=True):
                S.log(f"Comprato {name} a {prop['price']} (compravendita): regola di acquisto chiusa, "
                      f"parte la vendita", "alert")
                threading.Thread(target=flip_sell_start, args=(prop["player_id"],), daemon=True).start()
            else:
                S.log(f"Comprato {name} a {prop['price']} da tenere in squadra: regola di acquisto chiusa", "alert")
        elif prop["kind"] == "buy":
            S.x("INSERT OR IGNORE INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
                (time.time(), "buy", prop["player_id"], prop["price"], item_id, prop["id"]))
            S.holdings[prop["player_id"]] = S.holdings.get(prop["player_id"], 0) + 1
            sell = S.target_sell(prop["player_id"], S.rule(prop["player_id"])) or prop["sell_price"]
            S.log(f"Comprato {name} a {prop['price']}. In vendita a {sell} quando i siti ci arrivano", "alert")
            check_sell_signal(prop["player_id"])
        else:
            old_id = str(prop.get("item_id") or "")
            if old_id and item_id and item_id != old_id:
                # lo script non ha trovato l'item_id e ha venduto un'altra copia della stessa carta:
                # la posizione d'acquisto passa al nuovo item_id, altrimenti resterebbe "da vendere"
                S.x("UPDATE trades SET item_id=? WHERE item_id=? AND kind IN ('buy','own','keep')",
                    (item_id, old_id))
                S.x("DELETE FROM sell_trail WHERE key=?", (old_id,))
                S.log(f"{name}: carta {old_id} non trovata, messa in vendita la copia {item_id}", "info")
            listed = int(d.get("sell_price") or prop["sell_price"])
            if listed != prop["sell_price"]:
                S.set_status(prop["id"], "done", sell_price=listed,
                             expected_profit=net_after_tax(listed) - prop["price"] if prop["price"] else None)
            S.x("INSERT OR IGNORE INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
                (time.time(), "list", prop["player_id"], listed, item_id, prop["id"]))
            S.x("DELETE FROM sell_trail WHERE key=?", (item_id,))
            S.log(f"Messo in vendita {name} a {listed}", "info")
        return {"ok": True}


def handle_heartbeat(d):
    # campi mostrati in dashboard/APK: se cambiano senza bump, il long-poll non rinfresca (es. soli crediti)
    prev = {k: S.script.get(k) for k in ("coins", "status", "paused_reason", "searches_hour", "ea_ready")}
    upd = {
        "last_seen": time.time(),
        "searches_hour": d.get("searches_hour", 0),
        "status": d.get("status", ""),
        "paused_reason": d.get("paused_reason", ""),
        "ea_ready": d.get("ea_ready", True),  # gli script fino alla 1.2.22 non lo mandano
    }
    # coins null = Web App non pronta: si tiene l'ultimo saldo noto, non si azzera budget/UI
    if d.get("coins") is not None:
        try:
            upd["coins"] = int(d["coins"])
        except (TypeError, ValueError):
            pass
    S.script.update(upd)
    handle_page_started(d.get("page_started"))
    # gli userscript fino alla 1.2.0 non riferiscono la versione: "0" = installato ma vecchio
    script_ver = str(d.get("script_version") or "0")[:20]
    if script_ver != S.script.get("version"):
        S.script["version"] = script_ver
        save_config({"userscript_version": script_ver})  # dopo un riavvio si sa ancora se c'è e quale
    if isinstance(d.get("holdings"), dict):
        # merge: lo script non vede i doppioni solo in club; i trades aperti tengono il conteggio
        S.holdings = merge_holdings(d["holdings"])
    if isinstance(d.get("sold"), list):
        # vendite concluse rilevate nella lista trasferimenti
        for s in d["sold"]:
            record_sold(str(s.get("item_id")), int(s.get("player_id") or 0), int(s.get("price") or 0))
    if isinstance(d.get("gone"), list):
        # carte messe in vendita da qui e sparite dalla lista trasferimenti senza passare dai "venduti" (tolte con
        # "Elimina venduti" prima che lo script le vedesse): una carta in vendita non si sposta, quindi e' venduta
        for iid in d["gone"]:
            lst = S.q("SELECT player_id, price FROM trades WHERE kind='list' AND item_id=? ORDER BY ts DESC LIMIT 1",
                      (str(iid),), one=True)
            if lst:
                record_sold(str(iid), lst["player_id"], lst["price"], gone=True)
    if isinstance(d.get("listed"), list):
        # inserzioni attive nella lista trasferimenti: prezzo, scadenza, carte messe in vendita a mano
        sync_listed(d["listed"])
    for iid in d.get("expired") or []:
        listing_expired(str(iid))
    for rep in d.get("club_report") or []:
        # solo vendita: carte del giocatore trovate nella rosa, con trasferibilita'
        handle_club_report(rep)
    for iid in d.get("in_club") or []:
        # sparita dalla lista ma ritrovata nel club: non e' venduta (inserzione scaduta e carta spostata)
        pid = (S.q("SELECT player_id FROM trades WHERE kind='list' AND item_id=? LIMIT 1", (str(iid),), one=True)
               or {}).get("player_id")
        S.log(f"{player_label(pid) or 'item ' + str(iid)}: non e' piu' in vendita, e' tornata nel club (non venduta)",
              "warn", key=f"inclub:{iid}")
    # dopo vendita/acquisto EA aggiorna i crediti: senza bump UI e APK restano sul valore vecchio
    if any(S.script.get(k) != prev[k] for k in prev):
        S.bump()
    open_items = open_listed_items()
    site_on = S.settings()["site_prices"]
    # webapp_check: in vendita (holdings/sim) la Web App cerca sempre il BIN reale; in acquisto solo se
    # i siti sono spenti (gli script fino alla 1.2.6 ignorano il flag e controllano sempre)
    players = [{"id": p["id"], "name": p["name"], "rating": p["rating"], "rule": S.rule(p["id"]),
                "last_price": (S.last_price(p["id"]) or {}).get("price"),
                "last_ts": (S.last_price(p["id"]) or {}).get("ts"),
                "webapp_check": bool(S.holdings.get(p["id"]) or S.sim_open(p["id"])
                                     or (S.price_watched(p["id"]) and not site_on)
                                     or (site_on and buy_tier(p["id"]) == 2)),
                "price_every_min": script_price_every_min(p["id"], site_on),
                # ricerca occasioni nella Web App solo quando i siti sono al max acquisto (a siti spenti: sempre)
                "buy_signal": buy_signal(p["id"]) if site_on else True}
               for p in S.q("SELECT * FROM players")]
    has_db = S.q("SELECT COUNT(*) c FROM playerdb", one=True)["c"] > 0
    return {"settings": S.settings(), "players": players, "need_playerdb": not has_db,
            "script": userscript_info(), "open_items": list(open_items), "open_players": open_items,
            "club_check": club_check_ids(), "club_scan": club_scan_due(), "market_searches": market_searches_cfg(),
            "webapp_restart": restart_due(), "webapp_restart_every_min": restart_every_min()}


def restart_every_min(st=None):
    """Riavvio automatico della Web App: ogni max(timer acquisto, timer vendita), almeno RESTART_MIN_EVERY; 0 = spento."""
    st = st or S.settings()
    if not st["webapp_restart_auto"]:
        return 0
    return max(RESTART_MIN_EVERY, st["price_check_every_min"], st["price_sell_check_every_min"])


def request_restart():
    """Pulsante Riavvia Web App (APK/dashboard): lo script ricarica la pagina al prossimo heartbeat."""
    now = time.time()
    S.restart_req.update(asked=now, sent=0)
    S.script["restart_asked"] = now
    S.log("🔄 Riavvio della Web App chiesto: ricarico la pagina e rifaccio il login se serve", "info")
    S.bump()
    return {"ok": True, "wait": restart_wait(now)}


def restart_wait(now):
    """Perche' il riavvio chiesto non puo' partire subito ('' se lo script lo riceve al prossimo heartbeat)."""
    sc = S.script
    if now - sc["last_seen"] >= 45:
        return "Web App non collegata: il riavvio parte appena lo script si collega"
    ver = sc.get("version") or "0"
    if updates.compare_version(ver, RESTART_MIN_USERSCRIPT) < 0:
        return (f"lo userscript in Tampermonkey e' vecchio ({ver}): aggiornalo dal pulsante «⬆ Userscript» "
                f"della dashboard, il riavvio arriva dalla {RESTART_MIN_USERSCRIPT}")
    return ""


def restart_due():
    r, now = S.restart_req, time.time()
    if not r["asked"]:
        return False
    if now - r["asked"] > RESTART_TIMEOUT:
        r.update(asked=0, sent=0)
        S.script.pop("restart_asked", None)
        S.log("Riavvio della Web App non avvenuto entro 10 minuti: richiesta annullata", "warn")
        S.bump()
        return False
    if now - r["sent"] < RESTART_RESEND:
        return False
    r["sent"] = now
    return True


def handle_page_started(ms):
    """Ora di caricamento della pagina Web App (ms): se e' dopo la richiesta di riavvio, il riavvio e' fatto."""
    try:
        started = float(ms) / 1000
    except (TypeError, ValueError):
        return
    S.script["page_started"] = started
    r = S.restart_req
    if r["asked"] and started > r["asked"]:
        r.update(asked=0, sent=0)
        S.script.pop("restart_asked", None)
        S.bump()


def sync_listed(rows):
    """Inserzioni attive lette dallo script nella lista trasferimenti: [{item_id, player_id, price, expires}],
    expires = secondi alla scadenza. Una carta nostra che il server credeva nel club (messa in vendita a mano, o
    con un item_id diverso da quello comprato) diventa "in vendita" al suo prezzo, e non si propone piu' di venderla."""
    now = time.time()
    exp = {}
    changed = False
    for r in rows:
        iid, pid = str(r.get("item_id") or ""), int(r.get("player_id") or 0)
        price = int(r.get("price") or 0)
        if not iid or not pid or price <= 0:
            continue
        exp[iid] = now + max(0, int(r.get("expires") or 0))
        last = S.q("SELECT price FROM trades WHERE kind='list' AND item_id=? ORDER BY ts DESC LIMIT 1", (iid,), one=True)
        if last and last["price"] == price:
            continue
        name = player_label(pid) or pid
        stale = [iid]
        if not last and not S.q("SELECT 1 FROM trades WHERE kind IN ('buy','own','keep') AND item_id=?",
                                (iid,), one=True):
            held = _held_sell_items(pid)
            if not held:
                continue  # carta non comprata da qui: non e' una nostra posizione
            # stessa carta con un altro item_id (id cambiato o copia diversa): la posizione passa a questa
            old = str(held[0]["item_id"])
            S.x("UPDATE trades SET item_id=? WHERE item_id=? AND kind IN ('buy','own','keep')", (iid, old))
            S.x("DELETE FROM sell_trail WHERE key=?", (old,))
            stale.append(old)
        S.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)", (now, "list", pid, price, iid))
        for old in stale:
            for pr in S.q("SELECT id FROM proposals WHERE kind='sell' AND item_id=? AND status='pending'", (old,)):
                S.set_status(pr["id"], "rejected", "carta gia' in vendita nella lista trasferimenti")
        S.log(f"{name}: inserzione a {price} cambiata nella Web App" if last else
              f"{name}: risulta gia' in vendita a {price} nella lista trasferimenti", "info", key=f"listed:{iid}:{price}")
        changed = True
    S.listing_exp = exp
    if changed:
        S.bump()


def listing_expired(iid):
    """Inserzione scaduta senza vendita (la carta resta nella lista trasferimenti): torna una carta da vendere.
    Alla prossima verifica la vendita riparte (al valore di "Modifica vendita" se scelto, nulla se annullata)."""
    last = S.q("SELECT player_id, price FROM trades WHERE kind='list' AND item_id=? ORDER BY ts DESC LIMIT 1",
               (iid,), one=True)
    if not last or S.q("SELECT 1 FROM trades WHERE kind='sold' AND item_id=?", (iid,), one=True):
        return
    pid = last["player_id"]
    S.x("DELETE FROM trades WHERE kind='list' AND item_id=?", (iid,))
    for pr in S.q("SELECT id FROM proposals WHERE kind='sell' AND item_id=? AND status='done'", (iid,)):
        S.set_status(pr["id"], "expired", f"inserzione a {last['price']} scaduta senza vendita")
    S.listing_exp.pop(iid, None)
    S.log(f"{player_label(pid) or pid}: inserzione a {last['price']} scaduta senza vendita", "alert",
          key=f"list_expired:{iid}")
    check_sell_signal(pid)
    S.bump()


def open_listed_items(days=None):
    """Carte messe in vendita da qui e non ancora vendute, item_id -> player_id: lo script
    controlla che siano ancora nella lista trasferimenti (e, se spariscono, che non siano nel club)."""
    return {r["item_id"]: r["player_id"] for r in S.q(
        "SELECT l.item_id, MAX(l.player_id) player_id FROM trades l WHERE l.kind='list' "
        "AND COALESCE(l.item_id,'')<>'' "
        "AND NOT EXISTS(SELECT 1 FROM trades s WHERE s.kind='sold' AND s.item_id=l.item_id) GROUP BY l.item_id",
        ())}


def record_sold(iid, pid, price, gone=False):
    """Registra una vendita conclusa (una volta sola per carta)."""
    if not iid or S.q("SELECT id FROM trades WHERE kind='sold' AND item_id=?", (iid,), one=True):
        return
    # acquisto senza item_id (risultato Web App senza id): agganciamolo a questa vendita, sennò
    # holding_open/owned_copies restano bloccati per sempre e la vendita non trova il costo
    if pid and not S.q("SELECT 1 FROM trades WHERE kind IN ('buy','keep','own') AND item_id=?",
                       (iid,), one=True):
        anon = S.q("SELECT id FROM trades WHERE kind IN ('buy','keep') AND player_id=? "
                   "AND COALESCE(item_id,'')='' ORDER BY ts LIMIT 1", (int(pid),), one=True)
        if anon:
            S.x("UPDATE trades SET item_id=? WHERE id=?", (iid, anon["id"]))
    S.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
        (time.time(), "sold", pid, price, iid))
    # avviso solo per le carte comprate/messe in vendita da qui: aggiungere in watchlist un
    # giocatore gia' venduto a mano non deve notificare niente
    ours = S.q("SELECT id FROM trades WHERE kind IN ('buy','keep','list','own') AND item_id=?",
               (iid,), one=True)
    bought = S.q("SELECT price FROM trades WHERE kind IN ('buy','keep','own') AND price>0 AND item_id=? "
                 "ORDER BY ts DESC LIMIT 1", (iid,), one=True)
    profit = net_after_tax(price) - bought["price"] if bought else None
    reason = "vendita conclusa" + (" (sparita dalla lista trasferimenti)" if gone else "")
    opp("sold", player_id=pid or None, name=player_label(pid), price=(bought or {}).get("price"), sell=price,
        profit=profit, ok=(profit > 0) if bought else None, reason=reason, item_id=iid, ours=bool(ours))
    name = player_label(pid) or f"item {iid}"
    S.log(f"💰 Venduto {name} a {price}" + (f", profitto {profit:+}" if profit is not None else "")
          + (" (tolto dalla lista trasferimenti prima che lo script lo vedesse)" if gone else ""),
          "alert" if ours else "info")
    # vendita conclusa: via dalla watchlist se non restano copie (compravendita o solo vendita).
    # Solo una nuova ricerca puo' reinserirlo.
    remove_after_sale(pid)
    S.bump()  # Storico / Le mie carte si aggiornano anche se il log e' stato declassato a info


SCAN_PUBLIC = ("running", "queued", "progress", "started", "finished", "info", "error", "budget", "min_profit")


def scan_snapshot(limit=None, search_id=SEARCH_GENERAL):
    run = S.run_state(search_id)
    out = {k: run[k] for k in SCAN_PUBLIC}
    res = run["results"]
    # le vendite servono solo alla scheda (/api/card/ID/market): fuori dallo stato, che si legge di continuo
    ok_count = sum(1 for r in res if r.get("ok"))
    # limit = short list: i primi della classifica (nei parametri in testa, poi le scartate migliori)
    if limit:
        res = res[:limit]
    # "seguita" letto ora dalla watchlist: resta giusto anche se il giocatore è stato aggiunto o tolto dopo la ricerca
    followed = {r["id"] for r in S.q("SELECT id FROM players")} if res else set()
    out["results"] = [{**{k: v for k, v in r.items() if k != "sales"},
                       "followed": bool(r.get("ea_id")) and int(r["ea_id"]) in followed} for r in res]
    out["ok_count"] = ok_count
    return out


def searches_snapshot(limit=None):
    return [{**s, "run": scan_snapshot(limit=limit, search_id=s["id"])} for s in S.searches()]


def futbin_card_for_ea(ea_id, name, rating=None):
    """Carta Futbin di una carta del club (ID EA esatto, dalla Web App): ricerca per nome, prima le versioni con lo
    stesso overall, e tiene quella con lo stesso ID EA sulla pagina. Sulle carte base la pagina da' l'ID del
    giocatore (ID EA & 0xFFFFFF): vale con lo stesso overall. None se non trovata."""
    name = (name or "").strip()
    if not name or name.isdigit():
        return None
    fetcher = futbin_scan.Fetcher(delay=0, retries=2)
    try:
        cards = futbin_scan.search_by_name(fetcher, name)
    except RuntimeError:
        return None
    if rating:
        cards.sort(key=lambda c: c.get("rating") != rating)
    for card in cards[:FUTBIN_LOOKUP_PAGES]:
        try:
            page_id = futbin_scan.ea_id_from_page(
                fetcher.get(f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/{futbin_scan.card_slug(card)}"))
        except RuntimeError:
            continue
        if page_id == ea_id or (page_id == ea_id & 0xFFFFFF and (not rating or card.get("rating") == rating)):
            return card
    return None


def club_player(p, prev=None):
    """Carta scelta dalla lista del club (Solo vendita): l'ID EA e' gia' quello giusto. Si cerca la carta Futbin
    (valutazioni e scheda); se manca la ricerca funziona lo stesso, col miglior prezzo del club come minimo."""
    try:
        ea = int(p.get("ea_id") or 0)
    except (TypeError, ValueError):
        return None
    if ea <= 0:
        return None
    if prev and prev.get("ea_id") == ea:
        return prev
    name, rating = str(p.get("name") or "")[:60], p.get("rating")
    out = {"futbin_id": None, "slug": "x", "name": name, "revision": "", "rating": rating, "ea_id": ea,
           "image": f"/api/card/{ea}/image", "club": True}
    card = futbin_card_for_ea(ea, name, rating)
    if card:
        out.update(futbin_id=int(card["futbin_id"]), slug=futbin_scan.card_slug(card),
                   revision=str(card.get("revision") or "")[:40])
    prefetch_card(ea)
    return out


def search_player(d, prev=None):
    """Giocatore scelto nella ricerca: ID Futbin dai suggerimenti, ID EA e carta (scaricata ora, per la lista).
    Dalla lista del club arriva solo l'ID EA (club_player)."""
    p = d if isinstance(d, dict) else {}
    try:
        fid = int(p.get("futbin_id") or 0)
    except (TypeError, ValueError):
        fid = 0
    if fid <= 0:
        return club_player(p, prev)
    if prev and prev.get("futbin_id") == fid and prev.get("ea_id"):
        return {**prev, "name": (p.get("name") or prev.get("name") or "")[:60]}
    out = {"futbin_id": fid, "slug": str(p.get("slug") or "x")[:80], "name": str(p.get("name") or "")[:60],
           "revision": str(p.get("revision") or "")[:40], "rating": p.get("rating"), "ea_id": None, "image": None}
    hit = _week_cache.get(fid)
    card = (hit[1].get("card") if hit else None) or {}
    ea_id = card.get("id")
    if not ea_id:
        try:
            ea_id = futbin_scan.player_details(futbin_scan.Fetcher(delay=0, retries=2),
                                               {"futbin_id": fid, "slug": out["slug"], "name": out["name"],
                                                "revision": out["revision"]}, "ps").get("ea_id")
        except RuntimeError:
            ea_id = None
    if ea_id:
        out["ea_id"] = int(ea_id)
        out["rating"] = out["rating"] or card.get("rating")
        out["image"] = card.get("image") or f"/api/card/{int(ea_id)}/image"
        if not card:
            prefetch_card(int(ea_id))
    return out


def player_from_name(filters):
    """Nome scritto a mano nella ricerca, senza sceglierlo dai suggerimenti: la carta Futbin con quel nome
    (e l'overall dei filtri, se c'e'), solo se ne resta una. Serve per aprire scheda e valutazioni dalla lista."""
    name = (filters.get("player_name") or "").strip()
    if len(name) < 2:
        return None
    lo, hi = filters.get("rating_min") or 0, filters.get("rating_max") or 99
    try:
        cards = futbin_scan.search_by_name(futbin_scan.Fetcher(delay=0, retries=1), name)
    except Exception:
        return None
    same = [c for c in cards if (c.get("name") or "").lower() == name.lower() and c.get("futbin_id")]
    fit = [c for c in same if lo <= (c.get("rating") or 0) <= hi] or same
    return search_player(fit[0]) if len(fit) == 1 else None


def search_players_backfill():
    """Ricerche salvate senza giocatore collegato (nome scritto a mano o ID EA non trovato al salvataggio):
    lo collega ora, cosi' la lista mostra la carta con scheda e valutazioni."""
    for s in S.searches():
        pl = s.get("player")
        try:
            if pl and not pl.get("ea_id"):
                new = search_player(pl)
            elif not pl and s.get("mode") not in SINGLE_MODES:
                new = player_from_name(s.get("filters") or {})
            else:
                continue
        except Exception as e:
            print(f"Giocatore della ricerca {s['id']}: {e}")
            continue
        if new and (not pl or new.get("ea_id")):
            S.x("UPDATE searches SET player=? WHERE id=?", (json.dumps(new), s["id"]))
            S.bump()


def keep_follow(search):
    """Ricerca in modalita' solo acquisto: il giocatore entra in watchlist con la regola da tenere in squadra
    (compra al trailing al ribasso partendo dal prezzo scelto, niente vendita). Acquista ora (mode now): stessa
    regola senza trailing, compra alla prima inserzione al prezzo scelto o sotto.
    Compravendita manuale (mode flip): stesso acquisto (flip_buy trail/now), poi la vendita scelta (flip_plan)."""
    flip = search.get("mode") == "flip"
    now = search.get("mode") == "now" or flip and search.get("flip_buy") == "now"
    what = ("compravendita, " if flip else "") + ("acquista ora" if now else "solo acquisto")
    pl = search.get("player") or {}
    if not pl.get("ea_id"):
        return {"ok": False, "error": f"{what}: scegli il giocatore dai suggerimenti (ID EA non trovato)"}
    price = int(search.get("keep_price") or 0)
    if price < 150:
        return {"ok": False, "error": f"{what}: indica il prezzo di acquisto"}
    sell_mode = search.get("flip_sell") if search.get("flip_sell") in FLIP_SELL else "trail"
    sell_price = round_price(int(search.get("sell_price") or 0)) if int(search.get("sell_price") or 0) else 0
    if flip and sell_mode == "value" and sell_price < 150:
        return {"ok": False, "error": "compravendita: indica il valore di vendita"}
    pid = pl["ea_id"]
    known = S.q("SELECT name, rating FROM playerdb WHERE id=?", (pid,), one=True)
    name = (known or {}).get("name") or pl.get("name") or str(pid)
    notes = f"Futbin #{pl['futbin_id']} {pl.get('revision') or ''} · {what}".strip()
    S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at, notes) VALUES(?,?,?,?,?)",
        (pid, name, (known or {}).get("rating") or pl.get("rating"), time.time(), notes))
    S.x("UPDATE players SET notes=?, futbin_id=COALESCE(futbin_id, ?) WHERE id=?", (notes, pl["futbin_id"], pid))
    prev = S.rule(pid)
    S.save_rule({**prev, "player_id": pid, "enabled": 1, "keep": 1, "buy_now": int(now), "dip": 0,
                 "max_buy": round_price(price), "sell_price": 0, "min_profit": 0, "max_holding": 1, "cycle": 0,
                 "auto_sell": 0})
    S.x("DELETE FROM buy_trail WHERE player_id=?", (pid,))
    if flip:
        S.x("INSERT OR REPLACE INTO flip_plan(player_id, sell_mode, sell_price, ts) VALUES(?,?,?,?)",
            (pid, sell_mode, sell_price, time.time()))
    else:
        S.x("DELETE FROM flip_plan WHERE player_id=?", (pid,))
    prefetch_card(pid)
    monitor_targets(pid, notify=False)
    pct = S.settings()["buy_trail_pct"]
    after = f"poi {flip_sell_text(sell_mode, sell_price)}" if flip else "da tenere in squadra"
    if now:
        S.log(f"{'Compravendita' if flip else 'Acquista ora'} {name} ({pid}): compro alla prima inserzione a "
              f"<= {round_price(price)}, {after}")
    else:
        S.log(f"{'Compravendita' if flip else 'Solo acquisto'} {name} ({pid}): da {round_price(price)} si segue il "
              f"ribasso e si compra quando risale del {pct:g}% dal minimo, {after}")
    S.bump()
    return {"ok": True, "player_id": pid}


def flip_sell_text(mode, price):
    """Vendita scelta nella compravendita manuale, a parole (log e note della watchlist)."""
    if mode == "now":
        return "vendita subito al mercato"
    if mode == "value":
        return f"in vendita quando i siti arrivano a {price}"
    return (f"vendita automatica da {price} seguendo il rialzo" if price
            else "vendita automatica dal minimo stimato all'acquisto, seguendo il rialzo")


def flip_sell_start(pid):
    """Compravendita manuale: carta comprata, parte la vendita scelta nella ricerca, come "Vendi" sulla carta
    (Vendita automatica, Al valore o Ora). Gira in background: il riesame del minimo puo' chiedere i siti."""
    pid = int(pid)
    plan = S.q("SELECT * FROM flip_plan WHERE player_id=?", (pid,), one=True)
    if not plan:
        return
    S.x("DELETE FROM flip_plan WHERE player_id=?", (pid,))
    name = player_label(pid) or pid
    try:
        if plan["sell_mode"] == "now":
            S.x("INSERT OR REPLACE INTO sell_at(player_id, price, mode, ts, note) VALUES(?,?,?,?,?)",
                (pid, 0, "now", time.time(), ""))
            S.log(f"Compravendita {name}: comprata, va in vendita subito al mercato", "alert")
            check_sell_signal(pid)
            code, res = 200, {}
        else:
            code, res = set_sell_at(pid, plan["sell_price"], "trail" if plan["sell_mode"] == "trail" else "manual")
    except Exception as e:
        code, res = 500, {"error": str(e)}
    if code != 200:
        S.log(f"Compravendita {name}: vendita non avviata ({res.get('error')}), usa Vendi sulla carta", "alert",
              key=f"flip_fail:{pid}")
    S.bump()


def player_buy_follow(search):
    """Avvia su una ricerca con il giocatore scelto: niente ricerca su Futbin, il giocatore entra in watchlist
    in solo acquisto (niente vendita) partendo dal prezzo piu' conveniente della settimana."""
    pl = dict(search.get("player") or {})
    # prezzo di adesso, non quello (nascosto) proposto quando la ricerca e' stata salvata
    week = player_price_week(pl["futbin_id"], pl.get("slug") or "x", pl.get("name") or "", pl.get("revision") or "")
    price = int((week.get("keep") or {}).get("start") or 0)
    if not pl.get("ea_id") and week.get("ea_id"):
        pl["ea_id"] = int(week["ea_id"])
        S.x("UPDATE searches SET player=? WHERE id=?", (json.dumps(pl), search["id"]))
    if price < 150:
        return {"ok": False, "error": "prezzo migliore non disponibile: poche vendite recenti, "
                                      "usa Modifica > Solo acquisto e indica il prezzo"}
    return keep_follow({**search, "player": pl, "keep_price": price})


CLUB_CHECK_EVERY_SEC = 120  # solo vendita: verifica rosa richiesta allo script al massimo ogni 2 minuti


def own_open_count(pid):
    """Carte della rosa registrate per la solo vendita e non ancora vendute."""
    row = S.q("SELECT COUNT(*) c FROM trades t WHERE t.kind='own' AND t.player_id=? "
              "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.kind='sold' AND x.item_id=t.item_id)",
              (int(pid),), one=True)
    return int(row["c"] or 0)


def sell_done(pid):
    """Solo vendita conclusa: toglie dalla watchlist (stesso esito di una compravendita chiusa)."""
    remove_after_sale(pid)


def sell_follow(search):
    """Ricerca in modalita' solo vendita: il giocatore entra in watchlist con la regola di sola vendita (niente
    acquisto). Il prezzo e' il minimo: come nella compravendita si segue il rialzo e si vende quando finisce,
    lo script si mette un gradino sotto l'inserzione piu' bassa. Si vende solo dopo che lo script ha trovato
    la carta nella rosa (club, non assegnati, lista trasferimenti) e l'ha verificata trasferibile."""
    pl = dict(search.get("player") or {})
    if not pl.get("futbin_id") and not pl.get("ea_id"):
        return {"ok": False, "error": "solo vendita: scegli il giocatore dalla lista del club o dai suggerimenti"}
    price = int(search.get("sell_price") or 0)
    if price < 150 and not pl.get("futbin_id"):
        # carta del club senza carta Futbin: il minimo e' il miglior prezzo di adesso (siti o fut.gg)
        price = club_best_price(pl["ea_id"]) or 0
    elif price < 150 or not pl.get("ea_id"):
        # prezzo di adesso, non quello proposto quando la ricerca e' stata salvata
        week = player_price_week(pl["futbin_id"], pl.get("slug") or "x", pl.get("name") or "", pl.get("revision") or "")
        if not pl.get("ea_id") and week.get("ea_id"):
            pl["ea_id"] = int(week["ea_id"])
            # solo se e' una ricerca manuale salvata (dal club non esiste riga in searches)
            if search.get("id"):
                S.x("UPDATE searches SET player=? WHERE id=?", (json.dumps(pl), search["id"]))
        if price < 150:
            price = int((week.get("sell") or {}).get("start") or 0)
    if not pl.get("ea_id"):
        return {"ok": False, "error": "solo vendita: ID EA del giocatore non trovato"}
    if price < 150:
        return {"ok": False, "error": "prezzo minimo non disponibile: poche vendite recenti, "
                                      "usa Modifica > Solo vendita e indica il prezzo"}
    pid = pl["ea_id"]
    known = S.q("SELECT name, rating FROM playerdb WHERE id=?", (pid,), one=True)
    name = (known or {}).get("name") or pl.get("name") or str(pid)
    notes = (f"Futbin #{pl['futbin_id']} {pl.get('revision') or ''} · solo vendita".strip() if pl.get("futbin_id")
             else "dal club · solo vendita")
    S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at, notes) VALUES(?,?,?,?,?)",
        (pid, name, (known or {}).get("rating") or pl.get("rating"), time.time(), notes))
    S.x("UPDATE players SET notes=?, futbin_id=COALESCE(futbin_id, ?) WHERE id=?",
        (notes, pl.get("futbin_id"), pid))
    prev = S.rule(pid)
    if prev.get("keep"):
        # carta presa con solo acquisto / acquista ora: auto vendi e ciclo erano spenti per tenerla,
        # non per scelta dell'utente; in vendita seguono di nuovo l'impostazione globale
        prev = {**prev, "auto_sell": AUTO_INHERIT, "cycle": AUTO_INHERIT, "buy_now": 0}
    S.save_rule({**prev, "player_id": pid, "enabled": 1, "sell_only": 1, "keep": 0, "dip": 0, "max_buy": 0,
                 "sell_price": round_price(price), "min_profit": 0, "max_holding": 0, "auto_buy": 0})
    S.club_asked.pop(pid, None)  # verifica rosa al prossimo heartbeat dello script
    prefetch_card(pid)
    monitor_targets(pid, notify=False)
    pct = S.settings()["sell_trail_pct"]
    S.log(f"Solo vendita {name} ({pid}): verifico che sia nella rosa e trasferibile, poi vendo da "
          f"{round_price(price)} seguendo il rialzo (vendo se scende del {pct:g}% dal massimo)")
    S.bump()
    return {"ok": True, "player_id": pid, "sell_price": round_price(price)}


def club_check_ids():
    """Giocatori in solo vendita ancora senza carta della rosa registrata: lo script li cerca nella Web App."""
    now = time.time()
    out = []
    for r in S.q("SELECT player_id FROM rules WHERE sell_only=1 AND enabled=1"):
        pid = int(r["player_id"])
        if own_open_count(pid) or now - S.club_asked.get(pid, 0) < CLUB_CHECK_EVERY_SEC:
            continue
        S.club_asked[pid] = now
        out.append(pid)
    return out


def club_scan_due():
    """La dashboard ha chiesto di rileggere il club: si dice allo script una volta, ripetendo se non risponde."""
    r, now = S.club_req, time.time()
    if not r["asked"] or now - r["asked"] > CLUB_SCAN_TIMEOUT or now - r["sent"] < CLUB_SCAN_RESEND:
        return False
    if club_wait(now):  # Web App in pausa o senza sessione: si chiede appena e' pronta, non 3 minuti dopo
        return False
    r["sent"] = now
    return True


def club_wait(now):
    """Perche' la lettura del club chiesta non puo' partire ('' se la Web App e' pronta a farla)."""
    sc = S.script
    if now - sc["last_seen"] >= 45:
        return "Web App non collegata: il club si legge appena lo script si collega"
    if sc.get("paused_reason"):
        return f"Web App in pausa ({sc['paused_reason']}): premi «Riprendi» nella Web App"
    if sc.get("ea_ready") is False:
        return "Web App non pronta: accedi alla Web App"
    ver = sc.get("version") or "0"
    if updates.compare_version(ver, CLUB_MIN_USERSCRIPT) < 0:
        # gli script piu' vecchi ignorano la richiesta: l'attesa non finirebbe mai
        return (f"lo userscript in Tampermonkey e' vecchio ({ver}): aggiornalo dal pulsante «⬆ Userscript» "
                f"della dashboard, la lettura del club arriva dalla {CLUB_MIN_USERSCRIPT}")
    return ""


def handle_club(d):
    """Club letto dallo script: carte giocatore con trasferibilita' e posto nella rosa attiva."""
    S.club_req.update(asked=0, sent=0, error="")
    if d.get("error"):
        S.club_req["error"] = str(d["error"])[:200]
        S.log(f"Club: {S.club_req['error']}", "warn")
    else:
        # where: club, non assegnati o lista trasferimenti (gli script vecchi leggono solo il club)
        cards = [{"item_id": str(c.get("item_id") or ""), "def_id": int(c["def_id"]),
                  "name": str(c.get("name") or "")[:60], "rating": c.get("rating"),
                  "tradable": bool(c.get("tradable")), "loan": bool(c.get("loan")),
                  "in_squad": c.get("in_squad"), "where": str(c.get("where") or "club")[:30],
                  "listed": bool(c.get("listed")),
                  "list_price": int(c["list_price"]) if int(c.get("list_price") or 0) > 0 else None,
                  "bought": int(c.get("bought") or 0) or None}
                 for c in d.get("cards") or [] if int(c.get("def_id") or 0) > 0]
        S.x("INSERT OR REPLACE INTO club(id, ts, data) VALUES(1,?,?)",
            (time.time(), json.dumps({"cards": cards, "squad_ok": bool(d.get("squad_ok"))})))
        piles = sum(1 for c in cards if c["where"] != "club")
        S.log(f"Club letto dalla Web App: {len(cards)} giocatori, "
              f"{sum(1 for c in cards if c['in_squad'])} in rosa"
              + (f", {piles} tra non assegnati e lista trasferimenti" if piles else ""))
        if d.get("squad_error"):  # perche' la rosa attiva non si e' letta (per correggere l'adattatore dello script)
            S.log(f"Club: rosa attiva non letta: {str(d['squad_error'])[:600]}", "warn")
    S.bump()
    return {"ok": True}


def club_best_price(pid):
    """(prezzo) per una carta del club: consenso dei siti se fresco, altrimenti fut.gg; None se nessuno."""
    site = S.site.get(pid)
    if site and site.get("price") and time.time() - site.get("ts", 0) < CLUB_SITE_FRESH:
        return int(site["price"])
    try:
        gg, _ = site_prices.futgg_price(pid)
    except Exception:
        return None
    return int(gg) if gg else None


def club_snapshot():
    """Scheda Club: giocatori del club (rosa attiva compresa, segnata in_squad), non assegnati e lista
    trasferimenti, col miglior prezzo noto. Il prezzo e' quello di consenso dei siti per i giocatori in watchlist,
    altrimenti fut.gg (un solo download per tutte le carte)."""
    row = S.q("SELECT ts, data FROM club WHERE id=1", one=True)
    snap = json.loads(row["data"]) if row else {"cards": [], "squad_ok": False}
    selling = {r["player_id"] for r in S.q("SELECT player_id FROM rules WHERE sell_only=1 AND enabled=1")}
    # prezzo d'acquisto: quello registrato dallo script per la carta, altrimenti quello pagato secondo la Web App
    paid = {r["item_id"]: int(r["price"]) for r in S.q(
        "SELECT item_id, price FROM trades WHERE kind IN ('buy','keep','own') AND COALESCE(item_id,'')<>'' "
        "AND price>0 ORDER BY ts")}
    # una riga per giocatore (si vende per def_id): conta la copia piu' vendibile, prima quelle fuori rosa
    # e non gia' in vendita; listed resta True se almeno una copia e' sul mercato
    best = {}
    rank = lambda c: (bool(c.get("tradable")) and not c.get("loan") and not c.get("listed"),
                      not c.get("in_squad"))
    for c in snap["cards"]:
        old = best.get(c["def_id"])
        n = (old["n"] if old else 0) + 1
        chosen = c if not old or rank(c) > rank(old) else old
        listed = bool(c.get("listed")) or bool(old and old.get("listed"))
        list_price = ((c.get("list_price") if c.get("listed") else None)
                      or (old.get("list_price") if old else None))
        best[c["def_id"]] = {**chosen, "n": n, "listed": listed, "list_price": list_price}
    now, gg_error, out = time.time(), "", []
    for c in best.values():
        c.setdefault("where", "club")
        pid = c["def_id"]
        # la Web App a volte da' "---" (dati della carta non caricati): il nome viene dal database giocatori
        if not re.search(r"[^\W\d_]", c["name"] or ""):
            c["name"] = ""
        if not c["name"] or not c.get("rating"):
            known = S.q("SELECT name, rating FROM playerdb WHERE id IN (?,?) ORDER BY id=? DESC LIMIT 1",
                        (pid, pid & 0xFFFFFF, pid), one=True) or {}
            c["name"] = c["name"] or known.get("name") or str(pid)
            c["rating"] = c.get("rating") or known.get("rating")
        price, src, status = None, None, None
        site = S.site.get(pid)
        if site and site.get("price") and now - site.get("ts", 0) < CLUB_SITE_FRESH:
            price, src = site["price"], "siti"
        elif not gg_error:
            try:
                gg, info = site_prices.futgg_price(pid)
            except Exception as e:  # fut.gg giu': la scheda mostra le carte senza prezzo
                gg_error, gg, info = str(e), None, None
            if info and (info.get("isSbc") or info.get("isObjective")):
                status = "premio"
            elif gg == 0:
                status = "estinta"
            elif gg:
                price, src = int(gg), "fut.gg"
        # fut.gg: carte solo SBC/obiettivo non sono mai vendibili, anche se lo script ha letto un flag assente
        tradable = bool(c.get("tradable")) and status != "premio"
        net = net_after_tax(price) if price else None
        buy = paid.get(c.get("item_id")) or c.get("bought")
        out.append({**c, "tradable": tradable, "price": price, "price_src": src, "status": status,
                    "net": net, "selling": pid in selling, "listed": bool(c.get("listed")),
                    "list_price": c.get("list_price"), "buy_price": buy,
                    "profit": net - buy if net and buy else None})
    pending = bool(S.club_req["asked"]) and now - S.club_req["asked"] < CLUB_SCAN_TIMEOUT
    return {"ts": row["ts"] if row else None, "squad_ok": snap["squad_ok"], "cards": out,
            "pending": pending, "wait": club_wait(now) if pending else "",
            "error": S.club_req["error"], "price_error": gg_error,
            "script_online": now - S.script["last_seen"] < 45}


CLUB_FUTBIN_RETRY = 3600  # carta Futbin non trovata per una carta del club: si riprova dopo un'ora
_club_futbin = {}  # def_id -> (ora, carta Futbin o None)


def club_futbin(pid):
    """Scheda Club → Valutazioni: carta Futbin di una carta del club (nome e overall dall'ultima lettura)."""
    hit = _club_futbin.get(pid)
    if hit and (hit[1] or time.time() - hit[0] < CLUB_FUTBIN_RETRY):
        card = hit[1]
    else:
        # anche i giocatori della watchlist (Stato → Vendi → Valutazioni), se non sono nel club letto
        c = next((c for c in club_snapshot_cards() if c["def_id"] == pid), None) \
            or S.q("SELECT name, rating FROM players WHERE id=?", (pid,), one=True)
        if not c:
            return {"ok": False, "error": "carta non trovata nel club: rileggilo dalla Web App"}
        card = futbin_card_for_ea(pid, c["name"], c.get("rating")) or futbin_card_for(pid)
        _club_futbin[pid] = (time.time(), card)
    if not card:
        return {"ok": False, "error": "carta non trovata su Futbin: valutazioni non disponibili"}
    return {"ok": True, "futbin_id": int(card["futbin_id"]), "slug": futbin_scan.card_slug(card),
            "name": card.get("name") or "", "revision": str(card.get("revision") or "")[:40], "rating": card.get("rating")}


def club_snapshot_cards():
    """Carte dell'ultima lettura del club col nome ricavato (senza prezzi: niente download da fut.gg)."""
    row = S.q("SELECT data FROM club WHERE id=1", one=True)
    out = []
    for c in (json.loads(row["data"])["cards"] if row else []):
        if not re.search(r"[^\W\d_]", c.get("name") or "") or not c.get("rating"):
            pid = c["def_id"]
            known = S.q("SELECT name, rating FROM playerdb WHERE id IN (?,?) ORDER BY id=? DESC LIMIT 1",
                        (pid, pid & 0xFFFFFF, pid), one=True) or {}
            if not re.search(r"[^\W\d_]", c.get("name") or ""):
                c["name"] = known.get("name") or ""
            c["rating"] = c.get("rating") or known.get("rating")
        out.append(c)
    return out


def club_sell_card(c, sell_price=0, now=False):
    """Dal club: Solo vendita diretta in watchlist, senza creare una ricerca manuale. `sell_price` = minimo
    scelto (si parte da li' seguendo il rialzo); `now` = al mercato appena lo script trova la carta."""
    res = sell_follow({"mode": "sell", "sell_price": int(sell_price or 0),
                       "player": {"ea_id": c["def_id"], "name": c["name"], "rating": c.get("rating")}})
    pid = res.get("player_id")
    if pid:
        S.x("DELETE FROM sell_at WHERE player_id=?", (pid,))
        if now:
            S.x("INSERT INTO sell_at(player_id, price, mode, ts, note) VALUES(?,?,?,?,?)",
                (pid, 0, "now", time.time(), ""))
            S.log(f"Vendi ora {c['name']}: va in vendita al mercato appena lo script la trova nella rosa", "alert")
        check_sell_signal(pid)  # carta gia' registrata (verifica rosa fatta): vende subito
        S.bump()
    return res


def club_sell_one(def_id, sell_price=0, now=False):
    """Scheda Club → Vendi una carta (anche della rosa attiva): ora al mercato o a partire da un valore."""
    c = next((c for c in club_snapshot_cards() if c["def_id"] == def_id), None)
    if not c:
        return {"ok": False, "error": "carta non trovata nel club: rileggilo dalla Web App"}
    if not c.get("tradable") or c.get("loan"):
        return {"ok": False, "error": "carta non scambiabile"}
    try:
        return club_sell_card(c, sell_price, now)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def club_sell_many(def_ids):
    """Scheda Club → Avvia/Vendi: ogni carta entra in Solo vendita (watchlist) col minimo stimato.
    Non crea righe in Ricerca manuale. Gira in background: ogni carta puo' chiedere Futbin/fut.gg."""
    cards = {c["def_id"]: c for c in club_snapshot()["cards"]}
    todo = [cards[i] for i in dict.fromkeys(def_ids) if i in cards
            and cards[i]["tradable"] and not cards[i]["loan"] and not cards[i]["selling"]]

    def work():
        ok, ko = [], []
        for c in todo:
            try:
                res = club_sell_card(c)
            except Exception as e:  # una carta non deve fermare le altre
                res = {"ok": False, "error": str(e)}
            (ok if res.get("ok") else ko).append(f"{c['name']}" + ("" if res.get("ok") else f" ({res.get('error')})"))
        S.log(f"Club → watchlist: {len(ok)} in Solo vendita" + (f" ({', '.join(ok)})" if ok else "")
              + (f"; non avviate: {'; '.join(ko)}" if ko else ""), "alert" if ko else "info")
        S.bump()

    if todo:
        threading.Thread(target=work, daemon=True).start()
    return {"ok": bool(todo), "count": len(todo),
            "error": "" if todo else "nessuna carta vendibile tra quelle scelte (gia' in Solo vendita o non scambiabili)"}


def sell_untradeable_fail(msg):
    """Esito vendita che indica carta non scambiabile (codici EA o messaggio dello script)."""
    m = (msg or "").lower()
    return any(x in m for x in ("non trasferibile", "non scambiabile", "ea 475", "ea 473"))


def stop_sell_only(pid, why):
    """Spegne una regola Solo vendita e registra il motivo (verifica rosa o rifiuto EA)."""
    rule = S.rule(pid)
    if not rule.get("sell_only") or not rule["enabled"]:
        return False
    name = player_label(pid) or pid
    S.save_rule({**rule, "enabled": 0})
    out = {"checked": time.time(), "status": "stopped", "sell_only": True, "max_buy": 0,
           "sell": rule["sell_price"], "note": f"solo vendita: {why}"}
    S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
        (pid, json.dumps(out), out["checked"]))
    S.log(f"⛔ Solo vendita {name}: {why}. Regola spenta", "alert", key=f"sellonly_ko:{pid}")
    return True


def handle_club_report(rep):
    """Risposta dello script alla verifica rosa: carte con quel giocatore nel club, non assegnati e lista
    trasferimenti, con trasferibilita'. items None = ricerca non riuscita (si riprova)."""
    pid = int(rep.get("player_id") or 0)
    items = rep.get("items")
    rule = S.rule(pid)
    if not pid or not rule.get("sell_only") or not rule["enabled"] or items is None:
        return
    name = player_label(pid) or pid
    # gia' seguite dalla compravendita: solo acquisti e carte della rosa (le carte "tieni" non le vende nessuno)
    known = {r["item_id"] for r in S.q("SELECT item_id FROM trades WHERE player_id=? AND kind IN ('buy','own') "
                                       "AND COALESCE(item_id,'')<>''", (pid,))}
    kept = {r["item_id"] for r in S.q("SELECT item_id FROM trades WHERE player_id=? AND kind='keep' "
                                      "AND COALESCE(item_id,'')<>''", (pid,))}
    tradable = [it for it in items if it.get("tradable") and not it.get("listed")]
    listed = [it for it in items if it.get("listed")]
    fresh = [it for it in tradable if str(it.get("item_id")) not in known]
    for it in fresh:
        iid = str(it["item_id"])
        if iid in kept:  # comprata con Solo acquisto / Acquista ora: ora si vende, col prezzo pagato
            S.x("UPDATE trades SET kind='own' WHERE kind='keep' AND item_id=?", (iid,))
        else:
            S.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                (time.time(), "own", pid, 0, iid))
    if fresh:
        where = ", ".join(sorted({it.get("where") or "club" for it in fresh}))
        S.log(f"Solo vendita {name}: {len(fresh)} carta/e trasferibile/i nella rosa ({where}), "
              f"vendo da {rule['sell_price']} seguendo il rialzo", "alert")
        monitor_targets(pid, notify=False)
        check_sell_signal(pid)
    elif tradable:
        S.log(f"Solo vendita {name}: la carta e' gia' seguita dalla compravendita, la vende quella", "info",
              key=f"sellonly_dup:{pid}")
    else:
        if listed:
            why = "e' gia' in vendita nella lista trasferimenti"
        elif items:
            why = "e' nella rosa ma non e' trasferibile (intrasferibile o in prestito)"
        else:
            why = "non e' nella tua rosa (club, non assegnati, lista trasferimenti)"
        stop_sell_only(pid, why)
    S.bump()


def save_search(d, sid=None):
    """Crea o modifica una ricerca specifica (nome, filtri Futbin, ripetizione automatica, giocatore scelto,
    modalita' compravendita, solo acquisto, acquista ora o solo vendita). In modifica i campi assenti restano
    come sono: l'app cambia la modalita' mandando solo modalita' e prezzo."""
    old = S.search(sid) if sid else None
    d = {**{k: (old or {}).get(k) for k in ("name", "filters", "repeat_min", "ea_filters") if old}, **d}
    name = (d.get("name") or "").strip()[:60] or "Ricerca"
    item_type = d.get("item_type") or (old or {}).get("item_type") or "player"
    if item_type in MARKET_TYPES:
        return save_market_search(d, sid, name, item_type, old)
    filters = futbin_scan.clean_filters(d.get("filters"))
    repeat = max(0, int(d.get("repeat_min") or 0))
    if repeat:
        repeat = max(repeat, 30)  # mai piu' di una ricerca ogni mezz'ora: ognuna fa decine di richieste a Futbin
    player = search_player(d.get("player"), (old or {}).get("player")) if "player" in d else (old or {}).get("player")
    if not player and filters.get("player_name"):
        player = player_from_name(filters)  # nome scritto a mano: la carta, se e' una sola
    mode = d.get("mode") if d.get("mode") in SINGLE_MODES else "trade" if "mode" in d \
        else (old or {}).get("mode") or "trade"
    keep_price = int(d.get("keep_price") or 0) if "keep_price" in d else int((old or {}).get("keep_price") or 0)
    sell_price = int(d.get("sell_price") or 0) if "sell_price" in d else int((old or {}).get("sell_price") or 0)
    flip_buy = d.get("flip_buy") if d.get("flip_buy") in FLIP_BUY else (old or {}).get("flip_buy") or "trail"
    flip_sell = d.get("flip_sell") if d.get("flip_sell") in FLIP_SELL else (old or {}).get("flip_sell") or "trail"
    if mode in SINGLE_MODES:
        repeat = 0  # niente da ripetere: il giocatore e' in watchlist e il server segue il prezzo
    vals = (name, json.dumps(filters), repeat, json.dumps(player) if player else None, mode, keep_price, sell_price,
            flip_buy, flip_sell)
    if sid:
        S.x("UPDATE searches SET name=?, filters=?, repeat_min=?, player=?, mode=?, keep_price=?, sell_price=?,"
            " flip_buy=?, flip_sell=?, item_type='player', ea_filters=NULL, active=0 WHERE id=?", (*vals, sid))
    else:
        sid = S.x("INSERT INTO searches(name, filters, repeat_min, player, mode, keep_price, sell_price, flip_buy,"
                  " flip_sell, created) VALUES(?,?,?,?,?,?,?,?,?,?)", (*vals, time.time()))
    S.bump()
    return S.search(sid)


# ---- ricerche Web App: allenatori, oggetti club e consumabili. Futbin non ha vendite/ora per queste tipologie:
# la Web App cerca sul mercato con i filtri EA e si compra (o si propone) la prima inserzione al prezzo massimo
# o meno, come Acquista ora. Niente watchlist e niente rivendita; un acquisto e la ricerca si ferma.
MARKET_TYPES = {"staff": "Allenatori", "clubInfo": "Oggetti club", "development": "Consumabili"}
MARKET_LEVELS = ("bronze", "silver", "gold", "SP")
MARKET_CATEGORIES = {"staff": ("manager",), "clubInfo": ("kit", "badge", "stadium", "ball", "tifo"),
                     "development": ("playStyle",)}
MARKET_FILTER_KEYS = {"staff": ("level", "nation", "league"), "clubInfo": ("category", "level", "rarity"),
                      "development": ("category", "playStyle", "level")}


def clean_market_filters(item_type, f):
    """Filtri EA ammessi per la tipologia (valori fuori elenco scartati)."""
    f = f if isinstance(f, dict) else {}
    out = {}
    for k in MARKET_FILTER_KEYS[item_type]:
        v = f.get(k)
        if v in (None, ""):
            continue
        if k == "level" and v in MARKET_LEVELS:
            out[k] = v
        elif k == "category" and v in MARKET_CATEGORIES[item_type]:
            out[k] = v
        elif k == "rarity" and str(v) in ("0", "1"):
            out[k] = int(v)
        elif k in ("nation", "league", "playStyle"):
            try:
                if int(v) > 0:
                    out[k] = int(v)
            except (TypeError, ValueError):
                pass
    if item_type == "staff":
        out["category"] = "manager"
    try:
        if int(f.get("min_buy") or 0) > 0:
            out["min_buy"] = int(f["min_buy"])
    except (TypeError, ValueError):
        pass
    return out


def save_market_search(d, sid, name, item_type, old):
    """Ricerca Web App (non giocatori): filtri EA e prezzo massimo. Salvare non la avvia; modificarla la ferma
    solo se cambiano i filtri o la tipologia (il nuovo prezzo vale subito)."""
    filters = clean_market_filters(item_type, d.get("ea_filters"))
    price = int(d.get("keep_price") or 0) if "keep_price" in d else int((old or {}).get("keep_price") or 0)
    same = old and old.get("item_type") == item_type and old.get("ea_filters") == filters
    active = int(bool(same and old.get("active")))
    vals = (name, "{}", 0, None, "now", round_price(price) if price else 0, 0, item_type, json.dumps(filters), active)
    if sid:
        S.x("UPDATE searches SET name=?, filters=?, repeat_min=?, player=?, mode=?, keep_price=?, sell_price=?,"
            " item_type=?, ea_filters=?, active=? WHERE id=?", (*vals, sid))
    else:
        sid = S.x("INSERT INTO searches(name, filters, repeat_min, player, mode, keep_price, sell_price, item_type,"
                  " ea_filters, active, created) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (*vals, time.time()))
    S.bump()
    return S.search(sid)


def market_start(search, on=True):
    """Avvia/ferma una ricerca Web App: attiva, la Web App la cerca a ogni giro dello script."""
    if on and int(search.get("keep_price") or 0) < 150:
        return {"ok": False, "error": "indica il prezzo massimo di acquisto (almeno 150)"}
    S.x("UPDATE searches SET active=? WHERE id=?", (int(on), search["id"]))
    what = MARKET_TYPES.get(search["item_type"], search["item_type"])
    S.log(f"Ricerca Web App {search['name']} ({what}): " + (
        f"compro la prima inserzione a <= {search['keep_price']}" if on else "fermata"))
    S.bump()
    return {"ok": True}


def market_searches_cfg():
    """Ricerche Web App attive per lo script (escluse quelle con una proposta gia' aperta)."""
    out = []
    for s in S.searches():
        if s["item_type"] not in MARKET_TYPES or not s.get("active"):
            continue
        if S.q("SELECT 1 FROM proposals WHERE search_id=? AND status IN ('pending','approved','executing')",
               (s["id"],), one=True):
            continue
        out.append({"id": s["id"], "name": s["name"], "type": s["item_type"], "filters": s["ea_filters"],
                    "max_buy": int(s["keep_price"] or 0)})
    return out


def handle_market_hit(d):
    """Lo script ha trovato un'inserzione per una ricerca Web App: stessi limiti di budget dei giocatori,
    poi proposta (o acquisto automatico) da tenere. In simulazione si registra e la ricerca si ferma."""
    search = S.search(int(d.get("search_id") or 0))
    if not search or search["item_type"] not in MARKET_TYPES or not search.get("active"):
        return {"created": False, "reason": "ricerca non attiva"}
    def_id, bin_, trade_id = int(d["def_id"]), int(d["bin"]), str(d["trade_id"])
    st = S.settings()
    what = MARKET_TYPES[search["item_type"]]
    name = (str(d.get("name") or "").strip() or f"{what} {def_id}")[:60]
    bud = S.budget()
    reason = None
    if not st["trading_enabled"]:
        reason = "compravendita fermata"
    elif bin_ > int(search["keep_price"] or 0):
        reason = "sopra il prezzo massimo"
    elif max_single(st) and bin_ > max_single(st):
        reason = "sopra max_coins_per_buy"
    elif not st["sim_classic"] and S.spent_today() + bin_ > st["daily_spend_limit"]:
        reason = "limite spesa giornaliero"
    elif S.script.get("coins") is not None and S.script["coins"] < bin_:
        reason = "crediti insufficienti"
    elif bud["available"] is not None and bin_ > bud["available"]:
        reason = f"oltre il budget ({bud['available']} con riserva {bud['reserve_pct']}%)"
    elif S.q("SELECT id FROM proposals WHERE trade_id=?", (trade_id,), one=True):
        return {"created": False, "reason": "gia' proposta"}
    elif S.q("SELECT 1 FROM proposals WHERE search_id=? AND status IN ('pending','approved','executing')",
             (search["id"],), one=True):
        return {"created": False, "reason": "proposta gia' in corso per la ricerca"}
    # il nome resta nel registro occasioni: proposte e storico lo prendono da li' (nessuna riga in watchlist)
    opp("listing", player_id=def_id, name=name, price=bin_, ok=reason is None, reason=reason or "proposta",
        trade_id=trade_id, max_buy=search["keep_price"], search_id=search["id"], item_type=search["item_type"])
    if reason:
        return {"created": False, "reason": reason}
    if st["sim_classic"]:
        S.x("UPDATE searches SET active=0 WHERE id=?", (search["id"],))
        S.log(f"🧪 Simulazione: comprerei {name} ({what}) a {bin_} dalla ricerca {search['name']}: ricerca fermata",
              "alert")
        S.bump()
        return {"created": False, "simulated": True, "reason": "simulazione"}
    ttl = st["proposal_ttl_sec"]
    if d.get("expires_in"):
        ttl = max(5, min(ttl, int(d["expires_in"]) - 5))
    auto = bool(st["auto_buy"])
    prop = S.create_proposal("buy", def_id, bin_, 0, trade_id=trade_id, ttl=ttl, auto=auto)
    S.x("UPDATE proposals SET search_id=? WHERE id=?", (search["id"], prop))
    if auto:
        S.log(f"Acquisto automatico #{prop}: {name} ({what}) a {bin_} dalla ricerca {search['name']}", "alert")
    else:
        S.log(f"Occasione: {name} ({what}) a {bin_} -> proposta #{prop} (ricerca {search['name']})", "alert",
              notify=False)
    S.bump()
    return {"created": True, "proposal_id": prop, "auto": auto}


def filter_options(refresh=False):
    """Valori dei filtri per la dashboard, letti da Futbin e tenuti in memoria."""
    if refresh or not S.options["data"] or time.time() - S.options["ts"] > OPTIONS_TTL:
        try:
            S.options.update(data=futbin_scan.filter_options(futbin_scan.Fetcher(delay=0, retries=2)), ts=time.time())
        except RuntimeError as e:
            if not S.options["data"]:  # senza Futbin: niente campionati/versioni, il resto c'e' comunque
                return {"leagues": [], "nations": [], "versions": [], "positions": futbin_scan.POSITIONS,
                        "position_labels": futbin_scan.POSITION_LABELS,
                        "position_abbr": futbin_scan.POSITION_ABBR,
                        "playstyles": futbin_scan.PLAYSTYLES, "roles": futbin_scan.ROLES,
                        "stats": list(futbin_scan.STAT_KEYS), "error": str(e)}
    return S.options["data"]


# autocomplete nome giocatore nelle ricerche: Futbin (stesso /players/search della ricerca),
# con fallback al database Web App se Futbin non risponde.
_suggest_cache = {}  # q_lower -> (ts, payload)
_SUGGEST_TTL = 60


def player_name_suggest(q):
    """Suggerimenti per il campo nome della ricerca specifica (debounce lato client)."""
    q = (q or "").strip()[:60]
    if len(q) < 2:
        return {"results": [], "source": ""}
    key = q.lower()
    hit = _suggest_cache.get(key)
    if hit and time.time() - hit[0] < _SUGGEST_TTL:
        return hit[1]
    results, source, err = [], "futbin", ""
    try:
        cards = futbin_scan.search_by_name(futbin_scan.Fetcher(delay=0, retries=1), q)
        for c in cards[:30]:
            results.append({
                "name": c.get("name") or "",
                "rating": c.get("rating"),
                "revision": c.get("revision") or "",
                "futbin_id": c.get("futbin_id"),
                "slug": c.get("slug") or "",
                "position": c.get("position") or "",
            })
    except Exception as e:
        err = str(e)
        source = "playerdb"
        rows = S.q("SELECT * FROM playerdb WHERE name LIKE ? ORDER BY rating DESC LIMIT 30", (f"%{q}%",))
        results = [{"name": r["name"], "rating": r.get("rating"), "revision": "",
                    "id": r["id"], "position": ""} for r in rows]
        if not results and not err:
            err = "nessun risultato"
    payload = {"results": results, "source": source, "error": err}
    if results or source == "futbin":
        _suggest_cache[key] = (time.time(), payload)
        if len(_suggest_cache) > 200:  # evita crescita infinita
            oldest = sorted(_suggest_cache.items(), key=lambda kv: kv[1][0])[:50]
            for k, _ in oldest:
                _suggest_cache.pop(k, None)
    return payload


def merge_cycle_results(prev, new, scout_mode=None):
    """Risultati del ciclo di ricerca: quelli dei giri precedenti piu' i nuovi, riordinati come scan()."""
    rows = list(prev or []) + list(new)
    score = "movers_score" if scout_mode == "movers" else "gain_score"
    rows.sort(key=lambda r: (bool(r.get("ok")), r.get(score) or 0, r.get("profit") or 0), reverse=True)
    for n, r in enumerate(rows, 1):
        r["rank"] = n
    return rows


def start_scan(budget_override=None, search_id=SEARCH_GENERAL, level=1):
    """Avvia in background una ricerca occasioni su Futbin: la generale (budget e profitto minimo attuali)
    oppure una specifica con i suoi filtri. Le ricerche girano una alla volta: le altre restano in coda.

    Ricerca generale senza carte nuove nei parametri: riparte subito estesa (level 2 = carte 101-200 con
    scan_top 100, poi 3x...) fino a scan_extend_max, senza rianalizzare le carte gia' viste nel ciclo."""
    run = S.run_state(search_id)
    if run["running"]:
        return False, "ricerca gia' in corso"
    search = S.search(search_id) if search_id else None
    if search_id and not search:
        return False, "ricerca inesistente"
    st = S.settings()
    level = 1 if search else max(1, level)
    filters = search["filters"] if search else {}
    bud = S.budget()
    budget = int(budget_override) if budget_override else bud["available"]
    if not budget:
        return False, "budget sconosciuto: apri la Web App con lo userscript attivo (servono i crediti)"
    if not search and level == 1:
        run.update(cycle_started=time.time(), seen=set())  # nuovo ciclo: si riparte dalle prime scan_top
    seen = set(run.get("seen") or ()) if level > 1 else set()
    min_profit = filters.get("min_profit") or st["min_trade_profit"]
    label = f"Ricerca \u00ab{search['name']}\u00bb" if search else "Ricerca occasioni"
    if level > 1:
        label += f" (estensione {level}x)"
    run.update(running=True, queued=True, cancel=False, progress="In coda (un'altra ricerca su Futbin \u00e8 in corso)\u2026",
               started=time.time(), finished=0, results=[], info={}, error="", budget=budget, min_profit=min_profit)
    S.bump()

    def progress(msg):
        run["progress"] = msg
        S.bump()

    def run_scan():
        nonlocal extend_to
        try:
            with FUTBIN_LOCK:
                if run["cancel"]:
                    raise RuntimeError("scansione annullata")
                run["queued"] = False
                progress("Avvio\u2026")
                results, info = futbin_scan.scan(
                    budget, min_profit, buy_q=st["scan_buy_pct"] / 100, sell_q=st["scan_sell_pct"] / 100,
                    max_drop_7d=st["scan_max_drop_7d"], progress=progress, cancel=lambda: run["cancel"],
                    roi_bands=scan_roi_bands(st), max_buy=max_single(st),
                    filters=filters, drift_pct_day=st["price_drift_pct_day"], calendar=st["wl_calendar"],
                    hold_hours=st["drift_hold_hours"], scout_mode=st.get("scan_scout_mode", "liquid"),
                    entry_min_history_h=st["entry_min_history_h"],
                    entry_trend_window_h=st["entry_trend_window_h"],
                    entry_max_drop_pct=st["entry_max_drop_pct"],
                    **({} if search else {"top": st["scan_top"], "pool": st["scan_top"] * level, "exclude": seen}))
            checked = set(info.pop("checked", ()))
            if not search:
                run["seen"] = seen | checked
                info["extend_level"] = level
                if level > 1:
                    info["summary"] = (f"Estensione {level}x: carte dopo le {len(seen)} gia' analizzate"
                                       + (f" · {info['summary']}" if info.get("summary") else ""))
            followed = {r["id"] for r in S.q("SELECT id FROM players")}
            for r in results:
                r["followed"] = r.get("ea_id") in followed
                persist_scan_timing(r)
                try:
                    hist_track(r)
                    opp("scan", player_id=r.get("ea_id"), futbin_id=r.get("futbin_id"), name=r.get("name"),
                        revision=r.get("revision"), price=r.get("buy_target"), sell=r.get("sell_target"),
                        profit=r.get("profit"), ok=r.get("ok"), reason=r.get("note") or "",
                        search=label, rating=r.get("rating"), category=r.get("category"), tier=r.get("tier"),
                        rank=r.get("rank"), list_price=r.get("list_price"), sold_median=r.get("sold_median"),
                        roi_pct=r.get("roi_pct"), sales_per_hour=r.get("sales_per_hour"),
                        buys_per_hour=r.get("buys_per_hour"), sales_7d=r.get("sales_7d"),
                        trend_7d_pct=r.get("trend_7d_pct"), drift_pct_day=r.get("drift_pct_day"),
                        cheapest_hour=r.get("cheapest_hour"), dearest_hour=r.get("dearest_hour"),
                        group=market_cycle.group_of(r.get("revision"), r.get("category") or ""))
                except Exception as e:  # il registro e' un extra: la ricerca resta valida
                    print("registro ricerca:", e, flush=True)
            shown = results
            if not search:
                # short list del ciclo: i giri 1x..Nx insieme, non solo le carte dell'ultima estensione
                shown = merge_cycle_results(run.get("cycle_results") if level > 1 else [], results,
                                            st.get("scan_scout_mode"))
                run["cycle_results"] = shown
                if level > 1:
                    info["analyzed_level"], info["analyzed"] = info.get("analyzed", 0), len(shown)
            run.update(results=shown, info=info, error=info.get("error", ""))
            ok = sum(1 for r in results if r["ok"])
            stop = ("error" if info.get("error") else
                    "list_end" if info.get("list_end") is not None else
                    "page_cap" if info.get("page_cap") else
                    "top" if info.get("candidates", 0) >= (info.get("scan_top") or st["scan_top"]) else
                    "empty")
            try:
                opp("scan_run", name=label, ok=ok > 0,
                    reason=info.get("summary") or info.get("error") or stop,
                    candidates=info.get("candidates"), analyzed=info.get("analyzed"),
                    scan_top=info.get("scan_top") or (None if search else st["scan_top"]),
                    list_pages=info.get("list_pages"), page_cap=info.get("page_cap"),
                    list_end=info.get("list_end"), min_price=info.get("min_price"),
                    max_price=info.get("max_price"), extra_candidates=info.get("extra_candidates"),
                    requests=info.get("requests"), stop=stop, ok_count=ok, budget=budget,
                    widen_min=info.get("widen_min"), bands=info.get("bands"),
                    max_by=info.get("max_by"), max_list_pages=info.get("max_list_pages"), level=level)
            except Exception as e:
                print("registro scan_run:", e, flush=True)
            # avviso (APK) solo per carte nuove: non gia' in watchlist e non gia' segnalate di recente.
            # Su Telegram la ricerca occasioni non va: li' solo compravendita vera e simulata
            fresh = [r for r in results if r["ok"] and not r["followed"]
                     and not S.repeat_notice(f"cand:{r.get('ea_id') or r.get('futbin_id')}")]
            if not search and S.settings()["scan_auto_follow"]:
                auto_follow(results)
            # niente di nuovo nei parametri: estensione alle carte successive (solo se ne ha analizzate di nuove)
            new_ok = [r for r in results if r["ok"] and not r["followed"]]
            # giro non pieno = lista finita: un'altra estensione non troverebbe carte nuove
            if (not search and not new_ok and len(checked) >= st["scan_top"] and not info.get("error")
                    and level < S.settings()["scan_extend_max"]):
                extend_to = level + 1
            if not search:
                auto_follow_dip(results)
            names = ", ".join(r.get("name") or "?" for r in fresh[:5]) + (" …" if len(fresh) > 5 else "")
            S.log(f"{label}: {ok} carte nei parametri (profitto minimo {min_profit}) "
                  f"(budget {budget}, {info.get('requests', 0)} richieste Futbin)"
                  + (f" · {info.get('summary')}" if info.get("summary") else "")
                  + (f" · nuove: {names}" if fresh else ""), "alert" if fresh else "info", notify=False)
        except Exception as e:  # la ricerca non deve mai far cadere il server
            run["error"] = str(e)
            S.log(f"{label} interrotta: {e}", "info" if run["cancel"] else "alert", notify=False)
        finally:
            run.update(running=False, queued=False, progress="", finished=time.time())
            S.bump()
        if extend_to and not run["cancel"]:
            S.log(f"{label}: nessuna carta nuova nei parametri, estendo a {extend_to}x "
                  f"(salto le {len(run['seen'])} gia' analizzate)", notify=False)
            start_scan(search_id=search_id, level=extend_to)

    extend_to = 0
    threading.Thread(target=run_scan, daemon=True).start()
    return True, ""


def repeat_loop():
    """Rilancia la ricerca candidati ogni scan_auto_every_min minuti (la prima poco dopo l'avvio) e le ricerche
    specifiche con ripetizione automatica (repeat_min) quando e' passato l'intervallo."""
    while True:
        time.sleep(60)
        try:
            every = S.settings()["scan_auto_every_min"] * 60
            run = S.scan
            # l'intervallo conta dal giro 1x: le estensioni 2x..10x non spostano il ciclo successivo
            last = run.get("cycle_started") or S.started_at - every
            if every and not run["running"] and time.time() - last >= every:
                ok, err = start_scan()
                if not ok:  # di solito budget sconosciuto (Web App chiusa): si riprova tra 10 minuti
                    run["cycle_started"] = time.time() - every + 600
            for s in S.searches():
                if not s["repeat_min"] or s["mode"] in SINGLE_MODES:
                    continue
                run = S.run_state(s["id"])
                last = max(run["started"], S.started_at)
                if not run["running"] and time.time() - last >= s["repeat_min"] * 60:
                    ok, err = start_scan(search_id=s["id"])
                    if not ok:
                        run["started"] = time.time()  # budget sconosciuto: riprova al prossimo intervallo
        except Exception as e:
            print("repeat_loop:", e, flush=True)


def record_price(pid, price, listings=0, source="webapp"):
    S.x("INSERT INTO prices(player_id, ts, price, listings, source) VALUES(?,?,?,?,?)",
        (pid, time.time(), price, listings, source))
    check_sim_sales(pid, price)
    update_buy_trail(pid)
    monitor_targets(pid)
    maybe_log_buy_signal(pid)
    check_sell_signal(pid)
    S.bump()


SITE_STATUS_IT = {"estinta": "carta estinta sui siti", "non_scambiabile": "per i siti non è scambiabile",
                  "dati_mancanti": "nessun prezzo dai siti"}


def site_price_check(pid, fetcher):
    """Prezzo di consenso Futbin/fut.gg/EasySBC per un giocatore della watchlist: scartata la fonte piu'
    lontana, media delle altre. Mai ripiego sulla Web App (le sue ricerche servono solo alla compravendita):
    con una sola fonte o fonti discordanti il prezzo si registra lo stesso e resta un avviso."""
    card = futbin_card_for(pid)
    page = None
    # Futbin una richiesta alla volta: se una ricerca occasioni lo sta usando, si va con le altre due fonti
    if (card or fetcher) and FUTBIN_LOCK.acquire(blocking=False):
        html_page = None
        try:
            if card:
                html_page = fetcher.get(
                    f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/{futbin_scan.card_slug(card)}")
            else:  # aggiunto per nome o ID EA: si cerca la carta su Futbin (la sua pagina da' anche il prezzo)
                card, html_page = futbin_lookup(pid, fetcher)
        except Exception as e:
            print("site_price futbin:", e, flush=True)
        finally:
            FUTBIN_LOCK.release()
        page = (lambda: html_page) if html_page else None
    r = site_prices.consensus(pid, page)
    S.site[pid] = r
    st = S.settings()
    reason = ""
    if not r["price"]:
        reason = SITE_STATUS_IT.get(r["status"], "nessun prezzo dai siti")
    elif len(r["prices"]) - (1 if r["dropped"] else 0) < 2:
        reason = "una sola fonte"
    elif r["spread_pct"] > st["site_spread_max_pct"]:
        reason = f"fonti discordanti ({r['spread_pct']}%)"
    if reason:
        S.site_warn[pid] = reason
    else:
        S.site_warn.pop(pid, None)
    if r["price"]:
        record_price(pid, round_price(r["price"]), 0, "siti")
    else:
        maybe_log_buy_signal(pid)
        check_sell_signal(pid)  # senza nuovo prezzo: record_price non gira; ripeti sul dato siti in cache
    return r


def futbin_lookup(pid, fetcher):
    """Trova la carta Futbin di un giocatore senza ID Futbin: ricerca per nome, poi l'ID EA sulla pagina deve
    coincidere. Salva l'ID in players.futbin_id e ritorna (carta, HTML pagina) oppure (None, None).
    Va chiamata tenendo FUTBIN_LOCK; le richieste rispettano la pausa del Fetcher."""
    if time.time() - S.futbin_miss.get(pid, 0) < FUTBIN_LOOKUP_RETRY:
        return None, None
    row = S.q("SELECT p.name, COALESCE(p.rating, d.rating) rating, d.name db_name FROM players p "
              "LEFT JOIN playerdb d ON d.id = p.id WHERE p.id=?", (pid,), one=True) or {}
    name = (row.get("name") or row.get("db_name") or "").strip()
    if not name or name.isdigit():
        S.futbin_miss[pid] = time.time()
        return None, None
    cards = futbin_scan.search_by_name(fetcher, name)
    if row.get("rating"):  # prima le versioni con la stessa valutazione
        cards.sort(key=lambda c: c.get("rating") != row["rating"])
    for card in cards[:FUTBIN_LOOKUP_PAGES]:
        try:
            html_page = fetcher.get(f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/{futbin_scan.card_slug(card)}")
        except RuntimeError:
            continue
        if futbin_scan.ea_id_from_page(html_page) == pid:
            S.x("UPDATE players SET futbin_id=? WHERE id=?", (card["futbin_id"], pid))
            S.futbin_miss.pop(pid, None)
            S.log(f"{name} ({pid}): carta Futbin #{card['futbin_id']} trovata, prezzi anche da Futbin")
            return {**card, "ea_id": pid}, html_page
    S.futbin_miss[pid] = time.time()
    return None, None


def site_price_loop():
    """Aggiorna dai siti i prezzi in fase acquisto (S.price_watched senza holdings/sim), ogni
    price_check_every_min. Le carte possedute o in vendita le aggiorna la Web App (price_sell_check_every_min)."""
    fetcher = futbin_scan.Fetcher(delay=3, retries=2)
    last = {}
    while True:
        time.sleep(20)
        try:
            st = S.settings()
            if not st["site_prices"]:
                S.site_warn.clear()
                continue
            for p in S.q("SELECT id FROM players"):
                pid = p["id"]
                if not S.price_watched(pid):
                    S.site_warn.pop(pid, None)
                    continue
                if S.holdings.get(pid) or S.sim_open(pid):
                    continue  # vendita: prezzo dalla Web App (heartbeat webapp_check)
                if time.time() - last.get(pid, 0) < S.price_every_min(pid, st) * 60:
                    continue
                last[pid] = time.time()
                site_price_check(pid, fetcher)
                time.sleep(1)
        except Exception as e:
            print("site_price_loop:", e, flush=True)


BLOCKED_PRICE_EVERY = 3600  # carte in Bloccata (fuori da price_watched): prezzo dai siti al massimo ogni ora


def blocked_prunable(p):
    """Carta in Bloccata (exec gruppo 2-3) che la pulizia puo' togliere: con una vendita stimata fissata nella
    regola (quella automatica segue il mercato) e mai posseduta, in vendita (anche simulata), Solo acquisto
    o con proposte aperte. Mai quelle ferme solo per il budget: conviene ancora, tornano coi crediti."""
    rule = p["rule"]
    if (p.get("exec") or {}).get("group", 0) < 2 or rule.get("keep") or rule.get("sell_only") \
            or not rule.get("sell_price") or (p.get("targets") or {}).get("status") == "over_budget":
        return False
    if p.get("holdings") or p.get("my_cards") or p.get("sim_open"):
        return False
    return not S.q("SELECT id FROM proposals WHERE player_id=? AND status IN ('pending','approved','executing') "
                   "LIMIT 1", (p["id"],), one=True)


def blocked_prune_reason(p, st, price):
    """Perche' togliere la carta (blocked_prunable) col mercato a `price`, o None: oltre la vendita stimata
    + blocked_remove_pct, comprarla al max acquisto e rivenderla non e' realistico."""
    sell = int(p["rule"]["sell_price"])
    if not price or price <= sell * (1 + st["blocked_remove_pct"] / 100):
        return None
    return f"mercato {coins(price)} oltre la vendita stimata {coins(sell)} (+{round((price - sell) / sell * 100, 1)}%)"


def prune_blocked(fetcher=None, last=None, force=False):
    """Toglie dalla watchlist le carte in Bloccata col mercato oltre la stima di vendita (blocked_prune_reason).
    Le carte con la regola spenta non hanno prezzi periodici: se il prezzo e' vecchio lo si chiede ai siti
    (al massimo ogni BLOCKED_PRICE_EVERY per carta). force=True: dal pulsante Rivalida, aggiorna subito i
    prezzi dai siti; con blocked_autoremove spento non toglie niente neanche lui. Ritorna i nomi tolti."""
    st = S.settings()
    if not st["blocked_autoremove"]:
        return []
    last = {} if last is None else last
    removed = []
    for p in S.players():
        if not blocked_prunable(p):
            continue  # attiva, senza stima di vendita, posseduta o con proposte: il prezzo non serve
        pid = p["id"]
        lp = S.steady_price(pid)
        fresh = lp and lp["price"] and time.time() - lp["ts"] <= BLOCKED_PRICE_EVERY
        need = force or (not fresh and time.time() - last.get(pid, 0) >= BLOCKED_PRICE_EVERY)
        if need and fetcher and st["site_prices"]:
            last[pid] = time.time()
            site_price_check(pid, fetcher)
            lp = S.steady_price(pid)
            fresh = lp and lp["price"] and time.time() - lp["ts"] <= BLOCKED_PRICE_EVERY
        if not fresh:
            continue  # prezzo vecchio: anche force (pulsante Rivalida) non cancella su dato stale
        why = blocked_prune_reason(p, st, lp["price"])
        if not why:
            continue
        S.x("DELETE FROM players WHERE id=?", (pid,))
        S.x("DELETE FROM rules WHERE player_id=?", (pid,))
        S.x("DELETE FROM targets WHERE player_id=?", (pid,))
        S.site.pop(pid, None)
        S.site_warn.pop(pid, None)
        name = p["name"] or str(pid)
        S.log(f"🧹 Tolto da Bloccata: {name} ({pid}), {why}")
        removed.append(name)
    if removed:
        S.bump()
    return removed


def _single_mode_search(pid, mode):
    """Ricerca in solo acquisto (keep) o solo vendita (sell) da cui il giocatore e' entrato in watchlist.
    `mode` anche tupla: l'acquisto della compravendita manuale (flip) e' un solo acquisto."""
    modes = mode if isinstance(mode, tuple) else (mode,)
    for s in S.searches():
        if s.get("mode") in modes and int((s.get("player") or {}).get("ea_id") or 0) == int(pid):
            return s
    return None


def revalue_single_mode(pid, fetcher=None):
    """Rivalida di solo acquisto / solo vendita: prezzo aggiornato dai siti e prezzo di partenza dalla
    valutazione di adesso. Solo acquisto: abbassa max_buy se la stima e' scesa (mai alza), anche con
    keep_price in ricerca o trailing gia' armato. Solo vendita: resta invariato se scelto a mano o se
    il trailing e' in corso (si perderebbe il massimo toccato)."""
    rule = S.rule(pid)
    keep = bool(rule.get("keep"))
    field = "max_buy" if keep else "sell_price"
    old = rule[field]
    if fetcher and S.settings()["site_prices"]:
        site_price_check(pid, fetcher)
    s = _single_mode_search(pid, (("now" if rule.get("buy_now") else "keep"), "flip") if keep else "sell")
    pl = (s or {}).get("player") or {}
    if not pl.get("futbin_id"):
        return {"ok": False, "price": old, "reason": "ricerca del giocatore non trovata, prezzo invariato"}
    if not keep:
        if int(s.get("sell_price") or 0) >= 150:
            return {"ok": True, "price": old, "reason": "prezzo scelto a mano nella ricerca"}
        if (S.q("SELECT 1 FROM sell_trail WHERE player_id=?", (pid,), one=True) or S.q(
                "SELECT 1 FROM proposals WHERE kind='sell' AND player_id=? AND status IN ('pending','approved','executing')",
                (pid,), one=True) or S.q(
                "SELECT 1 FROM trades t WHERE t.kind='own' AND t.player_id=? "
                "AND EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='list') "
                "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind='sold')", (pid,), one=True)):
            return {"ok": True, "price": old, "reason": "vendita gia' in corso, prezzo invariato"}
    _week_cache.pop(pl["futbin_id"], None)  # valutazione di adesso, non quella in memoria
    week = player_price_week(pl["futbin_id"], pl.get("slug") or "x", pl.get("name") or "", pl.get("revision") or "")
    price = round_price(int((week.get("keep" if keep else "sell") or {}).get("start") or 0))
    if price < 150:
        return {"ok": False, "price": old, "reason": "valutazione non disponibile: poche vendite recenti"}
    if keep and old >= 150:
        price = min(old, price)  # solo al ribasso: la stima non alza mai il massimo di acquisto
    if price != old:
        S.save_rule({**rule, field: price})
        name = player_label(pid) or pid
        S.log(f"Rivalida {'solo acquisto' if keep else 'solo vendita'} {name}: "
              f"{'acquisto' if keep else 'vendita minima'} {old} → {price} dalla valutazione di adesso")
        if keep and s and s.get("id"):
            S.x("UPDATE searches SET keep_price=? WHERE id=?", (price, s["id"]))
        # in Bloccata monitor_targets non riscrive: aggiorna max_buy nello stato visibile
        if keep and not rule["enabled"]:
            prev = S.target_state(pid) or {}
            if prev.get("status") in BLOCKED_STATUSES:
                prev.update(max_buy=price, checked=time.time())
                S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
                    (pid, json.dumps(prev), time.time()))
    monitor_targets(pid, notify=False)
    return {"ok": True, "price": price, "source": week.get("source")}


def revalue_blocked(p, fetcher=None, st=None, allocated=0):
    """Rivalida di una carta classica in Bloccata (acquisto fermato, non conveniente o oltre il budget): nuovi
    target dai percentili e controllo mercato come per le attive. Se ora conviene e il max acquisto sta nel
    credito rimasto (crediti − riserva − in corso − carte prima in lista) torna in Attiva, altrimenti resta
    in Bloccata col motivo aggiornato.
    None per le carte da non toccare: regola spenta a mano, solo acquisto/vendita, ciclo, rimbalzo, posseduta."""
    rule, pid = p["rule"], p["id"]
    prev = S.target_state(pid) or {}
    if rule["enabled"] or prev.get("status") not in BLOCKED_STATUSES or rule.get("keep") or rule.get("sell_only") \
            or S.is_cycle(rule) or S.is_dip(rule) or holding_open(pid):
        return None
    st = st or S.settings()
    name = p["name"] or str(pid)
    d = {"id": pid, "name": name, "sim": S.is_sim(rule), "old_buy": rule["max_buy"], "old_sell": rule["sell_price"]}
    if fetcher and st["site_prices"]:
        site_price_check(pid, fetcher)  # regola spenta: niente prezzi periodici, serve quello di adesso
    res = refresh_classic_targets(pid, blocked=True)
    if res.get("calc"):
        d["calc"] = res["calc"]
    d["source"] = res.get("source")
    after, room = S.rule(pid), list_buy_room(pid, allocated, st)
    if res.get("ok") and room is not None and after["max_buy"] > room:
        _stamp_target_refresh(pid, False, note=over_budget_note(after["max_buy"], room, shared=bool(allocated)),
                              status="over_budget")
    elif res.get("ok"):
        S.save_rule({**after, "enabled": 1})
        monitor_targets(pid, notify=False, _skip_percentile=True)  # rialzo/ribasso col mercato di adesso
        if S.rule(pid)["enabled"]:
            S.log(f"{'🧪 ' if d['sim'] else ''}✅ {name}: tornato in Attiva — rivalidato ({res.get('source')}), "
                  f"max acquisto {after['max_buy']}, vendita {after['sell_price']}")
    elif (S.target_state(pid) or {}).get("status") not in BLOCKED_STATUSES:
        # attesa stabilita' del mercato: resta in Bloccata col suo stato, motivo aggiornato
        _stamp_target_refresh(pid, False, note=f"rivalida: {res.get('reason') or 'non riuscita'}",
                              status=prev["status"])
    after, ts, lp = S.rule(pid), S.target_state(pid) or {}, S.steady_price(pid)
    d.update(buy=after["max_buy"], sell=after["sell_price"], market=lp["price"] if lp else None,
             market_ts=lp["ts"] if lp else None, note=ts.get("note"))
    d.update(old_profit=net_after_tax(d["old_sell"]) - d["old_buy"] if d["old_sell"] else None,
             profit=net_after_tax(d["sell"]) - d["buy"] if d["sell"] else None)
    if after["enabled"]:
        d["outcome"] = "unblocked"
    else:
        d.update(outcome="still_blocked", reason=ts.get("note") or res.get("reason"))
    return d


def validate_watchlist():
    """Rivalida subito i target classici attivi (reali e in simulazione), poi rivaluta le Bloccate e le pulisce.
    Solo acquisto e solo vendita: prezzo di partenza dalla valutazione di adesso (revalue_single_mode);
    solo acquisto solo al ribasso. Il credito spendibile e' quello di adesso (crediti − riserva − in corso)
    e si assegna in ordine di lista: classico e solo acquisto col max oltre il rimasto passano in Bloccata;
    le Bloccate che ora convengono e stanno nel credito rimasto tornano in Attiva (revalue_blocked).
    Solo acquisto in Bloccata: abbassa ancora il max se la stima e' scesa, non si riattiva da sola e non
    viene tolta dalla pulizia. Pulsante manuale in Stato: ignora target_refresh_h; la pulizia segue
    blocked_autoremove. details: effetto per carta, per il popup del pulsante."""
    refreshed, failed, skipped, waiting = 0, 0, 0, 0
    details = []
    fetcher = futbin_scan.Fetcher(delay=0.5, retries=1)
    st = S.settings()
    allocated = 0  # max acquisto gia' tenuto dalle carte prima in lista
    fetched = {}  # prezzi gia' chiesti ai siti per le Bloccate rivalutate: la pulizia non li richiede
    for p in S.players():
        rule = p["rule"]
        pid = p["id"]
        if not rule["enabled"]:
            prev = S.target_state(pid) or {}
            # solo acquisto in Bloccata (rialzo): rivalida il max al ribasso, resta ferma finche' non la riattivi
            if rule.get("keep") and prev.get("status") in BLOCKED_STATUSES:
                d = {"id": pid, "name": p["name"] or str(pid), "sim": S.is_sim(rule), "mode": "keep",
                     "old_buy": rule["max_buy"], "old_sell": rule["sell_price"]}
                try:
                    res = revalue_single_mode(pid, fetcher)
                except Exception as e:
                    print("revalue_single_mode:", e, flush=True)
                    res = {"ok": False, "reason": f"rivalida fallita: {e}"}
                after, ts, lp = S.rule(pid), S.target_state(pid) or {}, S.steady_price(pid)
                if after["enabled"]:  # la rivalida non deve riaccendere da sola un solo acquisto in Bloccata
                    S.save_rule({**after, "enabled": 0})
                    after = S.rule(pid)
                d.update(buy=after["max_buy"], sell=after["sell_price"], market=lp["price"] if lp else None,
                         market_ts=lp["ts"] if lp else None, note=ts.get("note") or prev.get("note"),
                         reason=res.get("reason") or ts.get("note") or prev.get("note"),
                         source=res.get("source"), outcome="still_blocked")
                if res.get("ok"):
                    refreshed += 1
                else:
                    failed += 1
                    d["outcome"] = "failed"
                details.append(d)
                fetched[pid] = time.time()
                allocated = settle_list_credit(pid, allocated, st)
                continue
            try:
                d = revalue_blocked(p, fetcher, st, allocated)
            except Exception as e:
                print("revalue_blocked:", e, flush=True)
                d = {"id": pid, "name": p["name"] or str(pid), "sim": S.is_sim(rule), "old_buy": rule["max_buy"],
                     "old_sell": rule["sell_price"], "outcome": "failed", "reason": f"rivalida fallita: {e}"}
            if d:
                fetched[pid] = time.time()
                details.append(d)
            allocated = settle_list_credit(pid, allocated, st)
            continue
        d = {"id": pid, "name": p["name"] or str(pid), "sim": S.is_sim(rule),
             "old_buy": rule["max_buy"], "old_sell": rule["sell_price"]}
        if rule.get("keep") or rule.get("sell_only"):
            d["mode"] = "keep" if rule.get("keep") else "sell"
            try:
                res = revalue_single_mode(pid, fetcher)
            except Exception as e:
                print("revalue_single_mode:", e, flush=True)
                res = {"ok": False, "reason": f"rivalida fallita: {e}"}
            after, ts, lp = S.rule(pid), S.target_state(pid) or {}, S.steady_price(pid)
            d.update(buy=after["max_buy"], sell=after["sell_price"], market=lp["price"] if lp else None,
                     market_ts=lp["ts"] if lp else None, note=ts.get("note"), reason=res.get("reason"),
                     source=res.get("source"))
            if not after["enabled"] and (ts.get("status") in BLOCKED_STATUSES):
                d["outcome"] = "blocked"
                d["reason"] = ts.get("note") or d.get("reason")
                refreshed += 1
            elif res.get("ok"):
                refreshed += 1
                d["outcome"] = "changed" if (d["buy"], d["sell"]) != (d["old_buy"], d["old_sell"]) else "same"
            else:
                failed += 1
                d["outcome"] = "failed"
            was_on = after["enabled"]
            allocated = settle_list_credit(pid, allocated, st)
            if was_on and not S.rule(pid)["enabled"]:
                if d.get("outcome") == "failed":
                    failed -= 1
                ts = S.target_state(pid) or {}
                d.update(outcome="blocked", reason=ts.get("note") or d.get("reason"),
                         note=ts.get("note"), buy=S.rule(pid)["max_buy"])
            details.append(d)
            continue
        if S.is_cycle(rule) or S.is_dip(rule):
            allocated = settle_list_credit(pid, allocated, st)
            continue
        if holding_open(pid):
            skipped += 1
            details.append({**d, "outcome": "skipped", "reason": "posizione aperta"})
            continue
        res = refresh_classic_targets(pid)
        if res.get("reason") in ("non classico", "posizione aperta"):
            skipped += 1
            details.append({**d, "outcome": "skipped", "reason": res.get("reason")})
            continue
        if res.get("calc"):
            d["calc"] = res["calc"]
        if res.get("ok"):
            refreshed += 1
            d["source"] = res.get("source")
        elif res.get("waiting"):
            waiting += 1
            d["reason"] = res.get("reason")
        else:
            failed += 1
            d["reason"] = res.get("reason")
        # mercato: ribasso (retarget/Bloccata) e rialzo (nuovi target gia' fatti / Bloccata), senza secondo Futbin
        if S.rule(pid)["enabled"]:
            monitor_targets(pid, notify=False, _skip_percentile=True)
        after, ts = S.rule(pid), S.target_state(pid) or {}
        lp = S.steady_price(pid)
        d.update(buy=after["max_buy"], sell=after["sell_price"], market=lp["price"] if lp else None,
                 market_ts=lp["ts"] if lp else None, note=ts.get("note"))
        d.update(old_profit=net_after_tax(d["old_sell"]) - d["old_buy"] if d["old_sell"] else None,
                 profit=net_after_tax(d["sell"]) - d["buy"] if d["sell"] else None)
        if res.get("ok") and (res["buy"], res["sell"]) != (d["buy"], d["sell"]):
            # il controllo mercato ha corretto i target dei percentili (ribasso: auto_retarget)
            d["market_adjusted"] = {"buy": res["buy"], "sell": res["sell"]}
        # credito di adesso, meno quanto tengono gia' le carte prima in lista
        allocated = settle_list_credit(pid, allocated, st)
        after, ts = S.rule(pid), S.target_state(pid) or {}
        if ts.get("note"):
            d["note"] = ts.get("note")
        d["buy"], d["sell"] = after["max_buy"], after["sell_price"]
        if not after["enabled"]:
            d.update(outcome="blocked", reason=ts.get("note") or d.get("reason") or "fermata dal controllo")
        elif res.get("waiting"):
            d.update(outcome="waiting", reason=ts.get("note") or d.get("reason"))
        elif res.get("ok"):
            d["outcome"] = "changed" if (d["buy"], d["sell"]) != (d["old_buy"], d["old_sell"]) else "same"
        else:
            d["outcome"] = "failed"
        details.append(d)
    removed = prune_blocked(fetcher, last=fetched)
    unblocked = sum(d.get("outcome") == "unblocked" for d in details)
    kept = sum(d.get("outcome") == "still_blocked" for d in details)
    S.log(f"↻ Rivalida watchlist: {refreshed} ok, {waiting} in attesa stabilità, "
          f"{failed} fallite, {skipped} saltate; Bloccate tornate in Attiva: {unblocked}, rimaste: {kept}, "
          f"rimosse: {len(removed)}" + (f" ({', '.join(removed)})" if removed else ""))
    # nel resoconto prima le carte che cambiano qualcosa, le invariate in fondo
    rank = {"changed": 0, "unblocked": 1, "blocked": 2, "waiting": 3, "failed": 4, "skipped": 5,
            "still_blocked": 6, "same": 7}
    details.sort(key=lambda x: rank.get(x.get("outcome"), 4))
    S.bump()
    return {"ok": True, "refreshed": refreshed, "waiting": waiting, "failed": failed,
            "skipped": skipped, "removed": removed, "unblocked": unblocked, "still_blocked": kept,
            "details": details}


def blocked_prune_loop():
    """Pulizia di Bloccata ogni 10 minuti (la prima poco dopo l'avvio)."""
    fetcher = futbin_scan.Fetcher(delay=3, retries=2)
    last = {}
    while True:
        time.sleep(600)
        try:
            prune_blocked(fetcher, last)
        except Exception as e:
            print("blocked_prune_loop:", e, flush=True)


def follow_scan_result(futbin_id, search_id=SEARCH_GENERAL):
    """Mette in watchlist una carta trovata da una ricerca, con la regola gia' compilata."""
    run = S.run_state(search_id)
    r = next((x for x in run["results"] if x["futbin_id"] == futbin_id), None)
    if not r:
        return {"ok": False, "error": "risultato non trovato: rifai la ricerca"}
    min_profit = run["min_profit"] or S.settings()["min_trade_profit"]
    if r.get("profit") and r["profit"] > 0:
        # una carta seguita a mano puo' rendere meno del minimo: con quello monitor_targets abbasserebbe subito il max acquisto
        # di tutta la differenza, rendendolo irraggiungibile
        min_profit = min(min_profit, int(r["profit"]))
    if not r.get("ea_id"):
        r.update(futbin_scan.player_details(futbin_scan.Fetcher(delay=0), r, "ps"))
    if not r.get("ea_id"):
        return {"ok": False, "error": "ID EA della carta non trovato su Futbin"}
    pid = int(r["ea_id"])
    known = S.q("SELECT name, rating FROM playerdb WHERE id=?", (pid,), one=True)
    name = (known or {}).get("name") or r["name"]
    rating = (known or {}).get("rating") or r.get("rating")
    when = ""
    if r.get("cheapest_hour") is not None:
        when = f" · Futbin compra {r['cheapest_hour']:02d}:00 ({r.get('cheapest_day', '')})"
    if r.get("personal_cheapest_hour") is not None:
        when += (f" · carta compra {r['personal_cheapest_hour']:02d}:00"
                 f" ({r.get('personal_cheapest_day', '')})")
    src = f"Futbin #{r['futbin_id']}" if r["futbin_id"] > 0 else "EasySBC/fut.gg"
    notes = f"{src} {r['revision']}{when}"
    S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at, notes) VALUES(?,?,?,?,?)",
        (pid, name, rating, time.time(), notes))
    S.x("UPDATE players SET notes=? WHERE id=?", (notes, pid))
    prev = S.rule(pid)
    mode = {}
    if prev.get("cycle") == 1:  # carta seguita col ciclo: la ricerca la riporta al classico, con la sua simulazione
        mode = {"cycle": 0, "simulate": AUTO_INHERIT}
        S.log(f"{name}: era nel ciclo settimanale, ora segue la regola classica della ricerca")
    S.save_rule({**prev, **mode, "enabled": 1, "dip": 0, "max_buy": r["buy_target"], "sell_price": r["sell_target"],
                 "min_profit": min_profit, "max_holding": 1, "list_duration": 3600})
    hub, personal = timing_from_scan_row(r)
    if hub or personal:
        S.save_timing(pid, hub=hub or None, personal=personal or None)
    r["followed"] = True
    prefetch_card(pid)
    # Segui = rivalidazione percentili appena fatta: il piano e' fresco
    st = S.settings()
    entry = entry_metrics_from_details(r, st)
    entry_ok, entry_reason, entry = market_entry_guard(pid, S.rule(pid), entry, st)
    _stamp_target_refresh(pid, entry_ok, note=("segui ricerca; " + entry_reason), entry=entry,
                          status="ok" if entry_ok else "waiting_market",
                          max_buy=r["buy_target"], sell=r["sell_target"])
    monitor_targets(pid, notify=False)
    # solo registro: aggiungere un giocatore non deve generare notifiche (APK, Telegram)
    S.log(f"Segui {name} ({pid}): compra <= {r['buy_target']}, vendi {r['sell_target']}, profitto ~{r['profit']}"
          + ("" if known else " — ID non ancora nel database della Web App, controlla che sia la carta giusta"))
    return {"ok": True, "player_id": pid, "verified": bool(known)}


AUTO_FOLLOW_MAX = 10   # come la short list della dashboard


def _skip_auto_card(r):
    """Olografica, o grafico giornaliero più corto di un giorno: non si compra da sola."""
    if futbin_scan.is_holographic(r.get("revision")):
        return "olografica"
    if not futbin_scan.has_daily_history(r.get("daily_span_h")):
        return "senza storico giornaliero"
    return ""


def auto_follow(results):
    """Ricerca occasioni con "Inserimento automatico": segue da sola le carte nei parametri della short list
    (i primi della classifica), con la stessa regola del pulsante Segui.
    Salta le olografiche e le carte senza un giorno di grafico: una speciale appena uscita non è un mercato."""
    added = []
    skipped = []
    for r in results[:AUTO_FOLLOW_MAX]:
        if not r["ok"] or r["followed"]:
            continue
        why = _skip_auto_card(r)
        if why:
            skipped.append(f"{r.get('name') or '?'} ({why})")
            continue
        try:
            res = follow_scan_result(r["futbin_id"])
        except Exception as e:  # una carta che non va non ferma le altre
            res = {"ok": False, "error": str(e)}
        if res["ok"]:
            added.append(r.get("name") or "?")
        else:
            print("inserimento automatico:", r.get("name"), res.get("error"), flush=True)
    if skipped:
        S.log("Non seguite in automatico: " + ", ".join(skipped))
    if added:
        S.log(f"Inserite in watchlist in automatico: {', '.join(added)}")
    return added


RIMBALZO_MARK = "rimbalzo"


def _stamp_dip_anchor(pid, median, row=None):
    prev = S.target_state(pid) or {}
    prev["anchor_scan"] = median
    prev["dip"] = True
    if row:
        prev["entry"] = entry_metrics_from_details(row)
    prev.setdefault("checked", time.time())
    S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)",
        (int(pid), json.dumps(prev), time.time()))


def _dip_ea_id(r):
    """ID EA della carta. Le righe scartate dal filtro classico non ce l'hanno: la pagina Futbin si legge solo
    per chi è già in fascia, non per tutta la ricerca."""
    if r.get("ea_id") and r.get("daily_span_h") is not None:
        return int(r["ea_id"])
    if not (r.get("futbin_id") or 0) > 0:
        return int(r["ea_id"]) if r.get("ea_id") else None
    try:
        det = futbin_scan.player_details(futbin_scan.Fetcher(delay=1, retries=2), r, "ps")
    except Exception as e:
        print("rimbalzo, ID EA:", r.get("name"), e, flush=True)
        return int(r["ea_id"]) if r.get("ea_id") else None
    if det.get("daily_span_h") is not None:
        r["daily_span_h"] = det["daily_span_h"]
    if det.get("revision"):
        r["revision"] = det["revision"]
    if det.get("trend_7d_pct") is not None:
        r["trend_7d_pct"] = det["trend_7d_pct"]
    if not r.get("ea_id"):
        if not det.get("ea_id"):
            return None
        r["ea_id"] = int(det["ea_id"])
    return int(r["ea_id"])


def auto_follow_dip(results):
    """A ogni ricerca generale gli slot del rimbalzo sono le carte già nel prezzo (o nel 3% sopra),
    anche se il filtro classico le ha scartate. Chi è uscito dalla fascia e non ha una posizione lascia il posto."""
    st = S.settings()
    if not st["dip_enabled"]:
        return []
    if not results:
        return []  # una ricerca vuota non dice che le carte hanno lasciato la fascia
    available = S.budget().get("available")
    if available is None:
        return []  # senza crediti noti non si ricalcolano gli slot
    budget = available + dip_tied_coins()
    if budget <= 0:
        return []  # Web App a zero, e nessuna posizione che tenga fermi i crediti
    ranked = []
    for r in results:
        plan = futbin_scan.dip_plan(
            r.get("sold_median"), r.get("list_price"), r.get("sales_per_hour"), r.get("trend_7d_pct"),
            dip_pct=st["dip_pct"], min_profit=st["dip_min_profit"], min_sph=st["dip_min_sph"],
            max_drop=st["dip_max_drop_pct"])
        if not plan["ok"] or not r.get("list_price"):
            continue
        if st["stop_loss_enabled"] and st["stop_loss_pct"] > 0:
            capped = max_buy_covering_stop(plan["sell"], st["stop_loss_pct"], st["dip_min_profit"], plan["buy"])
            if capped <= 0:
                continue
            plan = {**plan, "buy": capped, "profit": net_after_tax(plan["sell"]) - capped}
        if plan["buy"] > budget:
            continue
        if r["list_price"] > plan["buy"] * (1 + st["dip_near_pct"] / 100):
            continue
        gap = (r["list_price"] - plan["buy"]) / plan["buy"] if plan["buy"] else 999
        ranked.append((gap, -(r.get("sales_per_hour") or 0), int(r.get("futbin_id") or 0), r, plan))
    ranked.sort()
    desired = []
    seen = set()
    lookups = 0
    failed_fids = set()
    for _, _, _, r, plan in ranked:
        if len(desired) >= int(st["dip_slots"]):
            break
        if futbin_scan.is_holographic(r.get("revision")):
            continue
        if (not r.get("ea_id") or r.get("daily_span_h") is None) and (r.get("futbin_id") or 0) > 0:
            fid = int(r.get("futbin_id") or 0)
            if lookups >= int(st["dip_slots"]) * 2:
                if fid:
                    failed_fids.add(fid)
                continue
            lookups += 1
        pid = _dip_ea_id(r)
        if not pid or pid in seen:
            fid = int(r.get("futbin_id") or 0)
            if fid and not r.get("ea_id"):
                failed_fids.add(fid)
            continue
        if futbin_scan.is_holographic(r.get("revision")):
            continue
        if not futbin_scan.has_daily_history(r.get("daily_span_h")):
            continue
        if r.get("trend_7d_pct") is not None and float(r["trend_7d_pct"]) < -st["dip_max_drop_pct"]:
            continue
        row = S.q("SELECT notes FROM players WHERE id=?", (pid,), one=True)
        if row and RIMBALZO_MARK not in (row["notes"] or ""):
            continue  # classico, ciclo o carta messa a mano: non si converte
        if row and S.is_cycle(S.rule(pid)):
            continue
        seen.add(pid)
        desired.append((pid, r, plan))
    desired_ids = {pid for pid, _, _ in desired}
    removed = []
    for p in S.q("SELECT id, notes, name FROM players"):
        if RIMBALZO_MARK not in (p["notes"] or ""):
            continue
        if not S.is_dip(S.rule(p["id"])):
            continue
        if p["id"] in desired_ids or dip_position_open(p["id"]):
            continue
        m = re.search(r"Futbin\s*#\s*(\d+)", p["notes"] or "")
        if m and int(m.group(1)) in failed_fids:
            continue  # la pagina Futbin non ha dato l'ID: non è una carta uscita dalla fascia
        S.x("DELETE FROM rules WHERE player_id=?", (p["id"],))
        S.x("DELETE FROM targets WHERE player_id=?", (p["id"],))
        S.x("DELETE FROM players WHERE id=?", (p["id"],))
        removed.append(p["name"] or str(p["id"]))
    added = []
    for pid, r, plan in desired:
        row = S.q("SELECT id FROM players WHERE id=?", (pid,), one=True)
        rule = S.rule(pid)
        if row and S.is_dip(rule):
            if not dip_position_open(pid):
                S.save_rule({**rule, "dip": 1, "enabled": 1, "cycle": 0, "keep": 0,
                             "max_buy": plan["buy"], "sell_price": plan["sell"],
                             "min_profit": st["dip_min_profit"], "max_holding": 1})
                _stamp_dip_anchor(pid, r.get("sold_median"), r)
            r["followed"] = True
            continue
        name = r.get("name") or f"Giocatore {pid}"
        notes = f"Futbin #{r.get('futbin_id') or ''} {r.get('revision') or ''} · {RIMBALZO_MARK}".strip()
        S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at, notes) VALUES(?,?,?,?,?)",
            (pid, name, r.get("rating"), time.time(), notes))
        S.x("UPDATE players SET notes=? WHERE id=?", (notes, pid))
        S.save_rule({**S.rule(pid), "player_id": pid, "enabled": 1, "dip": 1, "cycle": 0, "keep": 0,
                     "simulate": AUTO_INHERIT, "max_buy": plan["buy"], "sell_price": plan["sell"],
                     "min_profit": st["dip_min_profit"], "max_holding": 1, "list_duration": 3600})
        _stamp_dip_anchor(pid, r.get("sold_median"), r)
        monitor_targets(pid, notify=False)
        r["followed"] = True
        added.append(name)
        S.log(f"Rimbalzo {name} ({pid}): compra ≤ {plan['buy']}, vendi {plan['sell']}, profitto ~{plan['profit']}")
    if removed:
        S.log("Rimbalzo, fuori fascia: " + ", ".join(removed))
    if added:
        S.log("Rimbalzo, in watchlist: " + ", ".join(added))
    S.bump()
    return added


def scan_result_ea_id(futbin_id, search_id=SEARCH_GENERAL):
    """ID EA di un risultato di ricerca, per aprirne la scheda anche se e' fuori parametri (non ha i dettagli)."""
    r = next((x for x in S.run_state(search_id)["results"] if x["futbin_id"] == futbin_id), None)
    if not r:
        return {"ok": False, "error": "risultato non trovato: rifai la ricerca"}
    if not r.get("ea_id"):
        r.update(futbin_scan.player_details(futbin_scan.Fetcher(delay=0), r, "ps"))
    if not r.get("ea_id"):
        return {"ok": False, "error": "ID EA della carta non trovato su Futbin"}
    return {"ok": True, "ea_id": int(r["ea_id"])}


CARD_LOCK = threading.Lock()


def card_image_path(pid):
    return os.path.join(CARD_DIR, f"{int(pid)}.png")


def _watch_card_ea_id(pid):
    """Giocatore seguito con l'ID del giocatore (carte base prese da Futbin, es. 264652) invece dell'ID
    della carta: l'ID carta di fut.gg cercato per nome, overall e versione. None se non serve o non c'e'."""
    row = S.q("SELECT name, rating, notes FROM players WHERE id=?", (pid,), one=True)
    if not row or not row["name"]:
        return None
    rev = re.search(r"Futbin #\d+ (\S+)", row["notes"] or "")
    alt = futbin_scan.card_ea_id(pid, row["name"], row["rating"], rev.group(1) if rev else "")
    return alt if alt and alt != pid else None


def fix_watch_ea_ids():
    """Giocatori seguiti con l'ID del giocatore invece di quello della carta (carte base aggiunte da Futbin
    fino alla 1.9.68, es. Barcola 264652 invece di 50596300): la Web App non trovava inserzioni e fut.gg/EasySBC
    non davano prezzi. Si spostano sull'ID carta con regola, target e trailing; con compravendite gia' fatte
    sotto il vecchio ID solo un avviso (lo storico non si sposta)."""
    for p in S.players():
        pid = p["id"]
        try:
            alt = _watch_card_ea_id(pid)
        except Exception as e:
            print("ID carta watchlist", pid, e, flush=True)
            continue
        if not alt:
            continue
        name = p["name"] or str(pid)
        if S.q("SELECT 1 FROM players WHERE id=?", (alt,), one=True) or \
                S.q("SELECT 1 FROM trades WHERE player_id=? UNION SELECT 1 FROM sim_trades WHERE player_id=? "
                    "UNION SELECT 1 FROM proposals WHERE player_id=? AND status IN ('pending','approved','executing')",
                    (pid, pid, pid), one=True):
            S.log(f"⚠ {name} ({pid}) è seguito con l'ID del giocatore: la carta è {alt}. Toglilo e "
                  f"riaggiungilo con {alt}, altrimenti la Web App non lo trova", "warn", key=f"wrong_id:{pid}")
            continue
        for t in ("rules", "targets", "buy_trail", "timing"):
            S.x(f"DELETE FROM {t} WHERE player_id=?", (alt,))
        S.x("INSERT INTO players(id, name, rating, added_at, notes, futbin_id) "
            "SELECT ?, name, rating, added_at, notes, futbin_id FROM players WHERE id=?", (alt, pid))
        for t in ("rules", "targets", "buy_trail", "timing", "prices", "proposals"):
            S.x(f"UPDATE {t} SET player_id=? WHERE player_id=?", (alt, pid))
        S.x("DELETE FROM players WHERE id=?", (pid,))
        S.x("DELETE FROM cards WHERE id=?", (pid,))
        for s in S.searches():
            pl = s.get("player") or {}
            if pl.get("ea_id") == pid:
                S.x("UPDATE searches SET player=? WHERE id=?",
                    (json.dumps({**pl, "ea_id": alt, "image": f"/api/card/{alt}/image"}), s["id"]))
        S.site.pop(pid, None)
        S.site_warn.pop(pid, None)
        S.log(f"🔧 {name}: era seguito con l'ID del giocatore {pid}, spostato sull'ID della carta {alt} "
              f"(la Web App non trovava inserzioni)", "warn")
        prefetch_card(alt)
        S.bump()


def cached_card_versions():
    """Tipo di carta delle schede gia' in cache, per id: la watchlist dell'APK lo mostra accanto al nome."""
    rows = S.q("SELECT c.id, json_extract(c.data, '$.version') v FROM cards c JOIN players p ON p.id=c.id")
    return {r["id"]: str(r["v"]) for r in rows if r["v"]}


def get_card(pid, refresh=False):
    """Scheda del giocatore (carta, caratteristiche, playstyle): dalla cache, altrimenti da fut.gg."""
    pid = int(pid)
    with CARD_LOCK:  # niente download doppi se dashboard e APK la chiedono insieme
        row = S.q("SELECT ts, data FROM cards WHERE id=?", (pid,), one=True)
        if row and not refresh and time.time() - row["ts"] < CARD_TTL:
            return json.loads(row["data"])
        try:
            card = player_card.fetch(pid)
        except RuntimeError:
            alt = _watch_card_ea_id(pid)
            try:
                if not alt:
                    raise
                card = player_card.fetch(alt)
            except RuntimeError:
                if row:  # meglio una scheda vecchia di nessuna scheda
                    return json.loads(row["data"])
                raise
        card["image"] = None
        if card.get("image_url"):
            try:
                img = player_card.download(card["image_url"])
                os.makedirs(CARD_DIR, exist_ok=True)
                with open(card_image_path(pid), "wb") as f:
                    f.write(img)
                card["image"] = f"/api/card/{pid}/image"
            except OSError as e:
                print(time.strftime("%H:%M:%S"), "WARN", f"immagine carta {pid} non scaricata: {e}", flush=True)
        card["fetched"] = time.time()
        S.x("INSERT OR REPLACE INTO cards(id, ts, data) VALUES(?,?,?)", (pid, card["fetched"], json.dumps(card)))
        return card


def prefetch_card(pid):
    """Scarica in background la scheda di un giocatore appena seguito."""
    def run():
        try:
            get_card(pid)
        except Exception as e:  # la scheda e' un extra: un errore qui non deve fare danni
            print(time.strftime("%H:%M:%S"), "WARN", f"scheda {pid} non scaricata: {e}", flush=True)
    threading.Thread(target=run, daemon=True).start()


def decide(prop_id, action, sell_price=None):
    """Approva o ignora una proposta (dashboard, APK, Telegram). Ritorna (codice HTTP, risposta)."""
    prop = S.proposal(prop_id)
    if not prop:
        return 404, {"ok": False, "error": "proposta inesistente"}
    if prop["status"] != "pending" or prop["expires"] < time.time():
        return 409, {"ok": False, "error": f"proposta non piu' valida ({prop['status']})"}
    if action == "approve" and not S.settings()["trading_enabled"]:
        return 409, {"ok": False, "error": "compravendita fermata: riavviala in Stato"}
    if action == "approve":
        extra = {}
        if prop["kind"] == "sell" and sell_price:
            sp = round_price(int(sell_price))
            extra = {"sell_price": sp, "expected_profit": net_after_tax(sp) - (prop["price"] or 0)}
        S.set_status(prop["id"], "approved", "approvata", **extra)
        S.log(f"Proposta #{prop['id']} ({prop['kind']} {prop.get('name')}) approvata")
    else:
        S.set_status(prop["id"], "rejected", "rifiutata")
    return 200, {"ok": True}


def telegram_decide(prop_id, action):
    _, res = decide(prop_id, action)
    if not res["ok"]:
        return False, res["error"]
    return True, "Approvata: in esecuzione nella Web App" if action == "approve" else "Ignorata"


def telegram_status():
    sc = {**S.script, "online": time.time() - S.script["last_seen"] < 45}
    sm = profit_summary()
    st = S.settings()
    pending = S.q("SELECT COUNT(*) c FROM proposals WHERE status='pending' AND expires>?", (time.time(),), one=True)["c"]
    lines = [("🟢 Web App collegata" if sc["online"] else "🔴 Web App non collegata")
             + f" · crediti {tg._coins(sc.get('coins'))}",
             f"Ricerche Web App {'attive' if st['monitor_enabled'] else 'spente'} · {pending} proposte in attesa",
             "Compravendita " + ("attiva" if st["trading_enabled"] else "⏹ FERMATA (niente acquisti né vendite)"),
             f"Auto compra {'sì' if st['auto_buy'] else 'no'} · auto vendi {'sì' if st['auto_sell'] else 'no'}"
             " (regole dei singoli giocatori a parte)",
             "Orario auto: " + (
                 "nessuno (sempre)" if not st["auto_timing_hub"] and not st["auto_timing_personal"]
                 else " · ".join(x for x, on in (("Futbin", st["auto_timing_hub"]),
                                                 ("carta", st["auto_timing_personal"])) if on)),
             f"Acquisti {sm['bought_n']} · vendite {sm['sold_n']} (netto {tg._coins(sm['sold_net'])})"]
    if sc.get("paused_reason"):
        lines.append(f"⏸ IN PAUSA: {tg._esc(sc['paused_reason'])}")
    return "\n".join(lines)


def profit_summary():
    rows = S.q("SELECT kind, COUNT(*) n, COALESCE(SUM(price),0) s FROM trades GROUP BY kind")
    by = {r["kind"]: r for r in rows}
    bought = by.get("buy", {}).get("s", 0)
    sold = by.get("sold", {}).get("s", 0)
    return {
        "bought_n": by.get("buy", {}).get("n", 0), "bought_coins": bought,
        "sold_n": by.get("sold", {}).get("n", 0), "sold_net": net_after_tax(sold),
        "spent_today": S.spent_today(),
    }


def sales_pnl():
    """Saldo delle vendite concluse (incasso netto tassa EA meno il costo d'acquisto) per periodo:
    today = da mezzanotte locale, week = ultimi 7 giorni, d30 = ultimi 30 giorni, all = tutto.
    Le carte vendute senza un acquisto registrato qui non hanno costo noto: restano fuori dal saldo."""
    rows = S.q("SELECT s.ts, s.price, (SELECT b.price FROM trades b WHERE b.kind IN ('buy','keep','own') AND b.price>0"
               " AND b.item_id=s.item_id AND b.item_id!='' ORDER BY b.ts DESC LIMIT 1) cost FROM trades s WHERE s.kind='sold'")
    now = time.time()
    t = time.localtime(now)
    today = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    out = {}
    for key, since in (("today", today), ("week", now - 7 * 86400), ("d30", now - 30 * 86400), ("all", 0)):
        r = {"n": 0, "revenue": 0, "cost": 0, "profit": 0, "wins": 0, "losses": 0,
             "unmatched_n": 0, "unmatched_revenue": 0}
        for s in rows:
            if s["ts"] < since:
                continue
            net = net_after_tax(s["price"] or 0)
            if s["cost"] is None:
                r["unmatched_n"] += 1
                r["unmatched_revenue"] += net
                continue
            p = net - s["cost"]
            r["n"] += 1
            r["revenue"] += net
            r["cost"] += s["cost"]
            r["profit"] += p
            r["wins" if p >= 0 else "losses"] += 1
        out[key] = r
    # "month" restava salvato in app/dashboard vecchie: stesso conteggio di today
    out["month"] = out["today"]
    out.update(card_positions())
    return out


def bought_cards(own=False, keep=False):
    """Carte comprate da qui, una per acquisto (piu' recenti prima): in club (non ancora messa in vendita),
    in vendita (profitto atteso al prezzo di vendita, netto tassa EA) o venduta (profitto realizzato).
    own: anche le carte della rosa in solo vendita (costo sconosciuto, nessun profitto).
    keep: anche gli acquisti da tenere (Ricerca manuale, Solo acquisto, Acquista ora), compresi quelli poi
    passati a Solo vendita (diventano "own" ma col prezzo pagato)."""
    # giocatore tolto dalla watchlist: nome dal DB giocatori (ID base = ID carta & 0xFFFFFF), senza
    # valutazione perche' quella del DB e' della carta base
    rows = S.q("SELECT b.ts, b.kind, b.price cost, b.item_id, b.player_id, COALESCE(p.name, d.name) name, p.rating,"
               " (SELECT l.price FROM trades l WHERE l.kind='list' AND l.item_id=b.item_id AND b.item_id!=''"
               "  ORDER BY l.ts DESC LIMIT 1) listed,"
               " (SELECT s.price FROM trades s WHERE s.kind='sold' AND s.item_id=b.item_id AND b.item_id!=''"
               "  ORDER BY s.ts DESC LIMIT 1) sold,"
               " (SELECT s.ts FROM trades s WHERE s.kind='sold' AND s.item_id=b.item_id AND b.item_id!=''"
               "  ORDER BY s.ts DESC LIMIT 1) sold_ts"
               " FROM trades b LEFT JOIN players p ON p.id=b.player_id"
               " LEFT JOIN playerdb d ON d.id=(b.player_id & 16777215)"
               " WHERE b.kind IN (?,?,?) OR (? AND b.kind='own' AND b.price>0) ORDER BY b.ts DESC",
               ("buy", "own" if own else "buy", "keep" if keep else "buy", int(keep)))
    cards = []
    for r in rows:
        cost = r["cost"] or 0
        c = {"player_id": r["player_id"], "name": r["name"] or "?", "rating": r["rating"], "buy_ts": r["ts"],
             "buy_price": cost, "sell_price": r["sold"] or r["listed"], "sold_ts": r["sold_ts"],
             "own": r["kind"] == "own", "keep": r["kind"] == "keep" or (r["kind"] == "own" and cost > 0), "item_id": r["item_id"],
             "expires": S.listing_exp.get(r["item_id"]) if r["listed"] is not None and r["sold"] is None else None}
        if r["sold"] is not None:
            # carta della rosa senza costo: nessun profitto (una "da tenere" poi venduta ha il prezzo pagato)
            c["status"], c["profit"] = "sold", None if not cost else net_after_tax(r["sold"]) - cost
        elif r["listed"] is not None:
            c["status"], c["profit"] = "listed", None if not cost else net_after_tax(r["listed"]) - cost
        else:
            c["status"], c["profit"] = "held", None

        cards.append(c)
    # vendite appena concluse in cima (non solo acquisti recenti): altrimenti sembra che lo Storico non si aggiorni
    cards.sort(key=lambda c: -(c["sold_ts"] if c["status"] == "sold" and c.get("sold_ts") else c["buy_ts"] or 0))
    return cards


def card_positions(limit=30):
    """Ultime carte comprate da qui (anche quelle da tenere), con i totali di quelle ancora aperte
    (il saldo conta solo le vendute)."""
    cards = bought_cards(keep=True)
    opened = {"n": 0, "listed_n": 0, "cost": 0, "expected_profit": 0}
    for c in cards:
        if c["status"] == "sold":
            continue
        opened["n"] += 1
        opened["cost"] += c["buy_price"]
        if c["status"] == "listed":
            opened["listed_n"] += 1
            opened["expected_profit"] += c["profit"] or 0
    return {"cards": cards[:limit], "open": opened}


def price_series(pid, t_from, t_to):
    rows = S.q("SELECT ts, price, listings FROM prices WHERE player_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
               (pid, t_from, t_to))
    stats = None
    if rows:
        ps = [r["price"] for r in rows]
        first, last = ps[0], ps[-1]
        avg = sum(ps) / len(ps)
        var = sum((p - avg) ** 2 for p in ps) / len(ps)
        stats = {"count": len(ps), "min": min(ps), "max": max(ps), "avg": round(avg), "first": first,
                 "last": last, "change_pct": round((last - first) / first * 100, 2) if first else None,
                 "volatility_pct": round((var ** 0.5) / avg * 100, 2) if avg else None}
    if len(rows) > 600:  # sottocampionamento per il grafico
        k = len(rows) / 600
        rows = [rows[int(i * k)] for i in range(600)] + [rows[-1]]
    return {"points": rows, "stats": stats}


_week_cache = {}  # futbin_id -> (ts, payload)
_WEEK_TTL = 300


class _MemoFetcher(futbin_scan.Fetcher):
    """Fetcher che scarica una sola volta ogni pagina: grafico, ID EA e vendite stanno sulle stesse pagine."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.pages = {}

    def get(self, path):
        if path not in self.pages:
            self.pages[path] = super().get(path)
        return self.pages[path]


# PlayStyle fut.gg -> nome Futbin (filtri ricerca), dove differiscono
_PS_FUTBIN = {"Long Ball": "Long Ball Pass", "Low Driven": "Low Driven Shot"}


_VAL_MIN_SALES = 20  # sotto: vendite Futbin "poche", si prova fut.gg e poi la Web App


def _week_sales(f, card, ea_id):
    """Vendite per la valutazione: Futbin; se poche, aste completate fut.gg; se ancora poche,
    prezzi registrati dalla Web App (watchlist). Ritorna (vendite [(datetime, prezzo)], fonte)."""
    tried = []
    try:
        tried.append((futbin_scan.sales(f, card, "ps"), "vendite Futbin"))
    except RuntimeError:
        pass
    if ea_id and (not tried or len(tried[-1][0]) < _VAL_MIN_SALES):
        try:
            d = futgg_prices.fetch_detail(ea_id)
            sold = []
            for row in d.get("completedAuctions") or []:
                ts = futgg_prices._parse_ts(row.get("soldDate"))
                if ts and row.get("soldPrice"):
                    sold.append((datetime.fromtimestamp(ts), int(row["soldPrice"])))
            tried.append((sold, "vendite fut.gg"))
        except RuntimeError:
            pass
    if ea_id and max((len(s) for s, _ in tried), default=0) < _VAL_MIN_SALES:
        rows = S.q("SELECT ts, price FROM prices WHERE player_id=? AND ts>=? ORDER BY ts",
                   (int(ea_id), time.time() - 7 * 86400))
        tried.append(([(datetime.fromtimestamp(r["ts"]), r["price"]) for r in rows if r["price"]],
                      "prezzi Web App"))
    for sold, source in tried:  # la prima fonte con abbastanza vendite, altrimenti la piu' ricca
        if len(sold) >= _VAL_MIN_SALES:
            return sold, source
    return max(tried, key=lambda t: len(t[0]), default=([], ""))


def _keep_valuation(sold, source, points, current):
    """Prezzo per comprare il giocatore e tenerlo in squadra (nessuna rivendita): fascia bassa delle vendite
    della settimana e prezzo atteso tra qualche giorno (calo di base, calendario WL, trend del grafico).
    Da' anche il prezzo da cui partire con "Solo acquisto" (trailing al ribasso). None senza dati."""
    week = time.time() - 7 * 86400
    prices = sorted(p for t, p in sold if p and t.timestamp() >= week) or sorted(p for t, p in sold if p)
    if len(prices) < 5:  # poche vendite: si usano i punti del grafico
        prices, source = sorted(p for _, p in points if p), "grafico prezzi"
    if len(prices) < 3 or not current:
        return None
    pick = lambda q: prices[min(len(prices) - 1, int(q * (len(prices) - 1)))]
    st = S.settings()
    now = time.time()
    measured = market_drift.trend_pct_day(points)
    pct = market_drift.expected_pct_day(measured, st["price_drift_pct_day"], now, st["wl_calendar"])
    hours = KEEP_WAIT_H
    expected = round_price(market_drift.project(current, pct, hours))
    fair, good, floor = round_price(pick(.5)), round_price(pick(.25)), round_price(pick(.1))
    # prezzo piu' conveniente realistico: 10% piu' basso delle vendite; se il calo atteso porta sotto,
    # il prezzo atteso, mai sotto il minimo della settimana
    best = max(round_price(prices[0]), min(floor, expected))
    share = sum(1 for p in prices if p <= best) / len(prices)
    start = best  # prezzo proposto per Solo acquisto
    if current <= best:
        advice, ok = "✅ Compra ora: il prezzo è al livello più conveniente della settimana", True
    elif expected < current * 0.97:  # il calo atteso pesa piu' della fascia bassa: comprando ora si paga di piu'
        advice, ok = (f"⏳ Prezzo in calo: tra {hours // 24} giorni circa {coins(expected)}, "
                      f"aspetta e compra a ≤ {coins(best)}"), False
    elif current <= good:
        advice, ok = f"✅ Buon momento: prezzo nella fascia bassa (il più conveniente è {coins(best)})", True
    else:
        advice, ok = f"Aspetta: compra a ≤ {coins(good)}, meglio a {coins(best)}", False
    return {"current": current, "fair": fair, "good": good, "floor": floor, "best": best,
            "best_share_pct": round(share * 100), "week_min": prices[0], "start": start, "expected": expected,
            "hours": hours, "pct_day": pct, "samples": len(prices), "source": source, "advice": advice, "ok": ok}


KEEP_WAIT_H = 72  # valutazione "da tenere": prezzo atteso tra 3 giorni


def _sell_valuation(sold, source, points, current, val):
    """Prezzo minimo per vendere una carta della rosa (solo vendita), con la stessa analisi della compravendita:
    rivendita stimata dai percentili delle vendite corretta del calo atteso (sell_target), quante vendite della
    settimana sono avvenute a quel prezzo o sopra e quante all'ora, prezzo atteso tra qualche giorno.
    Il minimo e' quello da cui parte la vendita al massimo (trailing). None senza dati."""
    week = time.time() - 7 * 86400
    prices = sorted(p for t, p in sold if p and t.timestamp() >= week) or sorted(p for t, p in sold if p)
    if len(prices) < 5:  # poche vendite: si usano i punti del grafico
        prices, source = sorted(p for _, p in points if p), "grafico prezzi"
    if len(prices) < 3 or not current:
        return None
    pick = lambda q: prices[min(len(prices) - 1, int(q * (len(prices) - 1)))]
    st = S.settings()
    measured = market_drift.trend_pct_day(points)
    pct = market_drift.expected_pct_day(measured, st["price_drift_pct_day"], time.time(), st["wl_calendar"])
    hours = KEEP_WAIT_H
    expected = round_price(market_drift.project(current, pct, hours))
    fair, high = round_price(pick(.5)), round_price(pick(st["scan_sell_pct"] / 100))
    start = round_price(val["sell_target"]) if val and val.get("sell_target") else high
    share = sum(1 for p in prices if p >= start) / len(prices)
    per_hour = round((val or {}).get("sales_per_hour", 0) * share, 1)
    trail = st["sell_trail_pct"]
    if current >= start:
        advice, ok = (f"✅ Vendi ora: il mercato ({coins(current)}) è sopra il minimo, segue il rialzo e vende "
                      f"quando scende del {trail:g}% dal massimo"), True
    elif expected < current * 0.97:
        advice, ok = (f"⏳ Prezzo in calo: tra {hours // 24} giorni circa {coins(expected)}. Il minimo "
                      f"{coins(start)} potrebbe non arrivare: valuta un minimo più basso"), False
    else:
        advice, ok = f"Aspetta: il mercato è a {coins(current)}, vende quando arriva a {coins(start)}", False
    return {"current": current, "fair": fair, "high": high, "start": start, "share_pct": round(share * 100),
            "per_hour": per_hour, "week_max": prices[-1], "expected": expected, "hours": hours, "pct_day": pct,
            "samples": len(prices), "source": source, "advice": advice, "ok": ok}



def coins(v):
    """Crediti con il punto delle migliaia, come nelle app (221.500)."""
    return f"{int(v):,}".replace(",", ".")


def _week_valuation(f, card, details, sales=None):
    """Prezzi di compravendita come nella ricerca occasioni: percentili delle vendite (Futbin,
    altrimenti fut.gg o Web App), rivendita corretta del calo atteso. None se le vendite sono poche."""
    sold, source = sales or _week_sales(f, card, details.get("ea_id"))
    st = S.settings()
    r = futbin_scan.analyse(sold, st["scan_buy_pct"] / 100, st["scan_sell_pct"] / 100)
    if not r:
        return None
    r["source"] = source
    r["trend_7d_pct"] = details.get("trend_7d_pct")
    futbin_scan.apply_drift(r, st["price_drift_pct_day"], calendar=st["wl_calendar"],
                            hold_hours=st["drift_hold_hours"])
    r["samples"] = len(sold)
    # acquisto massimo per non perderci rivendendo al prezzo stimato (tassa EA inclusa)
    r["break_even_buy"] = round_price(r["sell_target"] * (1 - futbin_scan.EA_TAX))
    if r["profit"] <= 0:
        # ai prezzi di mercato si perde: proponi l'acquisto che lascia il profitto minimo impostato,
        # e quante vendite recenti sono avvenute a quel prezzo (quanto e' realistico comprarlo)
        target = net_after_tax(r["sell_target"]) - st["min_trade_profit"]
        if target > 0:
            buy = round_price(target)
            share = sum(1 for _, p in sold if p <= buy) / len(sold)
            r.update(market_buy=r["buy_target"], market_profit=r["profit"], adjusted=True,
                     buy_target=buy, profit=net_after_tax(r["sell_target"]) - buy,
                     buy_share_pct=round(share * 100, 1),
                     buys_per_hour=round(r["sales_per_hour"] * share, 1))
            r["roi_pct"] = round(r["profit"] / buy * 100, 2)
        # a quel prezzo non si e' venduto nulla: nessuna compravendita realistica, non proporla
        r["no_trade"] = not r.get("buy_share_pct")
    # rispetto ai parametri dell'utente, come nella ricerca occasioni: profitto minimo e rendimento della fascia
    bands = scan_roi_bands(st)
    roi_min, where = futbin_scan.roi_band(r["buy_target"], bands)
    why = futbin_scan.out_of_params(r["profit"], r.get("roi_pct"), r["buy_target"], st["min_trade_profit"], bands)
    r.update(in_params=not why, params_note=why, min_profit=st["min_trade_profit"],
             required_profit=futbin_scan.required_profit(r["buy_target"], st["min_trade_profit"], bands),
             roi_min_pct=round(roi_min * 100, 2), roi_band=where,
             # app e dashboard vecchie leggono la fascia TOP/BASE
             tier="TOP" if not why else "", min_profit_base=st["min_trade_profit"],
             roi_base_pct=round(roi_min * 100, 2))
    return r


def _week_prefill(name, revision, rating, current, val, card):
    """Filtri della ricerca ricavati dal giocatore valutato (stesse chiavi di save_search)."""
    out = {"name": f"{name} {rating or ''}".strip()[:60]}
    if val and val.get("no_trade"):
        val = None  # niente target: fascia di prezzo attorno al prezzo attuale
    lo = [v for v in (current, val and val["buy_target"]) if v]
    hi = [v for v in (current, val and val["sell_target"]) if v]
    if lo and hi:  # la lista Futbin filtra sul prezzo attuale: fascia larga attorno a compra/vendi
        out["min_price"] = round_price(min(lo) * 0.9)
        out["max_price"] = round_price(max(hi) * 1.1)
    if rating:
        out["rating_min"] = out["rating_max"] = int(rating)
    if card:
        if card.get("position") in futbin_scan.POSITIONS:
            out["positions"] = [card["position"]]
        known = {n for g in futbin_scan.PLAYSTYLES.values() for n in g}
        for key, plus in (("playstyles", False), ("playstyles_plus", True)):
            names = [_PS_FUTBIN.get(p["name"], p["name"]) for p in card.get("playstyles") or []
                     if p.get("plus") == plus]
            names = [n for n in names if n in known]
            if names:
                out[key] = names
    if revision:
        versions = (filter_options() or {}).get("versions") or []
        rev = revision.strip().lower()
        if rev in ("normal", "rare", "non rare", "non-rare", "common") and rating:  # carta base: oro/argento/bronzo
            rev = "gold" if rating >= 75 else "silver" if rating >= 65 else "bronze"
        match = [v for v, label in versions if label.strip().lower() == rev or v.lower() == rev]
        if match:
            out["versions"] = match[:1]
    if val and val.get("profit", 0) > 0:
        out["min_profit"] = max(100, round_price(val["profit"] * 0.5))
    return out


_FB_PS_RE = re.compile(r'<a href="/\d+/playstyles/[^"]+" class="([^"]*playStyle-table-icon[^"]*)"'
                       r'.{0,1500}?max-width-100">([^<]+)<', re.S)
_FB_POS_RE = re.compile(r'class="playercard-\d+-position">([A-Z]{1,3})<')
_FB_IMG_RE = re.compile(r'og:image" content="([^"]+/img/players/p?\d+\.png[^"]*)"')


def _futbin_card(f, fcard, details, name=""):
    """Scheda ridotta (immagine giocatore e PlayStyle) dalla pagina Futbin: ripiego quando fut.gg
    ed EasySBC non rispondono al server. None se la pagina non si legge."""
    try:
        page = f.get(f"/{futbin_scan.VERSION}/player/{fcard['futbin_id']}/{futbin_scan.card_slug(fcard)}")
    except RuntimeError:
        return None
    ps = []
    for cls, n in _FB_PS_RE.findall(page):
        if "active" in cls.split():
            ps.append({"name": html_unescape(n.strip()), "plus": "psplus" in cls.split()})
    ps = [p for p in ps if p["plus"]] + [p for p in ps if not p["plus"]]
    ea_id = details.get("ea_id")
    image = None
    img = _FB_IMG_RE.search(page)
    if ea_id and img:
        path = card_image_path(ea_id)
        try:
            if not os.path.exists(path):
                data = player_card.download(html_unescape(img.group(1)))
                os.makedirs(CARD_DIR, exist_ok=True)
                with open(path, "wb") as fh:
                    fh.write(data)
            image = f"/api/card/{ea_id}/image"
        except OSError:
            pass
    pos = _FB_POS_RE.search(page)
    return {"id": ea_id, "name": name, "rating": details.get("rating"),
            "position": pos.group(1) if pos else None, "alt_positions": [], "version": None,
            "image": image, "playstyles": ps, "has_playstyles": True, "source": "Futbin"}


_SITE_NAMES = {"futbin": "Futbin", "futgg": "fut.gg", "easysbc": "EasySBC"}


def player_price_week(fid, slug="x", name="", revision=""):
    """Giocatore scelto nel campo nome della ricerca: andamento dell'ultima settimana (min/max),
    scheda (immagine e playstyle), prezzi di compravendita stimati e filtri da precompilare."""
    hit = _week_cache.get(fid)
    if hit and time.time() - hit[0] < _WEEK_TTL:
        return hit[1]
    f = _MemoFetcher(delay=0, retries=2)
    fcard = {"futbin_id": fid, "slug": slug or "x"}
    points, source = futbin_price_points(fcard, days=7, f=f)
    points = [p for p in points if p[1] > 0]
    try:
        details = futbin_scan.player_details(f, fcard, "ps")
    except RuntimeError:
        details = {}
    details["ea_id"] = futbin_scan.card_ea_id(details.get("ea_id"), name, details.get("rating"), revision)
    if len(points) < 2 and details["ea_id"]:  # Futbin senza grafico: storico fut.gg
        pts, src = futgg_price_points(details["ea_id"], days=7)
        pts = [p for p in pts if p[1] > 0]
        if len(pts) >= 2:
            points, source = pts, src
    if not points and details["ea_id"]:  # nessuno storico: almeno il prezzo attuale dei 3 siti
        page = f"/{futbin_scan.VERSION}/player/{fid}/{futbin_scan.card_slug(fcard)}"
        cons = site_prices.consensus(details["ea_id"], futbin_page=lambda: f.get(page))
        if cons["price"]:
            points = [[int(time.time()), cons["price"]]]
            source = "prezzo attuale " + ", ".join(_SITE_NAMES[k] for k in cons["prices"])
    week = [p for p in points if p[0] >= time.time() - 7 * 86400]
    if len(week) >= 2:  # price_history ripiega sugli ultimi punti anche se piu' vecchi
        points = week
    if len(points) > 600:
        k = len(points) / 600
        points = [points[int(i * k)] for i in range(600)] + [points[-1]]
    prices = [p[1] for p in points]
    out = {"ok": bool(points), "futbin_id": fid, "points": points, "source": source,
           "current": prices[-1] if prices else None, "updated": points[-1][0] if points else None,
           "min": min(prices) if prices else None, "max": max(prices) if prices else None,
           "error": "" if points else "nessun prezzo su Futbin, fut.gg ed EasySBC per questa carta"}
    card = None
    if details.get("ea_id"):
        try:
            c = get_card(details["ea_id"])
            card = {k: c.get(k) for k in ("id", "name", "rating", "position", "alt_positions", "version",
                                          "image", "playstyles", "has_playstyles", "source")}
        except Exception as e:  # la scheda e' un extra
            out["card_error"] = str(e)
    else:
        out["card_error"] = "ID EA non trovato sulla pagina Futbin"
    if card is None or not card.get("image") or not card.get("has_playstyles"):
        fb = _futbin_card(f, fcard, details, name)  # fut.gg/EasySBC non raggiungibili da questo server
        if fb and card is None:
            card = fb
        elif fb:
            if not card.get("image"):
                card["image"] = fb["image"]
            if not card.get("has_playstyles"):
                card["playstyles"], card["has_playstyles"] = fb["playstyles"], fb["has_playstyles"]
    out["card"] = card
    sales = _week_sales(f, fcard, details.get("ea_id")) if points else ([], "")
    out["valuation"] = val = _week_valuation(f, fcard, details, sales) if points else None
    out["keep"] = _keep_valuation(*sales, points, out["current"]) if points else None
    out["sell"] = _sell_valuation(*sales, points, out["current"], val) if points else None
    out["sell_trail_pct"] = S.settings()["sell_trail_pct"]
    out["ea_id"] = details.get("ea_id")
    out["buy_trail_pct"] = S.settings()["buy_trail_pct"]
    rating = details.get("rating") or (card or {}).get("rating")
    out["prefill"] = _week_prefill(name or (card or {}).get("name") or "", revision, rating,
                                   out["current"], val, card)
    if points:
        _week_cache[fid] = (time.time(), out)
        if len(_week_cache) > 200:
            for k, _ in sorted(_week_cache.items(), key=lambda kv: kv[1][0])[:50]:
                _week_cache.pop(k, None)
    return out


def find_scan_result(pid):
    """Risultato di una ricerca occasioni con questo ID EA (in memoria)."""
    return next((r for run in [S.scan, *S.runs.values()] for r in run["results"]
                 if r.get("ea_id") and int(r["ea_id"]) == pid), None)


def futbin_card_for(pid):
    """Carta Futbin collegata all'ID EA: risultato ricerca, notes 'Futbin #id' in watchlist, oppure ID
    trovato in automatico (players.futbin_id)."""
    found = find_scan_result(pid)
    if found and found.get("futbin_id"):
        return found
    row = S.q("SELECT notes, futbin_id FROM players WHERE id=?", (pid,), one=True) or {}
    m = re.search(r"Futbin\s*#\s*(\d+)", row.get("notes") or "")
    if m:  # scritto a mano o da "Segui": vale piu' di quello trovato in automatico
        return {"futbin_id": int(m.group(1)), "slug": "x", "ea_id": pid}
    if row.get("futbin_id"):
        return {"futbin_id": int(row["futbin_id"]), "slug": "x", "ea_id": pid}
    return None


def futbin_price_points(card, days=7, f=None):
    """Scarica da Futbin l'andamento prezzi (grafico pagina, altrimenti vendite recenti)."""
    f = f or futbin_scan.Fetcher(delay=0, retries=2)
    try:
        pts = futbin_scan.price_history(f, card, "ps", days=days)
        if len(pts) >= 2:
            return pts, "Futbin"
    except RuntimeError:
        pts = []
    # vendite già in memoria dalla ricerca occasioni
    cached = card.get("sales") or []
    if len(cached) >= 2:
        return cached, "vendite Futbin"
    try:
        sold = futbin_scan.sales(f, card, "ps")
        pts = sorted([int(t.timestamp()), p] for t, p in sold)
        if len(pts) >= 2:
            if "sales" in card or "futbin_id" in card:
                card["sales"] = pts  # riusa se riapri la scheda
            return pts, "vendite Futbin"
    except RuntimeError:
        pass
    return pts, "Futbin"


def futgg_price_points(ea_id, days=7):
    """Andamento da fut.gg (storico giornaliero firmato, altrimenti aste completate)."""
    try:
        pts, source = futgg_prices.price_history(ea_id, days=days)
        if len(pts) >= 2:
            return pts, source
        return pts, source
    except RuntimeError:
        return [], "fut.gg"


_ext_points = {}  # (pid, days) -> (ts, punti): storico esterno per completare la Web App


def external_price_points(pid, found, days):
    """Storico Futbin (o fut.gg) del periodo, tenuto 30 minuti: serve solo per la parte vecchia del grafico."""
    hit = _ext_points.get((pid, days))
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    pts = []
    try:
        card = found or futbin_card_for(pid)
        if card and card.get("futbin_id"):
            pts, _ = futbin_price_points(card, days=days)
        if len(pts) < 2:
            pts, _ = futgg_price_points(pid, days=days)
    except Exception as e:  # il grafico resta con i soli punti Web App
        print("storico esterno", pid, e)
        pts = []
    pts = sorted([float(t), int(p)] for t, p in pts if p)
    _ext_points[(pid, days)] = (time.time(), pts)
    return pts


def card_market(pid, days=7):
    """Andamento prezzi e target proposti per la scheda del giocatore.

    Target: proposta in corso, altrimenti regola attiva, altrimenti risultato dell'ultima ricerca occasioni.
    Prezzi: Web App (watchlist); se mancano → Futbin (grafico/vendite); se ancora poco → fut.gg."""
    pid = int(pid)
    now = time.time()
    found = find_scan_result(pid)
    series = price_series(pid, now - days * 86400, now)
    points = [[r["ts"], r["price"]] for r in series["points"]]
    source = "Web App"
    if len(points) < 2:
        card = found or futbin_card_for(pid)
        if card and card.get("futbin_id"):
            # grafico/vendite da Futbin (la cache vendite della ricerca e' solo un ripiego)
            points, source = futbin_price_points(card, days=days)
        if len(points) < 2:
            points, source = futgg_price_points(pid, days=days)
    elif points[0][0] > now - (days - 1) * 86400:
        # Web App da poco: il resto del periodo da Futbin/fut.gg, altrimenti 3gg e 7gg = 24h
        old = [p for p in external_price_points(pid, found, days) if now - days * 86400 <= p[0] < points[0][0]]
        if old:
            points, source = old + points, "Futbin + Web App"
    if len(points) > 600:
        k = len(points) / 600
        points = [points[int(i * k)] for i in range(600)] + [points[-1]]
    out = {"player_id": pid, "points": points, "source": source, "stats": series["stats"],
           "buy": None, "sell": None, "profit": None, "target_from": None}

    # Nella scheda "Target" entrano solo proposte d'acquisto ancora operative. Una proposta di vendita
    # contiene costo della carta e prezzo di uscita (anche in perdita per stop loss): mostrarla come
    # "compra ≤ costo → vendi uscita" faceva sembrare che la regola volesse comprare in perdita.
    prop = S.proposals(
        "p.player_id=? AND p.kind='buy' AND p.status IN ('pending','approved','executing') "
        "AND (p.status!='pending' OR p.expires>?)", (pid, now), limit=1)
    rule = S.rule(pid)
    if prop:
        p = prop[0]
        out.update(buy=p["price"], sell=p["sell_price"], profit=p["expected_profit"],
                   target_from=f"proposta acquisto ({p['status']})")
    elif rule.get("enabled"):
        sell = S.target_sell(pid, rule)
        out.update(buy=rule["max_buy"] or None, sell=sell or None, target_from="regola",
                   profit=net_after_tax(sell) - rule["max_buy"] if sell and rule["max_buy"] else None)
    elif rule.get("max_buy") or rule.get("sell_price"):
        # regola spenta (a mano o dallo stop per rialzo): le linee restano, sono i target da rivedere
        sell = S.target_sell(pid, rule)
        why = "ferma: prezzo salito" if (S.target_state(pid) or {}).get("status") == "stopped" else "disattivata"
        out.update(buy=rule["max_buy"] or None, sell=sell or None, target_from=f"regola ({why})",
                   profit=net_after_tax(sell) - rule["max_buy"] if sell and rule["max_buy"] else None)
    elif found:
        out.update(buy=found["buy_target"], sell=found["sell_target"], profit=found["profit"],
                   target_from="ricerca occasioni")
    # orari migliori (come nella riassuntiva occasioni): dalla ricerca, altrimenti Data Hub
    attach_market_timing(out, found)
    return out


# cache Market timing Futbin (usata anche da _hub_timing_live per l'auto orario)
_timing_cache = {"ts": 0.0, "data": None}


def attach_market_timing(out, found):
    """Aggiunge timing hub (Futbin) e personalizzato alla risposta market della scheda."""
    if found:
        for k in TIMING_HUB_KEYS + TIMING_PERSONAL_KEYS:
            if found.get(k) is not None:
                out[k] = found[k]
        # ricava personal dalle vendite della ricerca se non gia' presenti
        if out.get("personal_cheapest_hour") is None and found.get("sales"):
            sold = [(datetime.fromtimestamp(t), p) for t, p in found["sales"] if t and p]
            for k, v in futbin_scan.personal_timing(sold).items():
                out[k] = v
    pid = out.get("player_id") or (found or {}).get("ea_id")
    if pid and (out.get("cheapest_hour") is None or out.get("personal_cheapest_hour") is None):
        stored = S.timing_row(int(pid))
        if out.get("cheapest_hour") is None:
            for k, v in stored["hub"].items():
                if k in TIMING_HUB_KEYS:
                    out[k] = v
        if out.get("personal_cheapest_hour") is None:
            for k, v in stored["personal"].items():
                if k in TIMING_HUB_KEYS:
                    out["personal_" + k] = v
            if stored["personal"].get("samples") is not None:
                out["personal_samples"] = stored["personal"]["samples"]
    if out.get("personal_cheapest_hour") is None:
        # nessuna ricerca con vendite: stima dallo storico della scheda (Web App / vendite Futbin / fut.gg)
        sold = [(datetime.fromtimestamp(t), p) for t, p in out.get("points") or [] if t and p]
        personal = futbin_scan.personal_timing(sold)
        if personal:
            out.update(personal)
            if pid and S.q("SELECT id FROM players WHERE id=?", (int(pid),), one=True):
                S.save_timing(int(pid), personal={k[len("personal_"):]: v for k, v in personal.items()})
        else:
            out["personal_note"] = (f"Carta: servono almeno 20 prezzi in ore diverse "
                                    f"(ora {len(sold)}), l'orario arriva quando ce ne sono abbastanza")
    if out.get("cheapest_hour") is not None:
        return
    price = out.get("buy")
    if not price and out.get("points"):
        price = out["points"][-1][1]
    if not price:
        return
    revision = (found or {}).get("revision") or "Rare"
    t = _hub_timing_live(price, revision)
    for k in TIMING_HUB_KEYS:
        if t.get(k) is not None:
            out[k] = t[k]


_update_logged = ""  # versione remota già scritta in console (evita spam ogni 6 h)


def on_update_checked(snap):
    global _update_logged
    if snap["available"]:
        remote_ver = str((snap.get("remote") or {}).get("version") or "")
        if remote_ver and remote_ver != _update_logged:
            # solo console/dashboard: nessun alert Telegram né notifica APK
            print(time.strftime("%H:%M:%S"), "INFO",
                  f"Aggiornamento server disponibile: {remote_ver} "
                  f"(installato {snap['local_version']})", flush=True)
            _update_logged = remote_ver
        if AUTO_UPDATE:
            auto_install()
    else:
        _update_logged = ""
        print(time.strftime("%H:%M:%S"), "INFO", snap["message"], flush=True)
    S.bump()


def busy_trading():
    """Comandi approvati o in esecuzione nella Web App: non riavviare in mezzo a un acquisto."""
    return S.q("SELECT COUNT(*) c FROM proposals WHERE status IN ('approved','executing')", one=True)["c"] > 0


def auto_install():
    if busy_trading():
        print(time.strftime("%H:%M:%S"), "INFO",
              "Aggiornamento rimandato di 2 minuti: operazione di mercato in corso", flush=True)
        threading.Timer(120, auto_install).start()
        return
    start_update_install()


def start_update_install():
    def before_exit():
        print(time.strftime("%H:%M:%S"), "INFO",
              "Aggiornamento scaricato: attendo la fine delle richieste in corso", flush=True)
        if not DRAIN.run():
            print(time.strftime("%H:%M:%S"), "WARN",
                  f"{DRAIN.active} richieste ancora in corso dopo l'attesa: riavvio comunque", flush=True)
        print(time.strftime("%H:%M:%S"), "INFO",
              f"Aggiornamento installato: riavvio del server alla versione "
              f"{UPD.snapshot()['remote'].get('version')}", flush=True)
        tg.flush()  # eventuali altre notifiche in coda prima di os._exit
        with S.lock:
            S.db.commit()
            S.db.close()
        tray.stop()

    def on_error(snap):
        print(time.strftime("%H:%M:%S"), "WARN", snap["message"], flush=True)

    started = UPD.install(ARGV, before_exit, on_error)
    if started:
        print(time.strftime("%H:%M:%S"), "INFO",
              f"Download aggiornamento {UPD.snapshot()['remote'].get('version')}…", flush=True)
    return started


def already_running(port):
    """True se sulla porta risponde gia' un server (es. avviato da un altro clic sul collegamento)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def lan_urls(port):
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [f"http://{ip}:{port}" for ip in sorted(ips) if not ip.startswith("127.")]


# --------------------------------------------------------------------------- HTTP
class Drain:
    """Riavvio pulito per l'aggiornamento: niente piu' connessioni nuove, long-poll svegliati
    e attesa delle richieste in corso (es. Rivalida watchlist) prima di os._exit."""

    def __init__(self):
        self.stopping = threading.Event()
        self.cond = threading.Condition()
        self.active = 0
        self.server = None  # ThreadingHTTPServer, impostato da main()

    def enter(self):
        with self.cond:
            self.active += 1

    def leave(self):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def run(self, timeout=120):
        """Ferma l'ascolto e aspetta le richieste in corso. True se sono finite tutte entro timeout."""
        self.stopping.set()
        if S:
            S.bump()  # i long-poll rispondono subito invece di essere troncati
        if self.server:
            self.server.shutdown()  # serve_forever esce: main() resta in attesa di os._exit
            self.server.server_close()  # porta chiusa: Caddy riprova finche' il nuovo server non ascolta
        end = time.time() + timeout
        with self.cond:
            while self.active > 0 and time.time() < end:
                self.cond.wait(min(end - time.time(), 1))
            left = self.active
        time.sleep(0.2)  # le ultime risposte escono dal socket
        return left == 0


DRAIN = Drain()


class Handler(BaseHTTPRequestHandler):
    server_version = "ATeamFCMarket/1.0"
    timeout = 75  # chiude le connessioni inattive (i long-poll durano al massimo 30 s)

    def log_message(self, *a):
        pass

    # ---- helpers
    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def authorized(self, qs):
        if self.is_local() and not STRICT:
            return True
        tok = self.headers.get("X-Token") or (qs.get("token") or [""])[0]
        ok = secrets.compare_digest(tok.encode(), TOKEN.encode())
        if not ok:
            GUARD.fail(self.client_address[0])
        return ok

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text, ctype, filename=None):
        body = ("\ufeff" + text).encode("utf-8")  # BOM: Excel riconosce l'UTF-8 (accenti nei nomi)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        if n > MAX_BODY:
            raise ValueError("richiesta troppo grande")
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token")
        self.end_headers()

    def end_headers(self):
        if DRAIN.stopping.is_set():  # riavvio in corso: niente keep-alive verso un processo che sta per uscire
            self.send_header("Connection", "close")
            self.close_connection = True
        super().end_headers()

    def tracked(self, method):
        DRAIN.enter()
        try:
            self.route(method)
        finally:
            DRAIN.leave()

    def do_GET(self):
        self.tracked("GET")

    def do_POST(self):
        self.tracked("POST")

    def do_PUT(self):
        self.tracked("PUT")

    def do_DELETE(self):
        self.tracked("DELETE")

    def route(self, method):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        path = u.path.rstrip("/") or "/"
        try:
            if method == "GET" and path in ("/", "/index.html"):
                return self.static("index.html", "text/html; charset=utf-8")
            if method == "GET" and path in ("/icon.svg", "/bg.svg"):
                return self.static(path[1:], "image/svg+xml")
            if method == "GET" and path in ("/icon.png", "/bg-app.png", "/bg-popup.png", "/tray.png", "/bot-avatar.jpg"):
                ctype = "image/jpeg" if path.endswith(".jpg") else "image/png"
                return self.static(path[1:], ctype)
            if method == "GET" and re.fullmatch(r"/ui/tab-[a-z]+\.png", path):
                # icone funzionali barra schede (FreshPack)
                if os.path.isfile(os.path.join(STATIC, path[1:])):
                    return self.file(os.path.join(STATIC, path[1:]), "image/png", cache=True)
                return self.send_json({"error": "not found"}, 404)
            if method == "GET" and re.fullmatch(r"/ps/(plus/)?[a-z0-9]+\.png", path):
                # icone dei PlayStyle (da Futbin, salvate in static/ps)
                if os.path.isfile(os.path.join(STATIC, path[1:])):
                    return self.file(os.path.join(STATIC, path[1:]), "image/png", cache=True)
                return self.send_json({"error": "not found"}, 404)
            if method == "GET" and path == "/chem/chemistry.woff":
                # icone degli stili intesa (font di fut.gg): ricerca Web App dei consumabili
                return self.file(os.path.join(STATIC, "chem", "chemistry.woff"), "font/woff", cache=True)
            if method == "GET" and path == "/favicon.ico":
                fav = os.path.join(STATIC, "icon.png")
                if os.path.isfile(fav):
                    return self.file(fav, "image/png", cache=True)
                return self.static("icon.svg", "image/svg+xml")
            if method == "GET" and path in ("/" + USERSCRIPT_NAME, "/" + LEGACY_USERSCRIPT_NAME):
                # senza token: Tampermonkey lo installa da qui e da qui controlla gli aggiornamenti
                return self.serve_userscript(path.lstrip("/"))
            if method == "GET" and path == "/apri-app":
                # pulsante "Apri app" dei messaggi Telegram: nessun dato, solo il passaggio all'APK
                body = tg.open_app_page((qs.get("tab") or [""])[0]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if not path.startswith("/api/"):
                return self.send_json({"error": "not found"}, 404)
            if GUARD.is_blocked(self.client_address[0]):
                return self.send_json({"error": "troppi tentativi, riprova piu' tardi"}, 429)
            if not self.authorized(qs):
                return self.send_json({"error": "token non valido"}, 401)
            return self.api(method, path[5:].split("/"), qs)
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            return self.send_json({"error": f"richiesta non valida: {e}"}, 400)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, TimeoutError):
            pass

    def static(self, name, ctype):
        self.file(os.path.join(STATIC, name), ctype)

    def request_origin(self):
        """Base URL vista dal client (pubblico, proxy o Host della richiesta)."""
        if PUBLIC_URL:
            return PUBLIC_URL
        host = (self.headers.get("Host") or "").strip() or f"127.0.0.1:{self.server.server_port}"
        fwd = (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
        if fwd in ("http", "https"):
            scheme = fwd
        else:
            scheme = "https" if isinstance(getattr(self, "connection", None), ssl.SSLSocket) else "http"
        return f"{scheme}://{host}"

    def serve_userscript(self, requested_name):
        """Serve lo userscript con @updateURL/@downloadURL puntati a questo server.

        Così Tampermonkey, anche se l'utente aveva installato da file o dal vecchio
        nome, può ricevere i bump di @version (es. nuova grafica FreshPack).
        """
        src = os.path.join(STATIC, USERSCRIPT_NAME)
        with open(src, "r", encoding="utf-8") as f:
            text = f.read()
        text = re.sub(r"^// @(?:update|download)URL\b.*\n", "", text, flags=re.M)
        url = f"{self.request_origin()}/{requested_name}"
        meta = f"// @updateURL    {url}\n// @downloadURL  {url}\n"
        if "// ==/UserScript==" not in text:
            return self.file(src, "text/javascript; charset=utf-8")
        text = text.replace("// ==/UserScript==", meta + "// ==/UserScript==", 1)
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, ctype, cache=False):
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if cache:
            self.send_header("Cache-Control", "private, max-age=3600")
        elif ctype.startswith("text/html"):
            # la dashboard cambia spesso (schede come APK): evita HTML vecchio in cache
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def api(self, m, parts, qs):
        p0 = parts[0]
        arg = lambda k, d=None: (qs.get(k) or [d])[0]

        # ---------------- stato generale (dashboard)
        if m == "GET" and p0 == "state":
            now = time.time()
            out = {
                "players": S.players(),
                "settings": S.settings(),
                "proposals": S.proposals(limit=40),
                # come l'APK (/mobile/poll): operazioni chiuse nella scheda Storico
                "recent": S.proposals("p.status!='pending'", limit=15),
                "log": S.q("SELECT * FROM log ORDER BY id DESC LIMIT 60"),
                "script": {**S.script, "online": now - S.script["last_seen"] < 45},
                "mobile": {**S.mobile, "online": now - S.mobile["last_seen"] < 60},
                "summary": profit_summary(),
                "pnl": sales_pnl(),
                "budget": S.budget(),
                "scan": scan_snapshot(),
                "searches": searches_snapshot(),
                "sim": {"trades": S.sim_trades(30), "summary": S.sim_summary()},
                "version": S.version,
                "update": UPD.snapshot(),
                "userscript": userscript_info(),
                "telegram": tg.snapshot(),
            }
            # la richiesta e' gia' autenticata: chi la fa conosce il token
            urls = [PUBLIC_URL] if PUBLIC_URL else lan_urls(self.server.server_port)
            out["server"] = {"token": TOKEN, "urls": urls, "public": bool(PUBLIC_URL)}
            return self.send_json(out)

        if m == "GET" and p0 == "wait":
            v = S.wait(int(arg("since", 0)), float(arg("wait", 25)))
            return self.send_json({"version": v})

        # ---------------- registro per periodo e categoria (scheda Storico)
        if m == "GET" and p0 == "log":
            return self.send_json(log_rows(arg("from"), arg("to"), arg("kind"), arg("alerts") == "1",
                                           min(int(arg("limit", 3000)), 20000)))

        # ---------------- aggiornamenti (cartella Mega pubblica)
        if p0 == "update":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and not sub:
                return self.send_json(UPD.snapshot())
            if m == "POST" and sub == "check":
                started = UPD.check(on_update_checked)
                return self.send_json({"ok": True, "started": started, **UPD.snapshot()})
            if m == "POST" and sub == "install":
                if busy_trading():
                    return self.send_json({"ok": False, "error": "operazione di mercato in corso, riprova tra poco"}, 409)
                started = start_update_install()
                return self.send_json({"ok": started, **UPD.snapshot()})

        # ---------------- watchlist
        if m == "POST" and p0 == "watchlist" and len(parts) > 1 and parts[1] == "validate":
            return self.send_json(validate_watchlist())

        if m == "POST" and p0 == "players" and len(parts) > 2 and parts[2] == "sell-now":
            code, res = sell_now(int(parts[1]))
            return self.send_json(res, code)
        if p0 == "players" and len(parts) > 2 and parts[2] == "sell-at":
            pid = int(parts[1])
            if m == "GET":
                code, res = sell_at_suggest(pid)
                return self.send_json(res, code)
            if m == "POST":
                d = self.body()
                code, res = set_sell_at(pid, d.get("price"), d.get("mode"))
                return self.send_json(res, code)
            if m == "DELETE":
                S.x("DELETE FROM sell_at WHERE player_id=?", (pid,))
                S.log(f"Vendi al valore annullato: {player_label(pid) or pid}")
                S.bump()
                return self.send_json({"ok": True})

        if p0 == "players":
            if m == "POST":
                d = self.body()
                pid = int(d["id"])
                name = d.get("name") or (S.q("SELECT name FROM playerdb WHERE id=?", (pid,), one=True) or {}).get("name") \
                    or f"Giocatore {pid}"
                S.x("INSERT OR IGNORE INTO players(id, name, rating, added_at) VALUES(?,?,?,?)",
                    (pid, name, d.get("rating"), time.time()))
                S.log(f"Aggiunto in watchlist: {name} ({pid})")
                prefetch_card(pid)
                return self.send_json({"ok": True})
            if m == "DELETE" and len(parts) > 1:
                pid = int(parts[1])
                S.x("DELETE FROM players WHERE id=?", (pid,))
                S.x("DELETE FROM rules WHERE player_id=?", (pid,))
                if arg("keep_history", "1") == "0":
                    S.x("DELETE FROM prices WHERE player_id=?", (pid,))
                S.log(f"Rimosso dalla watchlist: {pid}")
                return self.send_json({"ok": True})

        if m == "PUT" and p0 == "rules" and len(parts) > 1:
            pid = int(parts[1])
            if not S.q("SELECT 1 FROM players WHERE id=?", (pid,), one=True):
                return self.send_json({"ok": False, "error": "giocatore non in watchlist"}, 404)
            prev = S.rule(pid)
            S.save_rule({**prev, **rule_body(self.body()), "player_id": pid})
            if S.rule(pid).get("buy_now") != prev.get("buy_now"):  # modalita' acquisto cambiata: ribasso da capo
                S.x("DELETE FROM buy_trail WHERE player_id=?", (pid,))
            monitor_targets(pid, notify=False)
            S.bump()
            return self.send_json({"ok": True, "rule": S.rule(pid)})
        if m == "PUT" and p0 == "rules":
            # selezione multipla: {"ids": [...], campi della regola...}
            d = self.body()
            ids = [int(i) for i in d.pop("ids", [])]
            d = rule_body(d)
            try:
                ids = S.save_rules_bulk(ids, d)
            except ValueError as e:
                return self.send_json({"ok": False, "error": str(e)}, 400)
            for pid in ids:
                monitor_targets(pid, notify=False)
            S.bump()
            return self.send_json({"ok": True, "updated": len(ids)})

        if p0 == "sim":
            if m == "GET":
                return self.send_json({"trades": S.sim_trades(100), "summary": S.sim_summary()})
            if m == "DELETE":
                pl = arg("player")
                if pl:
                    S.x("DELETE FROM sim_trades WHERE player_id=?", (int(pl),))
                else:
                    S.x("DELETE FROM sim_trades")
                S.bump()
                return self.send_json({"ok": True})

        if m == "GET" and p0 == "prices":
            pid = int(arg("player"))
            t_to = float(arg("to", time.time()))
            t_from = float(arg("from", t_to - 86400))
            return self.send_json(price_series(pid, t_from, t_to))

        # ---------------- scheda giocatore (carta, caratteristiche, playstyle)
        if m == "GET" and p0 == "card" and len(parts) > 1:
            pid = int(parts[1])
            if len(parts) > 2 and parts[2] == "image":
                path = card_image_path(pid)
                if not os.path.exists(path):
                    try:
                        get_card(pid, refresh=True)
                    except RuntimeError:
                        pass
                if not os.path.exists(path):
                    return self.send_json({"error": "immagine non disponibile"}, 404)
                return self.file(path, "image/png", cache=True)
            if len(parts) > 2 and parts[2] == "market":
                return self.send_json(card_market(pid))
            try:
                return self.send_json(get_card(pid, refresh=arg("refresh") == "1"))
            except RuntimeError as e:
                return self.send_json({"error": str(e)}, 502)

        if m == "POST" and p0 == "webapp" and parts[1:] == ["restart"]:
            return self.send_json(request_restart())

        # ---------------- club: giocatori fuori rosa (letti dalla Web App su richiesta)
        if p0 == "club":
            if m == "GET":
                if len(parts) == 3 and parts[1] == "futbin" and parts[2].isdigit():
                    return self.send_json(club_futbin(int(parts[2])))
                return self.send_json(club_snapshot())
            if m == "POST" and parts[1:] == ["refresh"]:
                S.club_req.update(asked=time.time(), sent=0, error="")
                S.bump()
                return self.send_json({"ok": True, "script_online": time.time() - S.script["last_seen"] < 45})
            if m == "POST" and parts[1:] == ["sell"]:
                d = self.body()
                if d.get("def_id"):  # una carta: vendi ora o a partire da un valore
                    return self.send_json(club_sell_one(int(d["def_id"]), int(d.get("price") or 0),
                                                        bool(d.get("now"))))
                return self.send_json(club_sell_many([int(x) for x in d.get("def_ids") or []]))

        if m == "GET" and p0 == "playerdb":
            q = (arg("q", "") or "").strip()
            if q.isdigit():
                rows = S.q("SELECT * FROM playerdb WHERE id=?", (int(q),))
            else:
                rows = S.q("SELECT * FROM playerdb WHERE name LIKE ? ORDER BY rating DESC LIMIT 30", (f"%{q}%",))
            return self.send_json({"results": rows,
                                   "size": S.q("SELECT COUNT(*) c FROM playerdb", one=True)["c"]})

        # ---------------- ricerca occasioni (Futbin) e budget
        if p0 == "scan":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and not sub:
                return self.send_json(scan_snapshot())
            if m == "POST" and not sub:
                ok, err = start_scan(self.body().get("budget"))
                return self.send_json({**scan_snapshot(), "ok": ok, "error": err}, 200 if ok else 409)
            if m == "POST" and sub == "cancel":
                S.scan["cancel"] = True
                return self.send_json({"ok": True})
            if m == "GET" and sub == "ea" and len(parts) > 2:
                try:
                    res = scan_result_ea_id(int(parts[2]))
                except RuntimeError as e:
                    res = {"ok": False, "error": str(e)}
                return self.send_json(res, 200 if res["ok"] else 409)
            if m == "POST" and sub == "follow" and len(parts) > 2:
                try:
                    res = follow_scan_result(int(parts[2]))
                except RuntimeError as e:
                    res = {"ok": False, "error": str(e)}
                S.bump()
                return self.send_json(res, 200 if res["ok"] else 409)

        # ---------------- ricerche specifiche (filtri Futbin: ruolo, campionato, overall, PlayStyle...)
        if p0 == "searches":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and not sub:
                return self.send_json({"searches": searches_snapshot()})
            if m == "GET" and sub == "options":
                return self.send_json(filter_options(arg("refresh") == "1"))
            if m == "GET" and sub == "suggest":
                return self.send_json(player_name_suggest(arg("q", "")))
            if m == "GET" and sub == "price" and len(parts) > 2 and parts[2].isdigit():
                return self.send_json(player_price_week(int(parts[2]), arg("slug", "x"),
                                                         arg("name", ""), arg("revision", "")))
            if m == "POST" and not sub:
                # Salva salva soltanto: in watchlist si entra con Avvia
                return self.send_json({"ok": True, "search": save_search(self.body())})
            if m == "POST" and sub == "run-all":
                # quelle con il giocatore scelto non sono ricerche: Avvia le mette in watchlist una per una
                started = [s["id"] for s in S.searches() if s["mode"] not in SINGLE_MODES
                           and s["item_type"] == "player"
                           and not (s.get("player") or {}).get("futbin_id")
                           and start_scan(search_id=s["id"])[0]]
                return self.send_json({"ok": bool(started), "started": started,
                                       "error": "" if started else "nessuna ricerca avviata (budget sconosciuto o gia' in corso)"})
            if sub.isdigit():
                sid = int(sub)
                if not S.search(sid):
                    return self.send_json({"ok": False, "error": "ricerca inesistente"}, 404)
                act = parts[2] if len(parts) > 2 else ""
                if m == "PUT" and not act:
                    search = save_search(self.body(), sid)
                    # gia' in watchlist in solo acquisto: si aggiorna il prezzo; altrimenti ci entra solo con Avvia
                    pid = (search.get("player") or {}).get("ea_id")
                    rule = S.rule(pid) if pid else {}
                    res = keep_follow(search) if search["mode"] in ("keep", "now", "flip") and rule.get("keep") \
                        and rule.get("enabled") \
                        else sell_follow(search) if search["mode"] == "sell" and rule.get("sell_only") \
                        and rule.get("enabled") else {"ok": True}
                    return self.send_json({**res, "search": search}, 200 if res["ok"] else 409)
                if m == "DELETE" and not act:
                    S.run_state(sid)["cancel"] = True
                    S.x("DELETE FROM searches WHERE id=?", (sid,))
                    S.runs.pop(sid, None)
                    S.bump()
                    return self.send_json({"ok": True})
                if m == "POST" and act in ("run", "cancel") and S.search(sid)["item_type"] in MARKET_TYPES:
                    res = market_start(S.search(sid), act == "run")
                    return self.send_json({**scan_snapshot(search_id=sid), **res}, 200 if res["ok"] else 409)
                if m == "POST" and act == "run" and S.search(sid)["mode"] in ("keep", "now", "flip"):
                    res = keep_follow(S.search(sid))
                    return self.send_json({**scan_snapshot(search_id=sid), **res}, 200 if res["ok"] else 409)
                if m == "POST" and act == "run" and S.search(sid)["mode"] == "sell":
                    res = sell_follow(S.search(sid))
                    return self.send_json({**scan_snapshot(search_id=sid), **res}, 200 if res["ok"] else 409)
                if m == "POST" and act == "run" and (S.search(sid).get("player") or {}).get("futbin_id"):
                    res = player_buy_follow(S.search(sid))
                    return self.send_json({**scan_snapshot(search_id=sid), **res}, 200 if res["ok"] else 409)
                if m == "POST" and act == "run":
                    ok, err = start_scan(self.body().get("budget"), search_id=sid)
                    return self.send_json({**scan_snapshot(search_id=sid), "ok": ok, "error": err}, 200 if ok else 409)
                if m == "POST" and act == "cancel":
                    S.run_state(sid)["cancel"] = True
                    return self.send_json({"ok": True})
                if m == "GET" and act == "ea" and len(parts) > 3:
                    try:
                        res = scan_result_ea_id(int(parts[3]), search_id=sid)
                    except RuntimeError as e:
                        res = {"ok": False, "error": str(e)}
                    return self.send_json(res, 200 if res["ok"] else 409)
                if m == "POST" and act == "follow" and len(parts) > 3:
                    try:
                        res = follow_scan_result(int(parts[3]), search_id=sid)
                    except RuntimeError as e:
                        res = {"ok": False, "error": str(e)}
                    S.bump()
                    return self.send_json(res, 200 if res["ok"] else 409)

        if m == "GET" and p0 == "budget":
            return self.send_json(S.budget())

        # ---------------- ciclo settimanale, storico orario e registro occasioni (analisi)
        if p0 == "cycle":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and not sub:
                return self.send_json({**cycle_report(arg("refresh") == "1"), **cycle_info(),
                                       "kinds": OPP_KINDS,
                                       "opplog": S.q("SELECT kind, COUNT(*) n FROM opp_log GROUP BY kind")})
            if m == "POST" and sub == "follow" and len(parts) > 2:
                try:
                    res = cycle_follow(int(parts[2]), bool(self.body().get("simulate")))
                except RuntimeError as e:
                    res = {"ok": False, "error": str(e)}
                return self.send_json(res, 200 if res["ok"] else 409)
        if m == "GET" and p0 == "opplog":
            rows = opp_rows(arg("kind") or None, float(arg("days", 30)), int(arg("limit", 50000)))
            if arg("format") == "csv":
                return self.send_text(to_csv(rows, OPP_COLS), "text/csv; charset=utf-8", "registro-occasioni.csv")
            return self.send_json({"rows": rows, "kinds": OPP_KINDS})
        if m == "GET" and p0 == "hist":
            fid = arg("futbin_id")
            days = float(arg("days", 0)) or None
            cards = S.q("SELECT * FROM hist_cards WHERE futbin_id=?", (int(fid),)) if fid else \
                S.q("SELECT * FROM hist_cards ORDER BY last_seen DESC")
            if arg("format") == "csv":
                rows = [{"ts": t, "futbin_id": c["futbin_id"], "ea_id": c["ea_id"], "name": c["name"],
                         "revision": c["revision"], "rating": c["rating"], "price": p,
                         "group": market_cycle.group_of(c["revision"], c["category"] or "")}
                        for c in cards for t, p in hist_points(c["futbin_id"], days)]
                return self.send_text(to_csv(rows, ("futbin_id", "ea_id", "name", "revision", "rating", "group", "price")),
                                      "text/csv; charset=utf-8", "storico-prezzi.csv")
            return self.send_json({"cards": [{**c, "points": hist_points(c["futbin_id"], days)} for c in cards]})

        if p0 == "settings" and m == "POST" and len(parts) > 1 and parts[1] == "safe":
            S.set_settings(SAFE_AUTO_SETTINGS)
            prune_history()
            S.log("Applicata configurazione automatica sicura: trading reale fermo e simulazione attiva", "alert")
            return self.send_json({"ok": True, "settings": S.settings(), "applied": SAFE_AUTO_SETTINGS})
        if m == "PUT" and p0 == "settings":
            S.set_settings(self.body())
            return self.send_json({"ok": True, "settings": S.settings()})

        # ---------------- proposte (dashboard + APK)
        if p0 == "proposals" and len(parts) > 2 and m == "POST" and parts[2] in ("approve", "reject"):
            code, res = decide(int(parts[1]), parts[2], self.body().get("sell_price"))
            return self.send_json(res, code)

        # ---------------- Telegram
        if p0 == "telegram":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and not sub:
                return self.send_json(tg.snapshot())
            if m == "PUT" and not sub:
                tg.set_token(self.body().get("token", ""))
                return self.send_json(tg.snapshot())
            if m == "POST" and sub == "unlink":
                tg.unlink()
                return self.send_json(tg.snapshot())
            if m == "POST" and sub == "test":
                if not tg.snapshot()["linked"]:
                    return self.send_json({"ok": False, "error": "bot non collegato"}, 409)
                tg.notify_alert("Messaggio di prova dalla dashboard: le notifiche funzionano.")
                return self.send_json({"ok": True})
            if m == "POST" and sub == "release":
                # chiamato da publish_share.py e dalla build dell'APK appena pubblicata una versione
                if not tg.snapshot()["linked"]:
                    return self.send_json({"ok": False, "error": "bot non collegato"}, 409)
                b = self.body()
                what = "dell'app" if b.get("what") == "app" else "del server"
                tg.notify_release(f"Pubblicata la nuova versione {what}: {b.get('version') or '?'}",
                                  updates.MEGA_FOLDER)
                return self.send_json({"ok": True})

        # ---------------- userscript
        if p0 == "script":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "POST" and sub == "heartbeat":
                return self.send_json(handle_heartbeat(self.body()))
            if m == "POST" and sub == "price":
                d = self.body()
                pid, price = int(d["player_id"]), int(d["price"])
                record_price(pid, price, int(d.get("listings") or 0), "webapp")
                return self.send_json({"ok": True})
            if m == "POST" and sub == "opportunity":
                return self.send_json(handle_opportunity(self.body()))
            if m == "POST" and sub == "market":
                return self.send_json(handle_market_hit(self.body()))
            if m == "POST" and sub == "result":
                return self.send_json(handle_result(self.body()))
            if m == "POST" and sub == "alert":
                d = self.body()
                # stato della Web App (pausa, login, ricariche): solo nel registro, niente Telegram/APK,
                # anche se lo manda uno userscript vecchio
                S.log(d.get("message", "avviso dallo script"), "warn")
                return self.send_json({"ok": True})
            if m == "POST" and sub == "log":
                S.log(self.body().get("message", ""), "info")
                return self.send_json({"ok": True})
            if m == "POST" and sub == "club":
                return self.send_json(handle_club(self.body()))
            if m == "POST" and sub == "playerdb":
                rows = self.body().get("players", [])
                with S.lock:
                    S.db.executemany("INSERT OR REPLACE INTO playerdb(id, name, rating) VALUES(?,?,?)",
                                     [(int(r["id"]), r["name"], r.get("rating")) for r in rows])
                    S.db.commit()
                S.log(f"Database giocatori aggiornato: {len(rows)} voci")
                return self.send_json({"ok": True})
            if m == "GET" and sub == "commands":
                return self.send_json(self.take_commands(float(arg("wait", 20))))

        # ---------------- APK
        if p0 == "mobile":
            sub = parts[1] if len(parts) > 1 else ""
            if m == "GET" and sub == "poll":
                S.mobile["last_seen"] = time.time()
                since = int(arg("since", 0))
                S.wait(since, float(arg("wait", 25)))
                S.mobile["last_seen"] = time.time()
                after_alert = int(arg("alert_after", 0))
                versions = cached_card_versions()  # tipo di carta (TOTW, oro raro...) dalla cache, senza scaricare
                return self.send_json({
                    "version": S.version,
                    "server_version": updates.LOCAL_VERSION,  # l'APK avvisa se il server e' da aggiornare
                    "pending": S.proposals("p.status='pending' AND p.expires>?", (time.time(),), limit=20),
                    "recent": S.proposals("p.status!='pending'", limit=15),
                    "alerts": S.q("SELECT * FROM log WHERE level='alert' AND push=1 AND id>? ORDER BY id DESC LIMIT 10",
                                  (after_alert,)),
                    "script": {**S.script, "online": time.time() - S.script["last_seen"] < 45},
                    "settings": S.settings(),
                    "summary": profit_summary(),
                    "pnl": sales_pnl(),
                    "budget": S.budget(),
                    "scan": scan_snapshot(limit=SHORTLIST),
                    # ricerche specifiche (create in dashboard): avvio/risultati/segui dall'APK
                    "searches": searches_snapshot(limit=SHORTLIST),
                    # regola e auto effettivo: l'APK modifica margini e auto compra/vendi dei giocatori
                    "players": [{k: p[k] for k in ("id", "name", "rating", "last_price", "change_24h", "holdings",
                                                   "rule", "auto", "auto_timing", "target_sell", "targets",
                                                   "sim_open", "exec", "added_at", "my_cards", "sell_at",
                                                   "site")}
                                | {"card_version": versions.get(p["id"])}
                                for p in S.players()],
                    "sim": {"trades": S.sim_trades(15), "summary": S.sim_summary()},
                    # registro del server, come nella scheda Storico della dashboard
                    "log": S.q("SELECT ts, level, msg FROM log ORDER BY id DESC LIMIT 40"),
                })

        return self.send_json({"error": "endpoint sconosciuto"}, 404)

    def take_commands(self, wait):
        """Long-poll dello script: consegna le proposte approvate (una sola volta)."""
        end = time.time() + min(wait, 25)
        while True:
            if DRAIN.stopping.is_set():  # riavvio: nessun ordine consegnato a un server che sta per uscire
                return {"commands": []}
            with S.lock:
                rows = S.proposals("p.status='approved'", limit=10) if S.settings()["trading_enabled"] else []
                for r in rows:
                    S.db.execute("UPDATE proposals SET status='executing', updated=? WHERE id=?", (time.time(), r["id"]))
                S.db.commit()
            if rows:
                S.bump()
                for r in rows:
                    r["rule"] = S.rule(r["player_id"])
                    if r.get("search_id"):
                        # inserzione non piu' in memoria nello script: la ritrova con gli stessi filtri EA
                        sr = S.search(r["search_id"]) or {}
                        r["market"] = {"type": sr.get("item_type"), "filters": sr.get("ea_filters") or {}}
                    if r["kind"] == "sell":
                        # carte dello stesso giocatore legate ad altre posizioni: lo script non le usa come
                        # ripiego quando l'item_id della vendita non si trova piu' nella Web App
                        r["other_items"] = [x["item_id"] for x in S.q(
                            "SELECT DISTINCT item_id FROM trades WHERE player_id=? AND COALESCE(item_id,'')<>'' "
                            "AND item_id<>?", (r["player_id"], r.get("item_id") or ""))]
                return {"commands": rows}
            left = end - time.time()
            if left <= 0:
                return {"commands": []}
            with S.cond:
                S.cond.wait(min(left, 5))


CONFIG_LOCK = threading.Lock()


def load_config():
    os.makedirs(DATA, exist_ok=True)
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(16)
        save_config(cfg)
    return cfg


def save_config(values):
    """Aggiorna data/config.json (token di accesso, bot Telegram): resta sempre e solo in locale."""
    with CONFIG_LOCK:
        cfg = {}
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
        cfg.update(values)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)


WEB_APP_URL = "https://www.ea.com/ea-sports-fc/ultimate-team/web-app/"


def open_web_app():
    """Apre la Web App EA in Chrome (se manca, nel browser predefinito)."""
    roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for root in filter(None, roots):
        chrome = os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
        if os.path.isfile(chrome):
            try:
                subprocess.Popen([chrome, WEB_APP_URL], close_fds=True)
                return
            except OSError:
                break
    webbrowser.open(WEB_APP_URL)


def main():
    global S, TOKEN, STRICT, PUBLIC_URL, AUTO_UPDATE
    ap = argparse.ArgumentParser(description="A-Team FC Market server")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = raggiungibile da altre macchine")
    ap.add_argument("--public-url", default="",
                    help="indirizzo pubblico mostrato in dashboard (es. https://mioserver.it:8765). "
                         "Attiva anche il token obbligatorio da 127.0.0.1")
    ap.add_argument("--strict", action="store_true",
                    help="token obbligatorio anche da 127.0.0.1 (necessario dietro un reverse proxy)")
    ap.add_argument("--cert", help="certificato TLS (PEM, fullchain) per servire in HTTPS")
    ap.add_argument("--key", help="chiave privata TLS (PEM)")
    ap.add_argument("--no-auto-update", action="store_true",
                    help="non installare da solo gli aggiornamenti (solo avviso in dashboard)")
    ap.add_argument("--background", action="store_true",
                    help="finestra log nascosta: il server si gestisce dall'icona vicino all'orologio")
    ap.add_argument("--no-tray", action="store_true", help="senza icona nell'area di notifica")
    ap.add_argument("--no-web-app", action="store_true", help="all'avvio non aprire Chrome con la Web App EA")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):  # la console di Windows non deve mai bloccare il server
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    scheme = "https" if a.cert else "http"
    dashboard = f"{scheme}://127.0.0.1:{a.port}"
    if already_running(a.port):
        # secondo clic sul collegamento: il server c'e' gia', basta aprire la dashboard
        print(f"Server gia' avviato su questo PC: apro {dashboard}")
        webbrowser.open(dashboard)
        return
    PUBLIC_URL = a.public_url.rstrip("/")
    AUTO_UPDATE = not a.no_auto_update
    STRICT = a.strict or bool(PUBLIC_URL)
    cfg = load_config()
    TOKEN = cfg["token"]
    S = Store(DB_PATH)
    S.script["version"] = str(cfg.get("userscript_version") or "")
    threading.Thread(target=S.expire_loop, daemon=True).start()
    threading.Thread(target=repeat_loop, daemon=True).start()
    threading.Thread(target=site_price_loop, daemon=True).start()
    threading.Thread(target=blocked_prune_loop, daemon=True).start()
    threading.Thread(target=hist_loop, daemon=True).start()
    threading.Thread(target=search_players_backfill, daemon=True).start()
    threading.Thread(target=fix_watch_ea_ids, daemon=True).start()
    tg.configure(cfg.get("telegram_token"), cfg.get("telegram_chat_id"), cfg.get("telegram_branded"))
    tg.AVATAR_PATH = os.path.join(STATIC, "bot-avatar.jpg")
    tg.DECIDE, tg.STATUS_TEXT, tg.GET_PROPOSAL = telegram_decide, telegram_status, S.proposal
    tg.SAVE_CONFIG = lambda v: (save_config(v), S.bump())  # la dashboard vede subito il collegamento
    tg.LINK_BASE = PUBLIC_URL or next(iter(lan_urls(a.port)), "").replace("http", "https" if a.cert else "http", 1)
    tg.start()
    threading.Thread(target=UPD.loop, args=(on_update_checked,), daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    DRAIN.server = srv
    if a.cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(a.cert, a.key)
        # handshake nel thread della richiesta, non nel ciclo di accept
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    addresses = [PUBLIC_URL] if PUBLIC_URL else [u.replace("http", scheme, 1) for u in lan_urls(a.port)]
    print("=" * 60)
    print(f" A-Team FC Market server {updates.LOCAL_VERSION} (rev {updates.LOCAL_CODE})")
    print(f" Dati:       {DATA}")
    print(f" Dashboard:  {dashboard}")
    for u in addresses:
        print(f" Indirizzo:  {u}")
    print(f" Token:      {TOKEN}")
    print(f" Accesso:    {'token sempre obbligatorio' if STRICT else 'senza token da questo PC, token da altre macchine'}")
    behind_proxy = PUBLIC_URL.startswith("https://") and a.host in ("127.0.0.1", "localhost", "::1")
    if behind_proxy:
        print(" HTTPS:      dal proxy locale (Caddy), il server ascolta solo su questo PC")
    elif scheme == "http" and STRICT:
        print(" ATTENZIONE: senza --cert/--key il token viaggia in chiaro su internet.")
    print("=" * 60, flush=True)
    if not a.no_web_app and not os.environ.get("ATEAM_UPDATE_RESTART"):
        threading.Thread(target=open_web_app, daemon=True).start()
    if not a.no_tray:
        tray.start(title=f"A-Team FC Market server {updates.LOCAL_VERSION}", dashboard=dashboard,
                   address=next(iter(addresses), ""), token=TOKEN, data_dir=DATA,
                   icon_path=os.path.join(STATIC, "tray.png"), background=a.background,
                   on_quit=lambda: threading.Thread(target=srv.shutdown, daemon=True).start())
    try:
        srv.serve_forever()
        while DRAIN.stopping.is_set():  # riavvio da aggiornamento: l'uscita la fa os._exit dopo l'attesa
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
