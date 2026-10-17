"""Confronta il prezzo attuale (console) di Futbin, fut.gg ed EasySBC e scarta quello più lontano.

Uso:
    py price_check.py --input check_players.txt --output price_check.csv

Ogni riga dell'input: "<ea_resource_id> <URL Futbin | futbin_id slug>"
es. "237067 https://www.futbin.com/27/player/21488/pele"

L'ID EA (resource id) è quello usato da fut.gg (/players/<asset>-<slug>/27-<resource_id>/)
e da EasySBC; Futbin usa ID propri, per questo servono entrambi.
"""
import argparse
import csv
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from futbin_history import BASE_URL, DEFAULT_VERSION, HEADERS, fetch, parse_player_line, player_name
from futgg_cdn import fetch_price_tables, lookup as futgg_lookup

EASYSBC_PLAYER = "https://api-fc27.easysbc.io/players/{}"
# Su Futbin il box prezzi compare due volte: prima console, poi PC
FUTBIN_PRICE_RE = re.compile(r'lowest-price-1">\s*([\d,.]+)')


def parse_line(line, version):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    ea_id, _, rest = line.partition(" ")
    if not ea_id.isdigit() or not rest.strip():
        raise ValueError(f"Riga non riconosciuta (serve '<ea_id> <futbin>'): {line!r}")
    return int(ea_id), parse_player_line(rest, version)


def futbin_price(session, version, pid, slug, retries, delay):
    page, _ = fetch(session, f"{BASE_URL}/{version}/player/{pid}/{slug}", None, retries, delay)
    prices = [int(p.replace(",", "").replace(".", "")) for p in FUTBIN_PRICE_RE.findall(page)]
    console = prices[0] if prices else None
    pc = prices[1] if len(prices) > 1 else None
    return player_name(page), console, pc


def futgg_prices(session, wanted, game, platform="ps5"):
    """Prezzi console/PC dal CDN pubblico fut.gg (~20k carte). Ritorna {ea_id: prezzo} e meta per status."""
    ea_to_pos, prices, statuses, extras = fetch_price_tables(session, str(game), platform)
    found = {}
    meta = {}
    for ea_id in wanted:
        row = futgg_lookup(ea_id, ea_to_pos, prices, statuses, extras)
        if not row:
            continue
        meta[ea_id] = row
        if row["price"]:
            found[ea_id] = row["price"]
        elif row["isExtinct"]:
            found[ea_id] = 0
    return found, meta


def easysbc_price(session, ea_id):
    """Ritorna (prezzo, fonte) — fonte è 'market' per le carte scambiabili, altrimenti es. 'objective'."""
    resp = session.get(EASYSBC_PLAYER.format(ea_id), headers=HEADERS, timeout=30)
    if resp.status_code != 200:
        return None, None
    data = resp.json()
    return data.get("price"), (data.get("priceInfo") or {}).get("source")


def card_status(prices, zero_sources, easysbc_source, futbin_pc, futgg_meta=None):
    """estinta: almeno una fonte segna 0 ma la carta è di mercato (o ha prezzo su PC);
    non_scambiabile: EasySBC o fut.gg la classificano come premio (objective, sbc, ...)."""
    if easysbc_source and easysbc_source != "market":
        return "non_scambiabile"
    if futgg_meta and (futgg_meta.get("isSbc") or futgg_meta.get("isObjective")):
        return "non_scambiabile"
    # se un'altra fonte ha un prezzo, lo 0 è un disaccordo tra fonti, non un'estinzione
    if zero_sources and not prices and (easysbc_source == "market" or futbin_pc or (futgg_meta and futgg_meta.get("isExtinct"))):
        return "estinta"
    if not prices:
        return "dati_mancanti"
    return "ok" if len(prices) == 3 else "parziale"


def drop_outlier(prices):
    """prices: {fonte: prezzo}. Con 3 valori scarta il più lontano dalla mediana.
    Ritorna (fonte_scartata, prezzo_consenso, spread_% tra i valori tenuti)."""
    if not prices:
        return None, None, None
    dropped = None
    kept = dict(prices)
    if len(kept) == 3:
        med = statistics.median(kept.values())
        dist = {s: abs(p - med) for s, p in kept.items()}
        far = max(dist.values())
        # scarta solo se c'è un'unica fonte più lontana delle altre
        if far > 0 and list(dist.values()).count(far) == 1:
            dropped = max(dist, key=dist.get)
            del kept[dropped]
    values = list(kept.values())
    consensus = round(statistics.mean(values))
    spread = round((max(values) - min(values)) / min(values) * 100, 2)
    return dropped, consensus, spread


def main():
    ap = argparse.ArgumentParser(description="Confronto prezzo attuale Futbin / fut.gg / EasySBC")
    ap.add_argument("--input", "-i", default="check_players.txt")
    ap.add_argument("--output", "-o", default="price_check.csv")
    ap.add_argument("--delay", type=float, default=3.0, help="secondi tra richieste Futbin/EasySBC")
    ap.add_argument("--futgg-platform", choices=("ps5", "pc"), default="ps5",
                    help="piattaforma del blob prezzi CDN fut.gg (default console ps5)")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--version", default=DEFAULT_VERSION)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    lines = Path(args.input).read_text(encoding="utf-8").splitlines()
    players = [p for p in (parse_line(l, args.version) for l in lines) if p]
    session = requests.Session()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    print(f"fut.gg: scarico blob CDN prezzi ({args.futgg_platform}) per {len(players)} carte...")
    try:
        gg, gg_meta = futgg_prices(session, {ea for ea, _ in players}, args.version, args.futgg_platform)
        print(f"  trovate {len(gg)}/{len(players)} (con prezzo o estinta)")
    except RuntimeError as exc:
        print(f"  fut.gg CDN: {exc}", file=sys.stderr)
        gg, gg_meta = {}, {}

    with open(args.output, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp_utc", "ea_id", "futbin_id", "name", "status", "futbin", "futgg", "easysbc",
                         "futbin_pc", "zero_sources", "dropped", "consensus", "spread_pct"])
        for n, (ea_id, (version, pid, slug)) in enumerate(players, 1):
            print(f"[{n}/{len(players)}] {ea_id} / futbin {pid}")
            raw = {}
            name = ""
            fb_pc = None
            try:
                name, raw["futbin"], fb_pc = futbin_price(session, version, pid, slug, args.retries, args.delay)
            except RuntimeError as exc:
                print(f"  Futbin: {exc}", file=sys.stderr)
            raw["futgg"] = gg.get(ea_id)
            raw["easysbc"], es_source = easysbc_price(session, ea_id)
            # 0 = fonte raggiunta ma nessuna inserzione; None = fonte senza dati
            zero_sources = [s for s, p in raw.items() if p == 0]
            prices = {s: p for s, p in raw.items() if p}
            status = card_status(prices, zero_sources, es_source, fb_pc, gg_meta.get(ea_id))
            dropped, consensus, spread = drop_outlier(prices)
            writer.writerow([now, ea_id, pid, name, status, prices.get("futbin", ""), prices.get("futgg", ""),
                             prices.get("easysbc", ""), fb_pc or "", "|".join(zero_sources), dropped or "",
                             consensus or "", spread if spread is not None else ""])
            print(f"  {name} [{status}]: {prices} -> scartato {dropped}, consenso {consensus}")
            if n < len(players):
                time.sleep(args.delay)
    print(f"\nRisultati in {args.output}")


if __name__ == "__main__":
    main()
