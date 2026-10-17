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
    "search_delay_sec": 10,         # pausa minima tra due ricerche sul mercato
    "max_searches_per_hour": 150,   # tetto ricerche/ora (oltre lo script si ferma)
    # prezzo dai siti solo per i giocatori in fase acquisto (regola attiva o simulazione) o posseduti
    "price_check_every_min": 30,    # ogni quanto aggiornare il prezzo di quei giocatori
    # prezzi watchlist da Futbin + fut.gg + EasySBC (server); la Web App controlla solo come ripiego
    "site_prices": True,
    "site_spread_max_pct": 15,      # oltre questa differenza tra le fonti il prezzo si segna come incerto
    "stop_loss_pct": 7.5,           # carta comprata: media dei siti sotto l'acquisto di tanto -> si vende (0 = spento)
    "stop_loss_enabled": True,      # interruttore dello stop loss (scheda Stato), la percentuale resta salvata
    "snipe_scan_enabled": True,     # cerca occasioni sotto il max_buy delle regole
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
    # rendimento netto (tassa EA inclusa) = profitto / acquisto. Prezzo minimo della ricerca =
    # profitto minimo / TOP; sotto BASE la carta e' fuori parametri
    "scan_roi_top_pct": 10.0,
    "scan_roi_base_pct": 5.0,
    "scan_top": 100,                # carte analizzate dalla ricerca candidati (classificate, short list di 10)
    "scan_auto_every_h": 4,         # ricerca candidati automatica ogni N ore (0 = solo a mano)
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
    # mercato salito troppo dai target: comprerebbe solo con un crollo improvviso, e la rivendita non renderebbe
    "rise_stop_pct": 10,            # ferma la fase acquisto se il mercato sale di questa % da quando i target sono fissati (0 = no)
    # stesso avviso o proposta per lo stesso giocatore gia' notificato: niente nuova notifica (APK, Telegram)
    # per tante ore, salvo prezzo migliore; resta nel registro e tra le proposte (0 = notifica sempre)
    "notify_repeat_hours": 24,
    # ciclo settimanale (regole con "Ciclo settimanale"): le carte Heroes/TOTW gia' uscite da una settimana
    # toccano il minimo tra mercoledi' notte e giovedi' mattina e risalgono verso la Weekend League.
    # Giorni 0 = lunedi' ... 6 = domenica, ore locali del server.
    "cycle_buy_day": 2,             # finestra acquisto: mercoledi'
    "cycle_buy_hour": 22,           # dalle 22:00
    "cycle_buy_hours": 10,          # per 10 ore (fino a giovedi' 08:00)
    "cycle_sell_day": 5,            # finestra vendita: sabato
    "cycle_sell_hour": 10,          # dalle 10:00
    "cycle_sell_hours": 2,          # per 2 ore; nell'ultima ora si vende al prezzo del momento se in utile
    "cycle_rise_pct": 8.0,          # rialzo atteso senza storico sufficiente (lordo, prima della tassa)
    "cycle_min_profit": 1500,       # profitto netto minimo per scambio del ciclo
    # storico orario Futbin delle carte trovate dalle ricerche e della watchlist (serve a validare il ciclo)
    "hist_enabled": True,
    "hist_every_h": 12,             # ogni carta si riscarica ogni N ore (Futbin da' gli ultimi 7 giorni)
    "hist_max_cards": 120,          # carte seguite al massimo (le viste piu' di recente)
    "opplog_days": 180,             # registro occasioni: giorni conservati
}

