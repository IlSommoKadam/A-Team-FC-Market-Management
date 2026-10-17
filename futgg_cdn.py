"""Prezzi fut.gg dai blob CDN pubblici (stesso meccanismo del sito).

L'API ``/api/fut/player-prices/...`` è dietro Cloudflare (403). Il frontend carica invece
``https://r2.fut.gg/<gameYear>/manifest.json`` e i file ``player-prices-*-dyn`` indicizzati
da ``player-prices-index`` (delta-encoded eaId).

Copertura tipica: ~20.000 carte, contro le ~3.500 della sola lista momentum.
"""
from __future__ import annotations

import time
from typing import Iterable

import requests

CDN_R2 = "https://r2.fut.gg"
# fallback SSR (stessi dati, path diverso)
CDN_S3 = "https://s3.eu-west-2.amazonaws.com/game-assets.fut.gg"
DEFAULT_GAME = "27"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
    ),
    "Accept": "application/json,*/*",
    "Referer": "https://www.fut.gg/",
}

# valori del campo ``s`` nel blob (come nel JS del sito)
STATUS_MARKET = 0
STATUS_SBC = 1
STATUS_OBJECTIVE = 2
STATUS_TOKEN = 4


def _get_json(session: requests.Session, url: str, timeout: float = 60) -> dict:
    resp = session.get(url, headers=HEADERS, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"fut.gg CDN HTTP {resp.status_code} su {url}")
    return resp.json()


def _blob_url(manifest: dict, game: str, key: str, prefer_r2: bool = True) -> str:
    if prefer_r2:
        return f"{CDN_R2}/{game}/{key}.v{manifest['_version']}.{manifest[key]}.json"
    return f"{CDN_S3}/{game}/cdn-data/{key}.json"


def _build_index(deltas: list[int], id0: int) -> dict[int, int]:
    """Ricostruisce eaId -> posizione nell'array prezzi (id0 + somme progressive di d)."""
    out = {id0: 0}
    ea = id0
    for i, delta in enumerate(deltas):
        ea += delta
        out[ea] = i + 1
    return out


def fetch_price_tables(session: requests.Session, game: str = DEFAULT_GAME, platform: str = "ps5"):
    """Scarica index + blob dinamico. Ritorna (ea_to_pos, prices, statuses, extras).

    ``extras`` contiene spp/sps/tkn/tknt/sbct (mappe stringa eaId -> valore) dall'index.
    """
    if platform not in ("ps5", "pc"):
        raise ValueError("platform deve essere 'ps5' o 'pc'")
    manifest = _get_json(session, f"{CDN_R2}/{game}/manifest.json", timeout=30)
    for key in ("player-prices-index", f"player-prices-{platform}-dyn"):
        if key not in manifest:
            raise RuntimeError(f"manifest senza chiave {key!r}")

    index_key = "player-prices-index"
    dyn_key = f"player-prices-{platform}-dyn"
    try:
        index = _get_json(session, _blob_url(manifest, game, index_key, True))
        dyn = _get_json(session, _blob_url(manifest, game, dyn_key, True))
    except RuntimeError:
        index = _get_json(session, _blob_url(manifest, game, index_key, False))
        dyn = _get_json(session, _blob_url(manifest, game, dyn_key, False))

    prices = dyn.get("p") or []
    statuses = dyn.get("s") or []
    deltas = index.get("d") or []
    if len(prices) != len(deltas) + 1:
        raise RuntimeError(
            f"mismatch lunghezza prezzi ({len(prices)}) vs index ({len(deltas)}+1)"
        )
    ea_to_pos = _build_index(deltas, int(index["id0"]))
    extras = {k: index.get(k) or {} for k in ("spp", "sps", "tkn", "tknt", "sbct")}
    return ea_to_pos, prices, statuses, extras


def lookup(ea_id: int, ea_to_pos, prices, statuses, extras=None) -> dict | None:
    """Singola carta: price (int|None), status flags allineati al frontend fut.gg."""
    pos = ea_to_pos.get(int(ea_id))
    if pos is None:
        return None
    raw = prices[pos]
    # come nel JS: ``a = e.p[n] || null`` → 0 diventa assenza di prezzo
    price = raw or None
    st = statuses[pos] if pos < len(statuses) else STATUS_MARKET
    key = str(ea_id)
    ex = extras or {}
    if st == STATUS_TOKEN and key not in (ex.get("tkn") or {}):
        return None
    return {
        "eaId": int(ea_id),
        "price": price,
        "isSbc": st == STATUS_SBC,
        "isObjective": st == STATUS_OBJECTIVE,
        "isExtinct": st == STATUS_MARKET and price is None,
        "status_code": st,
        "sbcScoreRequirement": (ex.get("sbct") or {}).get(key),
        "tokenCost": (ex.get("tkn") or {}).get(key),
    }


def prices_for(session: requests.Session, wanted: Iterable[int], game: str = DEFAULT_GAME,
               platform: str = "ps5") -> dict[int, int]:
    """Mappa ea_id -> prezzo (>0) per gli ID richiesti presenti nel CDN."""
    ea_to_pos, prices, statuses, extras = fetch_price_tables(session, game, platform)
    out = {}
    for ea in wanted:
        row = lookup(ea, ea_to_pos, prices, statuses, extras)
        if row and row["price"]:
            out[int(ea)] = int(row["price"])
    return out


def all_prices(session: requests.Session, game: str = DEFAULT_GAME,
               platform: str = "ps5") -> dict[int, int]:
    """Tutti gli eaId con prezzo > 0 sul CDN."""
    ea_to_pos, prices, statuses, extras = fetch_price_tables(session, game, platform)
    out = {}
    for ea, pos in ea_to_pos.items():
        row = lookup(ea, ea_to_pos, prices, statuses, extras)
        if row and row["price"]:
            out[ea] = int(row["price"])
    return out


if __name__ == "__main__":
    import sys

    session = requests.Session()
    t0 = time.time()
    ea_to_pos, prices, statuses, extras = fetch_price_tables(session)
    print(f"carte indicizzate: {len(ea_to_pos)} in {time.time() - t0:.1f}s")
    for arg in sys.argv[1:] or ["50563395", "243014", "230899", "247246"]:
        print(arg, lookup(int(arg), ea_to_pos, prices, statuses, extras))
