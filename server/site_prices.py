"""Prezzo attuale console da Futbin, fut.gg ed EasySBC con scarto della fonte piu' lontana (solo libreria standard).

Stessa logica di price_check.py (strumento a riga di comando): qui serve al server per aggiornare i
prezzi della watchlist senza usare le ricerche della Web App, che restano per occasioni e acquisti.
- fut.gg: blob CDN pubblici (r2.fut.gg), un download per tutte le carte, tenuto in memoria qualche minuto;
- EasySBC: https://api-fc27.easysbc.io/players/<ea_id>;
- Futbin: primo box prezzi della pagina giocatore (console); serve l'ID Futbin della carta.
"""
from __future__ import annotations

import gzip
import json
import re
import statistics
import threading
import time
import urllib.error
import urllib.request
import zlib

GAME = "27"
FUTGG_CDN = "https://r2.fut.gg"
FUTGG_S3 = "https://s3.eu-west-2.amazonaws.com/game-assets.fut.gg"
EASYSBC_PLAYER = "https://api-fc" + GAME + ".easysbc.io/players/{}"
FUTGG_TTL = 300  # il blob fut.gg (~20.000 carte) si riscarica dopo 5 minuti
# Su Futbin il box prezzi compare due volte: prima console, poi PC
FUTBIN_PRICE_RE = re.compile(r'lowest-price-1">\s*([\d,.]+)')
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"),
    "Accept": "application/json,*/*",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.fut.gg/",
}
FUTGG_MARKET, FUTGG_SBC, FUTGG_OBJECTIVE, FUTGG_TOKEN = 0, 1, 2, 4


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data, enc = r.read(), r.headers.get("Content-Encoding", "")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} su {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"{url}: {e}") from e
    if enc == "gzip":
        data = gzip.decompress(data)
    elif enc == "deflate":
        data = zlib.decompress(data)
    return data.decode("utf-8", errors="replace")


def _get_json(url, timeout=30):
    try:
        return json.loads(_get(url, timeout))
    except ValueError as e:
        raise RuntimeError(f"risposta non JSON da {url}") from e


# --------------------------------------------------------------------------- fut.gg
_futgg = {"ts": 0.0, "pos": {}, "prices": [], "statuses": [], "tokens": {}}
_futgg_lock = threading.Lock()


def _futgg_tables():
    with _futgg_lock:
        if time.time() - _futgg["ts"] < FUTGG_TTL and _futgg["pos"]:
            return _futgg
        manifest = _get_json(f"{FUTGG_CDN}/{GAME}/manifest.json")
        keys = ("player-prices-index", "player-prices-ps5-dyn")
        try:
            index, dyn = (_get_json(f"{FUTGG_CDN}/{GAME}/{k}.v{manifest['_version']}.{manifest[k]}.json", 60)
                          for k in keys)
        except (RuntimeError, KeyError):
            index, dyn = (_get_json(f"{FUTGG_S3}/{GAME}/cdn-data/{k}.json", 60) for k in keys)
        prices, deltas = dyn.get("p") or [], index.get("d") or []
        if len(prices) != len(deltas) + 1:
            raise RuntimeError("fut.gg: indice e prezzi non allineati")
        # indice delta-encoded: id0, poi ogni ID EA = precedente + delta
        pos, ea = {int(index["id0"]): 0}, int(index["id0"])
        for i, d in enumerate(deltas):
            ea += d
            pos[ea] = i + 1
        _futgg.update(ts=time.time(), pos=pos, prices=prices, statuses=dyn.get("s") or [],
                      tokens=index.get("tkn") or {})
        return _futgg