def max_single(st):
    """Tetto per singolo acquisto; 0 = nessuno oltre il max totale (collegato o cifra 0)."""
    return 0 if st["max_buy_linked"] else st["max_coins_per_buy"]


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
    simulate INTEGER DEFAULT 0, auto_timing INTEGER DEFAULT -1);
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
CREATE TABLE IF NOT EXISTS hist(futbin_id INTEGER, ts INTEGER, price INTEGER, PRIMARY KEY(futbin_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS opp_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, player_id INTEGER, futbin_id INTEGER, name TEXT,
    revision TEXT, price INTEGER, sell INTEGER, profit INTEGER, ok INTEGER, reason TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS ix_opp ON opp_log(kind, ts);
CREATE TABLE IF NOT EXISTS sim_trades(
    id INTEGER PRIMARY KEY AUTOINCREMENT, player_id INTEGER, trade_id TEXT, status TEXT,
    buy_ts REAL, buy_price INTEGER, sell_price INTEGER, sold_ts REAL, profit INTEGER);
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
OPTIONS_TTL = 12 * 3600  # valori dei filtri (campionati, versioni...) riletti da Futbin dopo 12 ore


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
        if "source" not in {r[1] for r in self.db.execute("PRAGMA table_info(prices)")}:
            self.db.execute("ALTER TABLE prices ADD COLUMN source TEXT DEFAULT 'webapp'")
        if "futbin_id" not in {r[1] for r in self.db.execute("PRAGMA table_info(players)")}:
            self.db.execute("ALTER TABLE players ADD COLUMN futbin_id INTEGER")  # trovato in automatico
        if "stop_loss" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            self.db.execute("ALTER TABLE proposals ADD COLUMN stop_loss INTEGER DEFAULT 0")  # vendita in perdita
        if "silent" not in {r[1] for r in self.db.execute("PRAGMA table_info(proposals)")}:
            self.db.execute("ALTER TABLE proposals ADD COLUMN silent INTEGER DEFAULT 0")  # gia' notificata: niente push
        # 1.8.35: controllo prezzi da 15 a 30 minuti (ora solo giocatori in acquisto); una volta sola
        if not self.db.execute("SELECT 1 FROM settings WHERE key='_mig_check30'").fetchone():
            self.db.execute("UPDATE settings SET value='30' WHERE key='price_check_every_min' AND value='15'")
            self.db.execute("INSERT INTO settings(key, value) VALUES('_mig_check30', 'true')")
        self.db.commit()
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.version = 1
        self.script = {"last_seen": 0, "coins": None, "searches_hour": 0, "status": "", "paused_reason": ""}
        self.mobile = {"last_seen": 0}
        self.holdings = {}  # player_id -> numero carte possedute (da tradepile/unassigned)
        self.site = {}  # player_id -> ultimo prezzo di consenso dei siti (site_prices.consensus)
        self.site_warn = {}  # player_id -> perche' il prezzo dei siti e' incerto o manca (solo avviso)
        self.futbin_miss = {}  # player_id -> ora dell'ultima ricerca dell'ID Futbin andata a vuoto
        self.scan = new_run()
        self.runs = {}  # id ricerca specifica -> stato come self.scan
        self.options = {"ts": 0, "data": None}
        self.started_at = time.time()

    # ---- ricerche specifiche
    def search(self, sid):
        r = self.q("SELECT * FROM searches WHERE id=?", (sid,), one=True)
        if r:
            r["filters"] = json.loads(r["filters"] or "{}")
        return r

    def searches(self):
        out = self.q("SELECT * FROM searches ORDER BY id")
        for r in out:
            r["filters"] = json.loads(r["filters"] or "{}")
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
            while self.version <= since:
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
        self.x("INSERT INTO log(ts, level, msg) VALUES(?,?,?)", (time.time(), level, msg))
        print(time.strftime("%H:%M:%S"), level.upper(), msg, flush=True)
        if level == "alert" and notify:
            tg.notify_alert(msg)
        self.bump()

    # ---- settings
    def settings(self):
        s = dict(DEFAULT_SETTINGS)
        for r in self.q("SELECT key, value FROM settings"):
            if r["key"] in s:
                s[r["key"]] = json.loads(r["value"])
        return s

    def set_settings(self, data):
        for k, v in data.items():
            if k not in DEFAULT_SETTINGS:
                continue
            ref = DEFAULT_SETTINGS[k]
            if isinstance(ref, bool):
                v = bool(v)
            elif isinstance(ref, float):
                v = round(float(v), 2)
            else:
                v = int(v)
            if k in ("reserve_pct", "scan_buy_pct", "scan_sell_pct", "scan_max_drop_7d", "rise_stop_pct"):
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
            if k in ("scan_roi_top_pct", "scan_roi_base_pct"):
                v = max(0.5, min(100.0, v))
            if k == "scan_top":
                v = max(1, min(100, v))
            if k == "scan_auto_every_h":
                v = max(0, min(72, v))
            if k == "price_check_every_min":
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
                     "auto_buy": AUTO_INHERIT, "auto_sell": AUTO_INHERIT, "simulate": 0,
                     "auto_timing": AUTO_INHERIT, "cycle": 0}

    def save_rule(self, r):
        self.x("INSERT OR REPLACE INTO rules(player_id, enabled, max_buy, sell_price, min_profit, max_holding,"
               " list_duration, auto_buy, auto_sell, simulate, auto_timing, cycle) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (int(r["player_id"]), int(bool(r["enabled"])), int(r["max_buy"] or 0), int(r["sell_price"] or 0),
                int(r["min_profit"] or 0), int(r["max_holding"] or 0), int(r["list_duration"] or 3600),
                auto_value(r.get("auto_buy")), auto_value(r.get("auto_sell")), int(bool(r.get("simulate"))),
                timing_value(r.get("auto_timing")), int(bool(r.get("cycle")))))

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

    def last_price(self, pid):
        return self.q("SELECT price, ts, listings, source FROM prices WHERE player_id=? ORDER BY ts DESC LIMIT 1",
                      (pid,), one=True)

    def price_at(self, pid, ts):
        return self.q("SELECT price, ts FROM prices WHERE player_id=? AND ts<=? ORDER BY ts DESC LIMIT 1",
                      (pid, ts), one=True)

    def target_sell(self, pid, rule):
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
        return bool(rule["enabled"] or rule["simulate"] or self.holdings.get(pid) or self.sim_open(pid))

    def players(self):
        out = []
        now = time.time()
        for p in self.q("SELECT * FROM players ORDER BY name"):
            lp = self.last_price(p["id"])
            old = self.price_at(p["id"], now - 86400)
            ch = None
            if lp and old and old["price"]:
                ch = round((lp["price"] - old["price"]) / old["price"] * 100, 2)
            rule = self.rule(p["id"])
            p.update({
                "last_price": lp["price"] if lp else None,
                "last_ts": lp["ts"] if lp else None,
                "listings": lp["listings"] if lp else None,
                "price_source": lp["source"] if lp else None,
                "site": self.site.get(p["id"]),
                "site_warn": self.site_warn.get(p["id"]),
                "buy_signal": buy_signal(p["id"], rule),
                "change_24h": ch,
                "rule": rule,
                "target_sell": self.target_sell(p["id"], rule),
                "auto": {"buy": self.is_auto("buy", rule), "sell": self.is_auto("sell", rule)},
                "auto_timing": self.auto_timing_info(p["id"], rule),
                "holdings": self.holdings.get(p["id"], 0),
                "targets": self.target_state(p["id"]),
                "sim_open": self.sim_open(p["id"]),
            })
            out.append(p)
        return out

    def budget(self):
        """Crediti utilizzabili: crediti Web App x (1 - riserva) meno gli acquisti in corso."""
        st = self.settings()
        coins = self.script.get("coins")
        committed = self.q("SELECT COALESCE(SUM(price),0) s FROM proposals WHERE kind='buy' "
                           "AND status IN ('pending','approved','executing')", one=True)["s"]
        out = {"coins": coins, "reserve_pct": st["reserve_pct"], "committed": committed,
               "min_trade_profit": st["min_trade_profit"], "available": None, "reserve": None,
               "max_single": max_single(st), "max_buy_linked": st["max_buy_linked"]}
        if coins is not None:
            out["reserve"] = int(coins * st["reserve_pct"] / 100)
            out["available"] = max(0, int(coins) - out["reserve"] - committed)
        return out

    def spent_today(self):
        t = time.localtime()
        midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
        r = self.q("SELECT COALESCE(SUM(price),0) s FROM trades WHERE kind='buy' AND ts>=?", (midnight,), one=True)
        return r["s"]

    # ---- proposals
    def proposal(self, pid):
        p = self.q("SELECT p.*, pl.name, pl.rating FROM proposals p LEFT JOIN players pl ON pl.id=p.player_id "
                   "WHERE p.id=?", (pid,), one=True)
        return p

    def proposals(self, where="1=1", args=(), limit=50):
        return self.q("SELECT p.*, pl.name, pl.rating FROM proposals p LEFT JOIN players pl ON pl.id=p.player_id "
                      f"WHERE {where} ORDER BY p.id DESC LIMIT ?", (*args, limit))

    def create_proposal(self, kind, player_id, price, sell_price, trade_id=None, item_id=None,
                        ttl=90, parent_id=None, message="", auto=False, stop_loss=False):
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
                     " item_id, created, expires, updated, message, parent_id, stop_loss, silent)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (kind, player_id, status, price, sell_price, profit, trade_id, item_id,
                      now, now + ttl, now, message, parent_id, int(stop_loss), int(silent)))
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

    def expire_loop(self):
        while True:
            time.sleep(3)
            now = time.time()
            rows = self.q("SELECT id FROM proposals WHERE status='pending' AND expires<?", (now,))
            # comandi approvati ma mai ritirati dallo script entro 2 minuti
            stale = self.q("SELECT id FROM proposals WHERE status='approved' AND updated<?", (now - 120,))
            for r in rows:
                self.set_status(r["id"], "expired")
            for r in stale:
                self.set_status(r["id"], "failed", "Script non raggiungibile: comando non eseguito")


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
OPP_COLS = ("id", "ts", "kind", "player_id", "futbin_id", "name", "revision", "price", "sell", "profit", "ok",
            "reason", "data")
