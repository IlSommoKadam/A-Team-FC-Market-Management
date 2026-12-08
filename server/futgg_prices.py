"""Prezzi e storico fut.gg (solo libreria standard).

Lo snapshot attuale è sui blob CDN (``r2.fut.gg``). Lo storico giornaliero richiede
l'API ``/api/fut/player-prices/<game>/<eaId>/`` firmata via ``/api/fut/price-access/sign/``
(a volte con proof-of-work sha256-prefix, come nel frontend del sito).
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

GAME = "27"
BASE = "https://www.fut.gg"
SIGN_PATH = "/api/fut/price-access/sign/"
DETAIL_PATH = "/api/fut/player-prices/{game}/{ea_id}/"
POW_MAX_NONCE = 5_000_000
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
    ),
    "Accept": "application/json,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.fut.gg/",
    "Origin": "https://www.fut.gg",
}


def _request(url, data=None, timeout=30):
    """GET/POST JSON. ``timeout`` vale per urlopen."""
    headers = dict(HEADERS)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            raise RuntimeError(f"fut.gg HTTP {e.code}: {raw[:200]}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise RuntimeError(f"fut.gg: {e}") from e


def _leading_zero_bits(digest: bytes, difficulty: int) -> bool:
    n, rem = divmod(difficulty, 8)
    if any(digest[i] != 0 for i in range(n)):
        return False
    if rem == 0:
        return True
    mask = (255 << (8 - rem)) & 255
    return (digest[n] & mask) == 0


def _solve_pow(challenge: dict) -> dict:
    if challenge.get("algorithm") not in (None, "sha256-prefix-v1"):
        raise RuntimeError(f"challenge non supportato: {challenge.get('algorithm')}")
    subject = challenge["subject"]
    difficulty = int(challenge["difficulty"])
    for nonce in range(POW_MAX_NONCE):
        digest = hashlib.sha256(f"{subject}:{nonce}".encode("utf-8")).digest()
        if _leading_zero_bits(digest, difficulty):
            return {
                "difficulty": challenge["difficulty"],
                "issuedAt": challenge["issuedAt"],
                "nonce": str(nonce),
                "salt": challenge["salt"],
                "token": challenge["token"],
            }
    raise RuntimeError("proof-of-work fut.gg non risolto")


def sign_price_url(path: str, proof=None) -> str:
    """Ritorna l'URL firmato (path+query o assoluto) per una richiesta prezzi."""
    status, payload = _request(BASE + SIGN_PATH, {"url": path, **({"proof": proof} if proof else {})})
    data = payload.get("data") or {}
    if status == 403 and data.get("challengeRequired") and data.get("challenge"):
        return sign_price_url(path, _solve_pow(data["challenge"]))
    if status == 429 and data.get("denied"):
        time.sleep(1.5)
        return sign_price_url(path)
    if status != 200 or not data.get("url"):
        raise RuntimeError(data.get("message") or f"sign fallito HTTP {status}")
    url = data["url"]
    return url if url.startswith("http") else BASE + url


def _parse_ts(value) -> int | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).replace("Z", "+00:00")
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return None