def futgg_price(ea_id):
    """(prezzo, info): prezzo None = carta assente, 0 = estinta; info con isSbc/isObjective/isExtinct."""
    t = _futgg_tables()
    pos = t["pos"].get(int(ea_id))
    if pos is None:
        return None, None
    st = t["statuses"][pos] if pos < len(t["statuses"]) else FUTGG_MARKET
    if st == FUTGG_TOKEN and str(ea_id) not in t["tokens"]:
        return None, None
    price = t["prices"][pos] or None
    info = {"isSbc": st == FUTGG_SBC, "isObjective": st == FUTGG_OBJECTIVE,
            "isExtinct": st == FUTGG_MARKET and price is None}
    return (0 if info["isExtinct"] else price), info


# --------------------------------------------------------------------------- EasySBC / Futbin
def easysbc_price(ea_id):
    """(prezzo, fonte): fonte 'market' per le carte scambiabili, altrimenti es. 'objective'."""
    d = _get_json(EASYSBC_PLAYER.format(int(ea_id)), 20)
    return d.get("price"), (d.get("priceInfo") or {}).get("source")


def futbin_price(page_html):
    """(console, pc) dalla pagina giocatore Futbin."""
    vals = [int(p.replace(",", "").replace(".", "")) for p in FUTBIN_PRICE_RE.findall(page_html)]
    return (vals[0] if vals else None), (vals[1] if len(vals) > 1 else None)


# --------------------------------------------------------------------------- consenso
def drop_outlier(prices):
    """prices: {fonte: prezzo}. Con 3 valori scarta il piu' lontano dalla mediana (se unico).
    Ritorna (fonte_scartata, prezzo_consenso, spread_% tra i valori tenuti)."""
    if not prices:
        return None, None, None
    kept, dropped = dict(prices), None
    if len(kept) == 3:
        med = statistics.median(kept.values())
        dist = {s: abs(p - med) for s, p in kept.items()}
        far = max(dist.values())
        if far > 0 and list(dist.values()).count(far) == 1:
            dropped = max(dist, key=dist.get)
            del kept[dropped]
    values = list(kept.values())
    return dropped, round(statistics.mean(values)), round((max(values) - min(values)) / min(values) * 100, 2)


def card_status(prices, zero_sources, easysbc_source, futbin_pc, futgg_info=None):
    if easysbc_source and easysbc_source != "market":
        return "non_scambiabile"
    if futgg_info and (futgg_info.get("isSbc") or futgg_info.get("isObjective")):
        return "non_scambiabile"
    # se un'altra fonte ha un prezzo, lo 0 e' un disaccordo tra fonti, non un'estinzione
    if zero_sources and not prices and (easysbc_source == "market" or futbin_pc
                                        or (futgg_info and futgg_info.get("isExtinct"))):
        return "estinta"
    if not prices:
        return "dati_mancanti"
    return "ok" if len(prices) == 3 else "parziale"


def consensus(ea_id, futbin_page=None):
    """Prezzo di consenso per una carta. futbin_page: funzione senza argomenti che ritorna l'HTML della
    pagina Futbin (None se l'ID Futbin non e' noto o Futbin e' occupato): la fonte manca e basta."""
    raw, errors = {}, {}
    gg_info = es_source = fb_pc = None
    try:
        raw["futgg"], gg_info = futgg_price(ea_id)
    except Exception as e:  # una fonte giu' non deve fermare le altre
        errors["futgg"] = str(e)
    try:
        raw["easysbc"], es_source = easysbc_price(ea_id)
    except Exception as e:
        errors["easysbc"] = str(e)
    if futbin_page:
        try:
            raw["futbin"], fb_pc = futbin_price(futbin_page())
        except Exception as e:
            errors["futbin"] = str(e)
    # 0 = fonte raggiunta ma nessuna inserzione; None = fonte senza dati
    zero = [s for s, p in raw.items() if p == 0]
    prices = {s: int(p) for s, p in raw.items() if p}
    dropped, price, spread = drop_outlier(prices)
    return {"ea_id": int(ea_id), "price": price, "prices": prices, "dropped": dropped, "spread_pct": spread,
            "status": card_status(prices, zero, es_source, fb_pc, gg_info), "zero_sources": zero,
            "errors": errors, "ts": time.time()}