OPP_KINDS = {"scan": "risultato di una ricerca", "listing": "inserzione segnalata dallo script",
             "target": "cambio di stato dei target", "cycle": "decisione del ciclo settimanale",
             "trade": "operazione eseguita o fallita", "sold": "vendita conclusa"}


def opp(kind, player_id=None, futbin_id=None, name=None, revision=None, price=None, sell=None, profit=None,
        ok=None, reason="", **data):
    """Registro occasioni, per analizzarle in futuro e trovare o modificare strategie: ogni risultato di
    ricerca, inserzione segnalata, cambio di stato dei target, decisione del ciclo e operazione."""
    try:
        S.x("INSERT INTO opp_log(ts, kind, player_id, futbin_id, name, revision, price, sell, profit, ok, reason, data)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), kind, player_id, futbin_id, name, revision, price, sell, profit,
             None if ok is None else int(bool(ok)), reason or "",
             json.dumps(data, ensure_ascii=False) if data else None))
    except sqlite3.Error as e:  # il registro non deve mai bloccare la compravendita
        print("opp_log:", e, flush=True)


def opp_rows(kind=None, days=30, limit=50000):
    since = time.time() - max(0.01, float(days)) * 86400
    if kind:
        return S.q("SELECT * FROM opp_log WHERE kind=? AND ts>=? ORDER BY id DESC LIMIT ?", (kind, since, limit))
    return S.q("SELECT * FROM opp_log WHERE ts>=? ORDER BY id DESC LIMIT ?", (since, limit))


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
            ea = futbin_scan.ea_id_from_page(f.get(f"/{futbin_scan.VERSION}/player/{card['futbin_id']}/"
                                                   f"{futbin_scan.card_slug(card)}"))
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