def fetch_detail(ea_id, platform="ps5", game=GAME) -> dict:
    """Payload dettaglio prezzi (history, aste, prezzo corrente)."""
    path = DETAIL_PATH.format(game=game, ea_id=int(ea_id))
    if platform and platform != "ps5":
        path += f"?platform={platform}"
    signed = sign_price_url(path)
    status, payload = _request(signed)
    if status != 200:
        raise RuntimeError(f"dettaglio prezzi HTTP {status}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("dettaglio prezzi vuoto")
    return data


def _list_get(path: str, params: dict | None = None, timeout=30) -> dict:
    """GET JSON su endpoint lista fut.gg (non firmato; usato da trending/momentum)."""
    url = BASE + path
    if params:
        from urllib.parse import urlencode
        url += "?" + urlencode(params, doseq=True)
    status, payload = _request(url, timeout=timeout)
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(f"fut.gg lista HTTP {status}")
    return payload


def trending_players(page=1, game=GAME) -> tuple[list[dict], bool]:
    """Carte ordinate per pageviews (pagina Trending del sito). Ritorna (righe, has_more).

    Non e' volume di scambi: e' traffico sul sito. Ogni riga ha ea_id, name, list_price (se noto).
    """
    data = _list_get(f"/api/fut/players/v2/{game}/", {"sorts": "-pageviews", "page": int(page)})
    rows = []
    for p in data.get("data") or []:
        ea = p.get("eaId")
        if not ea:
            continue
        price = p.get("price") or p.get("currentDbPrice") or 0
        name = (p.get("commonName") or p.get("cardName") or "").strip()
        rows.append({
            "futbin_id": -int(ea), "ea_id": int(ea), "slug": str(p.get("slug") or ""),
            "name": name, "card_name": str(p.get("cardName") or "").strip(),
            "revision": "Special" if p.get("isSpecial") else "Normal",
            "list_price": int(price) if price else 0, "rating": p.get("overall"),
            "position": p.get("position") or "", "source": "futgg_trending",
        })
    more = bool(data.get("next")) or (int(data.get("currentPage") or page) * 30 < int(data.get("total") or 0))
    return rows, more


def search_by_name(name, game=GAME) -> list[dict]:
    """Carte fut.gg con quel nome: ea_id (definitionId), asset_id (giocatore), overall e rarita'.

    Serve a trovare l'ID carta quando la pagina Futbin da' solo l'ID del giocatore (carte base).
    """
    data = _list_get(f"/api/fut/players/v2/{game}/", {"name": name})
    rows = []
    for p in data.get("data") or []:
        if not p.get("eaId"):
            continue
        asset = str(p.get("url") or "").split("/players/")[-1].split("-")[0]
        rows.append({"ea_id": int(p["eaId"]), "asset_id": int(asset) if asset.isdigit() else None,
                     "rating": p.get("overall"), "rarity": str(p.get("rarityName") or "")})
    return rows


def momentum_players(hours=24, page=1) -> tuple[list[dict], bool]:
    """Carte con momentum di prezzo (6/12/24h). Ritorna (righe, has_more). Proxy di mercato in movimento."""
    h = str(hours if hours in (6, 12, 24) else 24)
    data = _list_get(f"/api/fut/players/v2/momentum/{h}/", {"page": int(page)})
    rows = []
    for p in data.get("data") or []:
        ea = p.get("eaId")
        if not ea:
            continue
        price = p.get("currentDbPrice") or p.get("price") or 0
        name = (p.get("commonName") or p.get("cardName") or "").strip()
        rows.append({
            "futbin_id": -int(ea), "ea_id": int(ea), "slug": str(p.get("slug") or ""),
            "name": name, "card_name": str(p.get("cardName") or "").strip(),
            "revision": "Special" if p.get("isSpecial") else "Normal",
            "list_price": int(price) if price else 0, "rating": p.get("overall"),
            "position": p.get("position") or "",
            "momentum_pct": p.get("momentumPercentage"),
            "source": "futgg_momentum",
        })
    more = bool(data.get("next")) or (int(data.get("currentPage") or page) * 30 < int(data.get("total") or 0))
    return rows, more


def price_history(ea_id, days=7, platform="ps5", game=GAME):
    """Punti ``[ts_epoch, prezzo]`` dallo storico giornaliero (o dalle vendite recenti)."""
    detail = fetch_detail(ea_id, platform=platform, game=game)
    cutoff = time.time() - days * 86400
    pts = []
    for row in detail.get("history") or []:
        ts = _parse_ts(row.get("date"))
        price = row.get("price")
        if ts is None or not price:
            continue
        pts.append([ts, int(price)])
    window = [p for p in pts if p[0] >= cutoff]
    if len(window) >= 2:
        return sorted(window), "fut.gg"
    if len(pts) >= 2:
        return sorted(pts), "fut.gg"
    # ripiego: aste completate (più dense, solo recente)
    sold = []
    for row in detail.get("completedAuctions") or []:
        ts = _parse_ts(row.get("soldDate"))
        price = row.get("soldPrice")
        if ts is None or not price:
            continue
        if ts >= cutoff:
            sold.append([ts, int(price)])
    if len(sold) >= 2:
        return sorted(sold), "vendite fut.gg"
    return sorted(sold), "fut.gg"