def hist_loop():
    """Storico orario Futbin: una carta alla volta, quando Futbin e' libero (le ricerche hanno la precedenza).
    Pulisce anche il registro occasioni piu' vecchio di opplog_days."""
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
                S.x("DELETE FROM opp_log WHERE ts<?", (time.time() - st["opplog_days"] * 86400,))
                S.x("DELETE FROM hist WHERE ts<?", (int(time.time() - 400 * 86400),))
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
    for c in S.q("SELECT * FROM hist_cards ORDER BY last_seen DESC"):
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
                      "followed": rule is not None, "cycle": bool(rule and rule.get("cycle")),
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
    held = S.holdings.get(pid, 0) if rule["enabled"] else S.sim_open(pid)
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
    """Mette in watchlist una carta dello storico con la regola del ciclo settimanale."""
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
    S.save_rule({**S.rule(pid), "enabled": 0 if simulate else 1, "simulate": 1 if simulate else 0, "cycle": 1,
                 "min_profit": st["cycle_min_profit"], "max_holding": 1, "list_duration": 10800})
    prefetch_card(pid)
    _cycle_cache["data"] = None
    monitor_targets(pid, notify=False)
    S.log(f"📅 Segui col ciclo settimanale {name} ({pid}){' in simulazione' if simulate else ''}"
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
        opp("listing", player_id=pid, name=player_label(pid), price=bin_, sell=sell,
            profit=net_after_tax(sell) - bin_ if sell else None,
            ok=bool(res.get("created") or res.get("simulated")), reason=res.get("reason") or ("auto" if res.get("auto") else "proposta"),
            trade_id=str(d.get("trade_id")), max_buy=rule["max_buy"], cycle=bool(rule.get("cycle")),
            simulate=bool(rule.get("simulate")), expires_in=d.get("expires_in"),
            market=(S.last_price(pid) or {}).get("price"))
    return res


def player_label(pid):
    return (S.q("SELECT name FROM players WHERE id=?", (pid,), one=True) or {}).get("name")


def _handle_opportunity(d):
    pid = int(d["player_id"])
    bin_ = int(d["bin"])
    trade_id = str(d["trade_id"])
    st = S.settings()
    rule = S.rule(pid)
    player = S.q("SELECT * FROM players WHERE id=?", (pid,), one=True)
    if not player:
        return {"created": False, "reason": "giocatore non in watchlist"}
    sim = bool(rule.get("simulate"))  # simulazione: stessi controlli, nessun acquisto vero
    if not rule["enabled"] and not sim:
        return {"created": False, "reason": "regola disattivata"}
    if rule.get("cycle") and cycle_phase(st) != "buy":
        return {"created": False, "reason": "ciclo settimanale: fuori dalla finestra di acquisto"}
    if bin_ > rule["max_buy"]:
        return {"created": False, "reason": "sopra max_buy"}
    if max_single(st) and bin_ > max_single(st):
        return {"created": False, "reason": "sopra max_coins_per_buy"}
    if not sim and S.spent_today() + bin_ > st["daily_spend_limit"]:
        return {"created": False, "reason": "limite spesa giornaliero"}
    if (S.sim_open(pid) if sim else S.holdings.get(pid, 0)) >= rule["max_holding"]:
        return {"created": False, "reason": "gia' in possesso max_holding" + (" (simulazione)" if sim else "")}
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
    sell = S.target_sell(pid, rule)
    if not sell:
        return {"created": False, "reason": "prezzo di vendita sconosciuto"}
    profit = net_after_tax(sell) - bin_
    if profit < rule["min_profit"]:
        return {"created": False, "reason": f"profitto {profit} < minimo {rule['min_profit']}"}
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
    if auto:
        S.log(f"Acquisto automatico #{prop}: {player['name']} a {bin_} (vendita {sell}, profitto ~{profit})", "alert")
    else:
        extra = f" [{timing_msg}]" if timing_msg else ""
        S.log(f"Occasione: {player['name']} a {bin_} (vendita {sell}, profitto ~{profit}) -> proposta #{prop}{extra}",
              "info" if S.proposal(prop)["silent"] else "alert", notify=False)
    return {"created": True, "proposal_id": prop, "auto": auto}


def simulate_buy(player, trade_id, price, sell, profit):
    """Simulazione: registra l'acquisto che si farebbe (e la messa in vendita al prezzo della regola) e avvisa."""
    sid = S.x("INSERT INTO sim_trades(player_id, trade_id, status, buy_ts, buy_price, sell_price) VALUES(?,?,?,?,?,?)",
              (player["id"], trade_id, "listed", time.time(), price, sell))
    opp("trade", player_id=player["id"], name=player["name"], price=price, sell=sell, profit=profit, ok=True,
        reason="acquisto simulato", sim_id=sid)
    S.log(f"🧪 Simulazione: comprerei {player['name']} a {price} e lo metterei in vendita a {sell} "
          f"(profitto ~{profit}) [#{sid}]", "alert", key=f"sim_buy:{player['id']}")
    return {"created": False, "simulated": True, "sim_id": sid, "reason": "simulazione"}


def check_sim_sales(pid, price):
    """Una carta simulata in vendita a S si considera venduta quando il prezzo minimo del mercato arriva a S
    o sopra: la nostra inserzione sarebbe la piu' economica. Col ciclo settimanale solo nella finestra di
    vendita; nell'ultima ora della finestra si vende al prezzo del momento se in utile."""
    rule = S.rule(pid)
    last_hour = False
    if rule.get("cycle"):
        st = S.settings()
        if cycle_phase(st) != "sell":
            return
        last_hour = market_cycle.hours_left(time.time(), *cycle_windows(st)[1]) <= 1
    for t in S.q("SELECT * FROM sim_trades WHERE player_id=? AND status='listed'", (pid,)):
        if t["sell_price"] <= price:
            sold_at = t["sell_price"]
        elif last_hour and net_after_tax(round_price(price)) > t["buy_price"]:
            sold_at = round_price(price)
            S.x("UPDATE sim_trades SET sell_price=? WHERE id=?", (sold_at, t["id"]))
            t["sell_price"] = sold_at
        else:
            continue
        profit = net_after_tax(sold_at) - t["buy_price"]
        S.x("UPDATE sim_trades SET status='sold', sold_ts=?, profit=? WHERE id=?", (time.time(), profit, t["id"]))
        name = (S.q("SELECT name FROM players WHERE id=?", (pid,), one=True) or {}).get("name") or pid
        hours = (time.time() - t["buy_ts"]) / 3600
        S.log(f"🧪 Simulazione: venderei {name} a {t['sell_price']} (comprato a {t['buy_price']}, "
              f"profitto netto {profit}, dopo {hours:.1f} h) [#{t['id']}]", "alert", key=f"sim_sell:{pid}")
        opp("sold", player_id=pid, name=name, price=t["buy_price"], sell=t["sell_price"], profit=profit, ok=profit > 0,
            reason="simulazione", hours=round(hours, 1), cycle=bool(rule.get("cycle")))


TARGET_SELL_SLACK = 0.02  # vendita fino al 2% sopra il minimo atteso: sulle carte liquide si vende comunque


def monitor_targets(pid, notify=True):
    """Controlla i target di un giocatore in fase acquisto (regola attiva o simulazione) con l'ultimo prezzo
    della Web App e il calo atteso. Se il mercato scende abbassa vendita e max acquisto (auto_retarget),
    tenendo il profitto minimo; non li alza mai da solo: un rialzo e' spesso temporaneo (es. prima della WL).
    Se il mercato sale di rise_stop_pct da quando i target sono fissati, ferma la fase acquisto e avvisa: il max
    acquisto scatterebbe solo con un crollo improvviso, quando la rivendita e' a rischio. Si riattiva a mano.
    Avvisa (notify) anche quando la carta smette di essere conveniente."""
    pid = int(pid)
    rule = S.rule(pid)
    prev = S.target_state(pid) or {}
    if not (rule["enabled"] or rule.get("simulate")):
        if prev.get("status") != "stopped":  # lo stop automatico resta visibile finche' non si riattiva
            S.x("DELETE FROM targets WHERE player_id=?", (pid,))
        return None
    name = player_label(pid) or pid
    if rule.get("cycle"):  # ciclo settimanale: niente calo atteso ne' stop per rialzo, i target li fissa il ciclo
        out = cycle_targets(pid, rule, prev, name)
        target_transition(pid, name, prev, out)
        S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), out["checked"]))
        return out
    st = S.settings()
    now = time.time()
    out = {"checked": now, "status": "ok", "note": "", "phase": market_drift.wl_phase(now),
           "changed": prev.get("changed")}
    lp = S.last_price(pid)
    if not lp or not lp["price"]:
        out.update(status="no_price", note="in attesa del primo prezzo (siti o Web App)")
    else:
        market = lp["price"]
        exp = S.expected_price(pid, market)
        out.update(market=market, price_ts=lp["ts"], expected=exp["price"], pct_day=exp["pct_day"],
                   measured_pct_day=exp["measured_pct_day"])
        sell = S.target_sell(pid, rule)
        new_sell = sell
        if rule["sell_price"]:
            ceiling = round_price(min(market, exp["price"]) * (1 + TARGET_SELL_SLACK))
            new_sell = min(sell, ceiling)
        raw_buy = net_after_tax(new_sell) - rule["min_profit"] if new_sell else 0
        new_buy = rule["max_buy"]
        if rule["max_buy"] and new_sell:
            new_buy = min(rule["max_buy"], round_price(max(raw_buy, 150)))
        out.update(sell=new_sell, max_buy=new_buy)
        changed = new_sell != sell or new_buy != rule["max_buy"]
        if changed and st["auto_retarget"]:
            S.save_rule({**rule, "sell_price": new_sell if rule["sell_price"] else 0, "max_buy": new_buy})
            out["changed"] = now
            what = [f"vendita {sell} → {new_sell}" if new_sell != sell else "",
                    f"max acquisto {rule['max_buy']} → {new_buy}" if new_buy != rule["max_buy"] else ""]
            S.log(f"Target {name} adeguati al mercato ({market}, atteso {exp['pct_day']}%/giorno): "
                  + ", ".join(w for w in what if w))
        elif changed:
            out.update(status="stale", note=f"target da rivedere: vendita {new_sell}, max acquisto {new_buy}")
        if new_sell and (raw_buy < 150 or (new_buy and new_buy < market * 0.5)):
            out.update(status="unprofitable",
                       note=f"non conveniente: col mercato a {market} e calo atteso {exp['pct_day']}%/giorno "
                            f"il profitto minimo {rule['min_profit']} non si raggiunge")
        elif sell and market > sell * 1.10:
            out.update(status="rising", note=f"prezzo salito a {market}, sopra la vendita {sell}: "
                                             "valuta di alzare i target (non cambiano da soli)")
        # mercato di riferimento: quello di quando i target sono stati fissati (o riattivati a mano dopo uno stop)
        same = prev.get("max_buy") == new_buy and prev.get("sell") == new_sell and prev.get("status") != "stopped"
        base = prev.get("base_market") if same and prev.get("base_market") else market
        rise = round((market - base) / base * 100, 1)
        out.update(base_market=base, rise_pct=rise)
        stop_pct = st["rise_stop_pct"]
        if stop_pct and new_buy and rise >= stop_pct:
            sim_only = not rule["enabled"]
            S.save_rule({**S.rule(pid), "enabled": 0, "simulate": 0})
            for pr in S.q("SELECT id FROM proposals WHERE player_id=? AND kind='buy' AND status='pending'", (pid,)):
                S.set_status(pr["id"], "rejected", "fase acquisto fermata: prezzo salito")
            drop = round((market - new_buy) / market * 100)
            out.update(status="stopped",
                       note=f"fase acquisto fermata: mercato salito a {market} (+{rise}% da {base}), per comprare "
                            f"a {new_buy} servirebbe un crollo improvviso del {drop}%, con la rivendita a {new_sell} "
                            "a rischio. Rivedi i target e riattiva a mano")
            S.log(f"{'🧪 ' if sim_only else ''}⛔ {name}: {out['note']}", "alert")
        if now - lp["ts"] > max(3 * st["price_check_every_min"] * 60, 3600):
            out["note"] = (out["note"] + " · " if out["note"] else "") + "prezzo non aggiornato (monitoraggio fermo?)"
    target_transition(pid, name, prev, out)
    S.x("INSERT OR REPLACE INTO targets(player_id, data, updated) VALUES(?,?,?)", (pid, json.dumps(out), now))
    if notify and out["status"] == "unprofitable" and prev.get("status") != "unprofitable":
        S.log(f"Target {name}: {out['note']}", "alert", key=f"unprofitable:{pid}")
    return out


def site_levels(pid):
    """Prezzi dei siti utili ai segnali: ogni fonte e la media di consenso, se l'ultimo controllo e' recente."""
    r = S.site.get(pid)
    if not r or not r.get("price"):
        return []
    fresh = max(2 * S.settings()["price_check_every_min"] * 60, 3600)
    if time.time() - r.get("ts", 0) > fresh:
        return []
    return [int(v) for v in (r.get("prices") or {}).values() if v] + [int(r["price"])]


def buy_signal(pid, rule=None):
    """La Web App cerca inserzioni solo quando un sito (o la media) e' al max acquisto o sotto."""
    rule = rule or S.rule(pid)
    if not (rule["enabled"] or rule.get("simulate")) or not rule["max_buy"]:
        return False
    if rule.get("cycle") and cycle_phase() != "buy":
        return False
    levels = site_levels(pid)
    return bool(levels) and min(levels) <= rule["max_buy"]


def check_sell_signal(pid):
    """Carte comprate da qui e non ancora in vendita: quando un sito (o la media) arriva al prezzo di vendita
    nasce la proposta di vendita. Prima di mettere in vendita lo script controlla il prezzo reale.
    Stop loss: se la media dei siti scende sotto l'acquisto di stop_loss_pct si vende al prezzo reale."""
    items = S.q("SELECT t.item_id, t.price, t.proposal_id FROM trades t WHERE t.kind='buy' AND t.player_id=? "
                "AND COALESCE(t.item_id,'')<>'' "
                "AND NOT EXISTS(SELECT 1 FROM trades x WHERE x.item_id=t.item_id AND x.kind IN ('list','sold')) "
                "AND NOT EXISTS(SELECT 1 FROM proposals p WHERE p.kind='sell' AND p.item_id=t.item_id "
                "AND p.status IN ('pending','approved','executing','done'))", (pid,))
    if not items:
        return []
    levels = site_levels(pid)
    if not levels:
        return []
    rule = S.rule(pid)
    st = S.settings()
    sell = S.target_sell(pid, rule)
    mean = levels[-1]  # media di consenso: lo stop loss non scatta per una sola fonte sballata
    name = player_label(pid) or pid
    cyc = bool(rule.get("cycle"))
    sell_ok = not cyc or cycle_phase(st) == "sell"
    last_hour = cyc and sell_ok and market_cycle.hours_left(time.time(), *cycle_windows(st)[1]) <= 1
    out = []
    for it in items:
        price_out = sell
        if sell and max(levels) >= sell and sell_ok:
            stop = False
        elif last_hour and it["price"] and net_after_tax(round_price(mean)) > it["price"]:
            stop = False  # ciclo, ultima ora della finestra: si vende al prezzo del momento, in utile
            price_out = round_price(mean)
        elif st["stop_loss_enabled"] and st["stop_loss_pct"] > 0 and it["price"] and mean <= it["price"] * (1 - st["stop_loss_pct"] / 100):
            stop = True
        else:
            continue
        auto = S.is_auto("sell", rule)
        timing_msg = ""
        if stop:
            price = round_price(mean)
            sp = S.create_proposal("sell", pid, it["price"], price, item_id=it["item_id"],
                                   ttl=st["sell_proposal_ttl_sec"], parent_id=it["proposal_id"], auto=auto,
                                   stop_loss=True, message=f"stop loss {st['stop_loss_pct']}%")
            S.log(f"Stop loss {name}: siti a {mean}, comprato a {it['price']} (-{st['stop_loss_pct']}%). "
                  f"{'Vendita automatica' if auto else 'Proposta vendita'} #{sp} al prezzo reale (circa {price})",
                  "info" if S.proposal(sp)["silent"] else "alert")
            out.append(sp)
            continue
        if auto:
            allow, timing_msg = auto_timing_allows("sell", pid, price=sell)
            if not allow:
                auto = False
        sp = S.create_proposal("sell", pid, it["price"], price_out, item_id=it["item_id"],
                               ttl=st["sell_proposal_ttl_sec"], parent_id=it["proposal_id"], auto=auto,
                               message=timing_msg if timing_msg and not auto else
                               ("ciclo: fine finestra, prezzo del momento" if price_out != sell else ""))
        if auto:
            S.log(f"Siti a {max(levels)}: {name} in vendita automatica #{sp} a {price_out}", "alert")
        else:
            extra = f" [{timing_msg}]" if timing_msg else ""
            S.log(f"Siti a {max(levels)}: proposta vendita #{sp} {name} a {price_out}{extra}",
                  "info" if S.proposal(sp)["silent"] else "alert", notify=False)
        out.append(sp)
    return out


def handle_result(d):
    prop = S.proposal(int(d["proposal_id"]))
    if not prop:
        return {"ok": False}
    ok = bool(d.get("ok"))
    msg = d.get("message") or ""
    name = prop.get("name") or prop["player_id"]
    opp("trade", player_id=prop["player_id"], name=name, price=prop["price"], sell=d.get("sell_price") or prop["sell_price"],
        profit=prop.get("expected_profit"), ok=ok, reason=f"{prop['kind']} {'eseguito' if ok else 'fallito'}",
        message=msg, proposal_id=prop["id"], stop_loss=bool(prop.get("stop_loss")))
    if not ok:
        S.set_status(prop["id"], "failed", msg)
        S.log(f"#{prop['id']} {prop['kind']} {name} fallito: {msg}", "alert",
              key=f"failed:{prop['kind']}:{prop['player_id']}")
        return {"ok": True}
    item_id = str(d.get("item_id") or prop.get("item_id") or "")
    S.set_status(prop["id"], "done", msg or "eseguito", item_id=item_id)
    if prop["kind"] == "buy":
        S.x("INSERT INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
            (time.time(), "buy", prop["player_id"], prop["price"], item_id, prop["id"]))
        S.holdings[prop["player_id"]] = S.holdings.get(prop["player_id"], 0) + 1
        sell = S.target_sell(prop["player_id"], S.rule(prop["player_id"])) or prop["sell_price"]
        S.log(f"Comprato {name} a {prop['price']}. In vendita a {sell} quando i siti ci arrivano", "alert")
        check_sell_signal(prop["player_id"])
    else:
        listed = int(d.get("sell_price") or prop["sell_price"])  # stop loss: prezzo reale scelto dallo script
        if listed != prop["sell_price"]:
            S.set_status(prop["id"], "done", sell_price=listed,
                         expected_profit=net_after_tax(listed) - (prop["price"] or 0))
        S.x("INSERT INTO trades(ts, kind, player_id, price, item_id, proposal_id) VALUES(?,?,?,?,?,?)",
            (time.time(), "list", prop["player_id"], listed, item_id, prop["id"]))
        S.log(f"Messo in vendita {name} a {listed}", "info")
    return {"ok": True}


def handle_heartbeat(d):
    S.script.update({
        "last_seen": time.time(),
        "coins": d.get("coins"),
        "searches_hour": d.get("searches_hour", 0),
        "status": d.get("status", ""),
        "paused_reason": d.get("paused_reason", ""),
    })
    # gli userscript fino alla 1.2.0 non riferiscono la versione: "0" = installato ma vecchio
    script_ver = str(d.get("script_version") or "0")[:20]
    if script_ver != S.script.get("version"):
        S.script["version"] = script_ver
        save_config({"userscript_version": script_ver})  # dopo un riavvio si sa ancora se c'è e quale
    if isinstance(d.get("holdings"), dict):
        S.holdings = {int(k): int(v) for k, v in d["holdings"].items()}
    if isinstance(d.get("sold"), list):
        # vendite concluse rilevate nella lista trasferimenti
        for s in d["sold"]:
            iid = str(s.get("item_id"))
            if not S.q("SELECT id FROM trades WHERE kind='sold' AND item_id=?", (iid,), one=True):
                S.x("INSERT INTO trades(ts, kind, player_id, price, item_id) VALUES(?,?,?,?,?)",
                    (time.time(), "sold", int(s.get("player_id") or 0), int(s.get("price") or 0), iid))
                # avviso solo per le carte comprate/messe in vendita da qui: aggiungere in watchlist un
                # giocatore gia' venduto a mano non deve notificare niente
                ours = S.q("SELECT id FROM trades WHERE kind IN ('buy','list') AND item_id=?", (iid,), one=True)
                bought = S.q("SELECT price FROM trades WHERE kind='buy' AND item_id=?", (iid,), one=True)
                sp = int(s.get("price") or 0)
                opp("sold", player_id=int(s.get("player_id") or 0) or None, name=player_label(int(s.get("player_id") or 0)),
                    price=(bought or {}).get("price"), sell=sp,
                    profit=net_after_tax(sp) - bought["price"] if bought else None,
                    ok=(net_after_tax(sp) - bought["price"] > 0) if bought else None, reason="vendita conclusa",
                    item_id=iid, ours=bool(ours))
                S.log(f"Venduto item {iid} a {s.get('price')}", "alert" if ours else "info")
    site_on = S.settings()["site_prices"]
    # webapp_check: con i prezzi dai siti attivi la Web App non cerca mai prezzi, solo compravendita
    # (gli script fino alla 1.2.6 lo ignorano e controllano sempre)
    players = [{"id": p["id"], "name": p["name"], "rating": p["rating"], "rule": S.rule(p["id"]),
                "last_price": (S.last_price(p["id"]) or {}).get("price"),
                "last_ts": (S.last_price(p["id"]) or {}).get("ts"),
                "webapp_check": S.price_watched(p["id"]) and not site_on,
                # ricerca occasioni nella Web App solo quando i siti sono al max acquisto (a siti spenti: sempre)
                "buy_signal": buy_signal(p["id"]) if site_on else True}
               for p in S.q("SELECT * FROM players")]
    has_db = S.q("SELECT COUNT(*) c FROM playerdb", one=True)["c"] > 0
    return {"settings": S.settings(), "players": players, "need_playerdb": not has_db,
            "script": userscript_info()}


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
    out["top_count"] = sum(1 for r in run["results"] if r.get("ok") and r.get("tier") == "TOP")
    return out


def searches_snapshot(limit=None):
    return [{**s, "run": scan_snapshot(limit=limit, search_id=s["id"])} for s in S.searches()]


def save_search(d, sid=None):
    """Crea o modifica una ricerca specifica (nome, filtri Futbin, ripetizione automatica)."""
    name = (d.get("name") or "").strip()[:60] or "Ricerca"
    filters = futbin_scan.clean_filters(d.get("filters"))
    repeat = max(0, int(d.get("repeat_min") or 0))
    if repeat:
        repeat = max(repeat, 30)  # mai piu' di una ricerca ogni mezz'ora: ognuna fa decine di richieste a Futbin
    if sid:
        S.x("UPDATE searches SET name=?, filters=?, repeat_min=? WHERE id=?", (name, json.dumps(filters), repeat, sid))
    else:
        sid = S.x("INSERT INTO searches(name, filters, repeat_min, created) VALUES(?,?,?,?)",
                  (name, json.dumps(filters), repeat, time.time()))
    S.bump()
    return S.search(sid)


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


def start_scan(budget_override=None, search_id=SEARCH_GENERAL):
    """Avvia in background una ricerca occasioni su Futbin: la generale (budget e profitto minimo attuali)
    oppure una specifica con i suoi filtri. Le ricerche girano una alla volta: le altre restano in coda."""
    run = S.run_state(search_id)
    if run["running"]:
        return False, "ricerca gia' in corso"
    search = S.search(search_id) if search_id else None
    if search_id and not search:
        return False, "ricerca inesistente"
    st = S.settings()
    filters = search["filters"] if search else {}
    bud = S.budget()
    budget = int(budget_override) if budget_override else bud["available"]
    if not budget:
        return False, "budget sconosciuto: apri la Web App con lo userscript attivo (servono i crediti)"
    min_profit = filters.get("min_profit") or st["min_trade_profit"]
    label = f"Ricerca \u00ab{search['name']}\u00bb" if search else "Ricerca occasioni"
    run.update(running=True, queued=True, cancel=False, progress="In coda (un'altra ricerca su Futbin \u00e8 in corso)\u2026",
               started=time.time(), finished=0, results=[], info={}, error="", budget=budget, min_profit=min_profit)
    S.bump()

    def progress(msg):
        run["progress"] = msg
        S.bump()

    def run_scan():
        try:
            with FUTBIN_LOCK:
                if run["cancel"]:
                    raise RuntimeError("scansione annullata")
                run["queued"] = False
                progress("Avvio\u2026")
                results, info = futbin_scan.scan(
                    budget, min_profit, buy_q=st["scan_buy_pct"] / 100, sell_q=st["scan_sell_pct"] / 100,
                    max_drop_7d=st["scan_max_drop_7d"], progress=progress, cancel=lambda: run["cancel"],
                    max_roi_guess=st["scan_roi_top_pct"] / 100, max_buy=max_single(st),
                    roi_base=min(st["scan_roi_base_pct"], st["scan_roi_top_pct"]) / 100,
                    filters=filters, drift_pct_day=st["price_drift_pct_day"], calendar=st["wl_calendar"],
                    hold_hours=st["drift_hold_hours"], **({} if search else {"top": st["scan_top"]}))
            followed = {r["id"] for r in S.q("SELECT id FROM players")}
            for r in results:
                r["followed"] = r.get("ea_id") in followed
                persist_scan_timing(r)
                try:
                    hist_track(r)
                    opp("scan", player_id=r.get("ea_id"), futbin_id=r.get("futbin_id"), name=r.get("name"),
                        revision=r.get("revision"), price=r.get("buy_target"), sell=r.get("sell_target"),
                        profit=r.get("profit"), ok=r.get("ok"), reason=r.get("note") or r.get("tier") or "",
                        search=label, rating=r.get("rating"), category=r.get("category"), tier=r.get("tier"),
                        rank=r.get("rank"), list_price=r.get("list_price"), sold_median=r.get("sold_median"),
                        roi_pct=r.get("roi_pct"), sales_per_hour=r.get("sales_per_hour"),
                        buys_per_hour=r.get("buys_per_hour"), sales_7d=r.get("sales_7d"),
                        trend_7d_pct=r.get("trend_7d_pct"), drift_pct_day=r.get("drift_pct_day"),
                        cheapest_hour=r.get("cheapest_hour"), dearest_hour=r.get("dearest_hour"),
                        group=market_cycle.group_of(r.get("revision"), r.get("category") or ""))
                except Exception as e:  # il registro e' un extra: la ricerca resta valida
                    print("registro ricerca:", e, flush=True)
            run.update(results=results, info=info, error=info.get("error", ""))
            ok = sum(1 for r in results if r["ok"])
            # avviso (APK, Telegram) solo per carte nuove: non gia' in watchlist e non gia' segnalate di recente
            fresh = [r for r in results if r["ok"] and not r["followed"]
                     and not S.repeat_notice(f"cand:{r.get('ea_id') or r.get('futbin_id')}")]
            names = ", ".join(r.get("name") or "?" for r in fresh[:5]) + (" …" if len(fresh) > 5 else "")
            S.log(f"{label}: {ok} carte nei parametri, {sum(1 for r in results if r['ok'] and r.get('tier') == 'TOP')} TOP "
                  f"(profitto TOP {min_profit}, BASE {info.get('min_profit_base', min_profit)}) "
                  f"(budget {budget}, {info.get('requests', 0)} richieste Futbin)"
                  + (f" · nuove: {names}" if fresh else ""), "alert" if fresh else "info")
        except Exception as e:  # la ricerca non deve mai far cadere il server
            run["error"] = str(e)
            S.log(f"{label} interrotta: {e}", "info" if run["cancel"] else "alert")
        finally:
            run.update(running=False, queued=False, progress="", finished=time.time())
            S.bump()

    threading.Thread(target=run_scan, daemon=True).start()
    return True, ""


def repeat_loop():
    """Rilancia la ricerca candidati ogni scan_auto_every_h ore (la prima poco dopo l'avvio) e le ricerche
    specifiche con ripetizione automatica (repeat_min) quando e' passato l'intervallo."""
    while True:
        time.sleep(60)
        try:
            every = S.settings()["scan_auto_every_h"] * 3600
            run = S.scan
            if every and not run["running"] and time.time() - (run["started"] or S.started_at - every) >= every:
                ok, err = start_scan()
                if not ok:  # di solito budget sconosciuto (Web App chiusa): si riprova tra 10 minuti
                    run["started"] = time.time() - every + 600
            for s in S.searches():
                if not s["repeat_min"]:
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
    monitor_targets(pid)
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
    check_sell_signal(pid)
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
    """Aggiorna dai siti, ogni price_check_every_min, i prezzi dei giocatori in fase acquisto o posseduti
    (S.price_watched), senza usare la Web App."""
    fetcher = futbin_scan.Fetcher(delay=3, retries=2)
    last = {}
    while True:
        time.sleep(20)
        try:
            st = S.settings()
            if not st["site_prices"]:
                S.site_warn.clear()
                continue
            every = max(1, st["price_check_every_min"]) * 60
            for p in S.q("SELECT id FROM players"):
                pid = p["id"]
                if not S.price_watched(pid):
                    S.site_warn.pop(pid, None)
                    continue
                if time.time() - last.get(pid, 0) < every:
                    continue
                last[pid] = time.time()
                site_price_check(pid, fetcher)
                time.sleep(1)
        except Exception as e:
            print("site_price_loop:", e, flush=True)


def follow_scan_result(futbin_id, search_id=SEARCH_GENERAL):
    """Mette in watchlist una carta trovata da una ricerca, con la regola gia' compilata."""
    run = S.run_state(search_id)
    r = next((x for x in run["results"] if x["futbin_id"] == futbin_id), None)
    if not r:
        return {"ok": False, "error": "risultato non trovato: rifai la ricerca"}
    min_profit = run["min_profit"] or S.settings()["min_trade_profit"]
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
    S.save_rule({**S.rule(pid), "enabled": 1, "max_buy": r["buy_target"], "sell_price": r["sell_target"],
                 "min_profit": min_profit, "max_holding": 1, "list_duration": 3600})
    hub, personal = timing_from_scan_row(r)
    if hub or personal:
        S.save_timing(pid, hub=hub or None, personal=personal or None)
    r["followed"] = True
    prefetch_card(pid)
    monitor_targets(pid, notify=False)
    # solo registro: aggiungere un giocatore non deve generare notifiche (APK, Telegram)
    S.log(f"Segui {name} ({pid}): compra <= {r['buy_target']}, vendi {r['sell_target']}, profitto ~{r['profit']}"
          + ("" if known else " — ID non ancora nel database della Web App, controlla che sia la carta giusta"))
    return {"ok": True, "player_id": pid, "verified": bool(known)}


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
             f"Monitoraggio {'attivo' if st['monitor_enabled'] else 'spento'} · {pending} proposte in attesa",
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
    week = ultimi 7 giorni, month = dal 1 del mese in corso, d30 = ultimi 30 giorni, all = tutto.
    Le carte vendute senza un acquisto registrato qui non hanno costo noto: restano fuori dal saldo."""
    rows = S.q("SELECT s.ts, s.price, (SELECT b.price FROM trades b WHERE b.kind='buy' AND b.item_id=s.item_id"
               " AND b.item_id!='' ORDER BY b.ts DESC LIMIT 1) cost FROM trades s WHERE s.kind='sold'")
    now = time.time()
    t = time.localtime(now)
    month = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    out = {}
    for key, since in (("week", now - 7 * 86400), ("month", month), ("d30", now - 30 * 86400), ("all", 0)):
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
    return out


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


def _week_valuation(f, card, details):
    """Prezzi di compravendita come nella ricerca occasioni: percentili delle vendite (Futbin,
    altrimenti fut.gg o Web App), rivendita corretta del calo atteso. None se le vendite sono poche."""
    sold, source = _week_sales(f, card, details.get("ea_id"))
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
           "error": "" if points else "nessun prezzo su Futbin per questa carta"}
    try:
        details = futbin_scan.player_details(f, fcard, "ps")
    except RuntimeError:
        details = {}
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
    out["valuation"] = val = _week_valuation(f, fcard, details) if points else None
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
    if len(points) > 600:
        k = len(points) / 600
        points = [points[int(i * k)] for i in range(600)] + [points[-1]]
    out = {"player_id": pid, "points": points, "source": source, "stats": series["stats"],
           "buy": None, "sell": None, "profit": None, "target_from": None}

    prop = (S.proposals("p.player_id=? AND p.status='pending' AND p.expires>?", (pid, now), limit=1)
            or S.proposals("p.player_id=? AND p.created>?", (pid, now - 86400), limit=1))
    rule = S.rule(pid)
    if prop:
        p = prop[0]
        out.update(buy=p["price"], sell=p["sell_price"], profit=p["expected_profit"],
                   target_from=f"proposta {'acquisto' if p['kind'] == 'buy' else 'vendita'} ({p['status']})")
    elif rule.get("enabled"):
        sell = S.target_sell(pid, rule)
        out.update(buy=rule["max_buy"] or None, sell=sell or None, target_from="regola",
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

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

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
            S.save_rule({**S.rule(pid), **self.body(), "player_id": pid})
            monitor_targets(pid, notify=False)
            S.bump()
            return self.send_json({"ok": True, "rule": S.rule(pid)})
        if m == "PUT" and p0 == "rules":
            # selezione multipla: {"ids": [...], campi della regola...}
            d = self.body()
            ids = [int(i) for i in d.pop("ids", [])]
            for pid in ids:
                S.save_rule({**S.rule(pid), **d, "player_id": pid})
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
                return self.send_json({"ok": True, "search": save_search(self.body())})
            if m == "POST" and sub == "run-all":
                started = [s["id"] for s in S.searches() if start_scan(search_id=s["id"])[0]]
                return self.send_json({"ok": bool(started), "started": started,
                                       "error": "" if started else "nessuna ricerca avviata (budget sconosciuto o gia' in corso)"})
            if sub.isdigit():
                sid = int(sub)
                if not S.search(sid):
                    return self.send_json({"ok": False, "error": "ricerca inesistente"}, 404)
                act = parts[2] if len(parts) > 2 else ""
                if m == "PUT" and not act:
                    return self.send_json({"ok": True, "search": save_search(self.body(), sid)})
                if m == "DELETE" and not act:
                    S.run_state(sid)["cancel"] = True
                    S.x("DELETE FROM searches WHERE id=?", (sid,))
                    S.runs.pop(sid, None)
                    S.bump()
                    return self.send_json({"ok": True})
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
            if m == "POST" and sub == "result":
                return self.send_json(handle_result(self.body()))
            if m == "POST" and sub == "alert":
                d = self.body()
                S.log(d.get("message", "avviso dallo script"), "alert")
                return self.send_json({"ok": True})
            if m == "POST" and sub == "log":
                S.log(self.body().get("message", ""), "info")
                return self.send_json({"ok": True})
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
                return self.send_json({
                    "version": S.version,
                    "server_version": updates.LOCAL_VERSION,  # l'APK avvisa se il server e' da aggiornare
                    "pending": S.proposals("p.status='pending' AND p.expires>?", (time.time(),), limit=20),
                    "recent": S.proposals("p.status!='pending'", limit=15),
                    "alerts": S.q("SELECT * FROM log WHERE level='alert' AND id>? ORDER BY id DESC LIMIT 10",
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
                                                   "rule", "auto", "target_sell", "targets", "sim_open")}
                                for p in S.players()],
                    "sim": {"trades": S.sim_trades(15), "summary": S.sim_summary()},
                })

        return self.send_json({"error": "endpoint sconosciuto"}, 404)

    def take_commands(self, wait):
        """Long-poll dello script: consegna le proposte approvate (una sola volta)."""
        end = time.time() + min(wait, 25)
        while True:
            with S.lock:
                rows = S.proposals("p.status='approved'", limit=10)
                for r in rows:
                    S.db.execute("UPDATE proposals SET status='executing', updated=? WHERE id=?", (time.time(), r["id"]))
                S.db.commit()
            if rows:
                S.bump()
                for r in rows:
                    r["rule"] = S.rule(r["player_id"])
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
    threading.Thread(target=hist_loop, daemon=True).start()
    tg.configure(cfg.get("telegram_token"), cfg.get("telegram_chat_id"), cfg.get("telegram_branded"))
    tg.AVATAR_PATH = os.path.join(STATIC, "bot-avatar.jpg")
    tg.DECIDE, tg.STATUS_TEXT, tg.GET_PROPOSAL = telegram_decide, telegram_status, S.proposal
    tg.SAVE_CONFIG = lambda v: (save_config(v), S.bump())  # la dashboard vede subito il collegamento
    tg.LINK_BASE = PUBLIC_URL or next(iter(lan_urls(a.port)), "").replace("http", "https" if a.cert else "http", 1)
    tg.start()
    threading.Thread(target=UPD.loop, args=(on_update_checked,), daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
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
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
