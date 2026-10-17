"""Cerca carte da trading su Futbin: liquidità (vendite/ora) e margine netto dopo la tassa EA.

Uso:
    py market_scan.py --min-price 2000 --max-price 20000 --pages 2 --top 15

Funzionamento (tutto su richiesta, niente raccolta periodica):
1. legge la "Market player list" di Futbin nella fascia di prezzo scelta (60 carte per pagina);
2. per le prime --top carte scarica la pagina vendite (/27/sales/<id>/<slug>), che contiene
   le ultime ~500 aste concluse, e ne ricava vendite/ora e distribuzione dei prezzi di vendita;
3. stima prezzo di acquisto (percentile basso delle vendite) e di rivendita (mediana),
   toglie il 5% di tassa EA e ordina le carte per profitto atteso all'ora;
4. per le carte che superano i filtri scarica la pagina giocatore e calcola il trend a 7 giorni
   dallo storico giornaliero: le carte in calo oltre --max-drop-7d vengono escluse;
5. aggiunge ora e giorno più economici/cari dal Data Hub di Futbin (/27/market-timing),
   per fascia di prezzo e tipo di carta, convertiti nel fuso orario locale.
"""
import argparse
import csv
import html
import json
import re
import statistics
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from futbin_history import BASE_URL, DEFAULT_VERSION, HEADERS, extract_series, fetch

EA_TAX = 0.05

ROW_RE = re.compile(r'<tr class="player-row.*?</tr>', re.S)
PLAYER_LINK_RE = re.compile(r'href="/(\d+)/player/(\d+)/([^"]+)" class="table-player-name">([^<]+)</a>')
CELL_RE = r'<td class="table-{name} no-wrap platform-{platform}-only">\s*(.*?)</td>'
SALES_TABLE_RE = re.compile(r'<table class="auctions-table">.*?<tbody[^>]*>(.*?)</tbody>', re.S)
SALES_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.S)
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
DATE_RE = re.compile(r'sales-date-time">([^<]+)<')
TYPE_RE = re.compile(r'inline-popup-content">([^<]+)<')
REVISION_RE = re.compile(r'table-player-revision[^"]*">([^<]+)<')
TIMING_JSON_RE = re.compile(r'\{"byPlatform":')
LONDON = ZoneInfo("Europe/London")
BASE_REVISIONS = {"normal", "rare", "non-rare", "common"}


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s)).strip()


def parse_coins(text):
    """'3.04K' -> 3040, '1.2M' -> 1200000, '3,400' -> 3400; None se non numerico."""
    t = strip_tags(text).replace(",", "").split()
    if not t:
        return None
    m = re.match(r"^([\d.]+)([KM]?)$", t[0])
    if not m:
        return None
    mult = {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2)]
    return int(float(m.group(1)) * mult)


def parse_percent(text):
    m = re.search(r"(-?[\d.]+)%", strip_tags(text).replace(" ", ""))
    return float(m.group(1)) if m else None


def ea_step(price):
    """Incremento minimo di prezzo sul mercato EA."""
    if price < 1_000:
        return 50
    if price < 10_000:
        return 100
    if price < 50_000:
        return 250
    if price < 100_000:
        return 500
    return 1_000


def round_down(price):
    step = ea_step(price)
    return int(price // step * step)


def market_list(session, version, platform, price_range, sort, order, page, retries, delay):
    params = f"{platform}_price={price_range}&sort={platform}_{sort}&order={order}&page={page}"
    url = f"{BASE_URL}/{version}/market-player-list?{params}"
    page_html, _ = fetch(session, url, None, retries, delay)
    cards = []
    for row in ROW_RE.findall(page_html):
        link = PLAYER_LINK_RE.search(row)
        if not link:
            continue

        def cell(name):
            m = re.search(CELL_RE.format(name=name, platform=platform), row, re.S)
            return m.group(1) if m else ""

        revision = REVISION_RE.search(row)
        cards.append({
            "version": link.group(1),
            "futbin_id": link.group(2),
            "slug": link.group(3),
            "name": html.unescape(link.group(4)).strip(),
            "revision": html.unescape(revision.group(1)).strip() if revision else "",
            "list_price": parse_coins(cell("price")),
            "trend_pct": parse_percent(cell("trend")),
            "ea_average": parse_coins(cell("ea-average")),
        })
    return cards


def sales(session, version, futbin_id, slug, platform, retries, delay):
    """Ritorna lista di (datetime, prezzo_venduto, tipo) delle aste concluse con vendita."""
    url = f"{BASE_URL}/{version}/sales/{futbin_id}/{slug}?platform={platform}"
    page_html, _ = fetch(session, url, None, retries, delay)
    table = SALES_TABLE_RE.search(page_html)
    if not table:
        return []
    year = datetime.now().year
    out = []
    for row in SALES_ROW_RE.findall(table.group(1)):
        if "fa-check" not in row:  # asta scaduta senza vendita
            continue
        date = DATE_RE.search(row)
        tds = TD_RE.findall(row)
        if not date or len(tds) < 3:
            continue
        sold = parse_coins(tds[2])
        if not sold:
            continue
        try:
            when = datetime.strptime(f"{year} {date.group(1).strip()}", "%Y %b %d, %I:%M %p")
        except ValueError:
            continue
        kind = TYPE_RE.search(row)
        out.append((when, sold, kind.group(1).strip() if kind else ""))
    return out


def percentile(sorted_values, q):
    if not sorted_values:
        return None
    idx = (len(sorted_values) - 1) * q
    lo, hi = int(idx), min(int(idx) + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (idx - lo)


def analyse(sold, buy_q, sell_q):
    if len(sold) < 5:
        return None
    times = [t for t, _, _ in sold]
    span_h = max((max(times) - min(times)).total_seconds() / 3600, 1 / 60)
    prices = sorted(p for _, p, _ in sold)
    buy = round_down(percentile(prices, buy_q))
    sell = round_down(percentile(prices, sell_q))
    profit = int(sell * (1 - EA_TAX) - buy)
    per_hour = len(sold) / span_h
    return {
        "sales": len(sold),
        "span_h": round(span_h, 2),
        "sales_per_hour": round(per_hour, 1),
        "sold_min": prices[0],
        "sold_median": int(statistics.median(prices)),
        "sold_max": prices[-1],
        "buy_target": buy,
        "sell_target": sell,
        "profit": profit,
        "roi_pct": round(profit / buy * 100, 2) if buy else None,
        "bids_pct": round(sum(1 for _, _, k in sold if k.lower() == "bid") / len(sold) * 100, 1),
    }


def trend_7d(session, card, platform, retries, delay):
    """Variazione % del prezzo giornaliero negli ultimi 7 giorni (storico della pagina giocatore)."""
    url = f"{BASE_URL}/{card['version']}/player/{card['futbin_id']}/{card['slug']}"
    page_html, _ = fetch(session, url, None, retries, delay)
    daily = extract_series(page_html).get((platform, "daily"), {})
    if len(daily) < 2:
        return None
    last_ts = max(daily)
    target = last_ts - 7 * 86_400_000
    # punto più vicino a 7 giorni fa (o il primo disponibile se la carta è più recente)
    past_ts = min(daily, key=lambda t: abs(t - target))
    if past_ts == last_ts:
        return None
    return round((daily[last_ts] - daily[past_ts]) / daily[past_ts] * 100, 2)


def market_timing(session, version, platform, retries, delay):
    """Curve 'Market timing' del Data Hub: {'clock': [...], 'weekdays': [...]} per la piattaforma."""
    page_html, _ = fetch(session, f"{BASE_URL}/{version}/market-timing", None, retries, delay)
    for m in TIMING_JSON_RE.finditer(page_html):
        try:
            data, _ = json.JSONDecoder().raw_decode(page_html[m.start():])
        except json.JSONDecodeError:
            continue
        plat = data.get("byPlatform", {}).get(platform, {})
        if "clock" in plat:
            return plat
    return None


def price_band(price):
    if price < 1_000:
        return "400-1k"
    if price < 10_000:
        return "1k-10k"
    if price < 100_000:
        return "10k-100k"
    return "100k"


def card_category(revision):
    r = revision.lower()
    if r in BASE_REVISIONS:
        return "base"
    if "icon" in r or "hero" in r:
        return "icon-hero"
    return "special"


def pick_curve(entries, band, category, key, window=None):
    """Prima la combinazione esatta, poi la categoria 'all', poi tutte le fasce."""
    for b, c in ((band, category), (band, "all"), ("all", category), ("all", "all")):
        for e in entries:
            if e["band"] == b and e["category"] == c and e.get(key) and (window is None or e["window"] == window):
                return e[key]
    return None


def local_hour(london_hour):
    """Ora UK di oggi -> ora nel fuso locale del PC."""
    now = datetime.now(LONDON)
    uk = now.replace(hour=london_hour, minute=0, second=0, microsecond=0)
    return uk.astimezone().hour


def timing_for_card(timing, price, revision):
    if not timing:
        return {}
    band, category = price_band(price), card_category(revision)
    out = {}
    hours = pick_curve(timing["clock"], band, category, "hours")
    if hours:
        low = min(hours, key=lambda h: h["value"])
        high = max(hours, key=lambda h: h["value"])
        out.update(cheapest_hour=f"{local_hour(low['londonHour']):02d}:00", cheapest_hour_pct=low["value"],
                   dearest_hour=f"{local_hour(high['londonHour']):02d}:00", dearest_hour_pct=high["value"])
    days = pick_curve(timing.get("weekdays", []), band, category, "weekdays", window="30")
    if days:
        low = min(days, key=lambda d: d["value"])
        high = max(days, key=lambda d: d["value"])
        out.update(cheapest_day=low["label"], cheapest_day_pct=low["value"],
                   dearest_day=high["label"], dearest_day_pct=high["value"])
    return out


def main():
    ap = argparse.ArgumentParser(description="Scanner carte da trading (Futbin)")
    ap.add_argument("--min-price", type=int, default=1000)
    ap.add_argument("--max-price", type=int, default=50000)
    ap.add_argument("--platform", choices=["ps", "pc"], default="ps", help="ps = console")
    ap.add_argument("--sort", default="trend", help="ordinamento lista Futbin: trend, price, updated, ea_average")
    ap.add_argument("--order", choices=["asc", "desc"], default="desc")
    ap.add_argument("--pages", type=int, default=1, help="pagine della lista (60 carte ciascuna)")
    ap.add_argument("--top", type=int, default=15, help="quante carte analizzare in dettaglio (1 richiesta ciascuna)")
    ap.add_argument("--buy-quantile", type=float, default=0.2, help="percentile delle vendite usato come prezzo d'acquisto")
    ap.add_argument("--sell-quantile", type=float, default=0.5, help="percentile delle vendite usato come prezzo di rivendita")
    ap.add_argument("--min-sales-per-hour", type=float, default=10)
    ap.add_argument("--min-roi", type=float, default=2.0, help="ROI minimo %% dopo la tassa")
    ap.add_argument("--max-drop-7d", type=float, default=10.0,
                    help="esclude le carte scese più di questa %% negli ultimi 7 giorni")
    ap.add_argument("--trend-all", action="store_true", help="calcola il trend 7g anche per le carte scartate")
    ap.add_argument("--no-trend", action="store_true", help="salta il trend 7g (meno richieste)")
    ap.add_argument("--no-timing", action="store_true", help="salta gli orari del Data Hub")
    ap.add_argument("--delay", type=float, default=3.0)
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--version", default=DEFAULT_VERSION)
    ap.add_argument("--output", "-o", default="market_scan.csv")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    session = requests.Session()
    price_range = f"{args.min_price}-{args.max_price}"
    candidates = []
    for page in range(1, args.pages + 1):
        print(f"Lista mercato pagina {page} ({price_range}, {args.sort} {args.order})...")
        try:
            candidates += market_list(session, args.version, args.platform, price_range, args.sort,
                                      args.order, page, args.retries, args.delay)
        except RuntimeError as exc:
            print(f"  errore: {exc}", file=sys.stderr)
            break
        time.sleep(args.delay)
    # tieni solo carte con prezzo nel range (Futbin a volte include prezzi 0)
    candidates = [c for c in candidates if c["list_price"] and args.min_price <= c["list_price"] <= args.max_price]
    print(f"{len(candidates)} candidate, analizzo le vendite delle prime {min(args.top, len(candidates))}")

    results = []
    for n, card in enumerate(candidates[: args.top], 1):
        try:
            sold = sales(session, card["version"], card["futbin_id"], card["slug"], args.platform,
                         args.retries, args.delay)
        except RuntimeError as exc:
            print(f"  [{n}] {card['name']}: {exc}", file=sys.stderr)
            continue
        stats = analyse(sold, args.buy_quantile, args.sell_quantile)
        if stats:
            row = {**card, **stats}
            row["profit_per_hour_index"] = int(stats["profit"] * min(stats["sales_per_hour"], 60))
            row["pass"] = (stats["sales_per_hour"] >= args.min_sales_per_hour
                           and stats["roi_pct"] is not None and stats["roi_pct"] >= args.min_roi)
            results.append(row)
            print(f"  [{n}] {card['name']}: {stats['sales_per_hour']}/h, compra {stats['buy_target']}, "
                  f"vendi {stats['sell_target']}, profitto {stats['profit']} ({stats['roi_pct']}%)")
        else:
            print(f"  [{n}] {card['name']}: troppe poche vendite")
        time.sleep(args.delay)

    # trend a 7 giorni: una richiesta in più per carta, solo per quelle ancora in gara
    to_check = [r for r in results if r["pass"] or args.trend_all]
    if to_check and not args.no_trend:
        print(f"\nTrend a 7 giorni per {len(to_check)} carte...")
    for r in [] if args.no_trend else to_check:
        try:
            r["trend_7d_pct"] = trend_7d(session, r, args.platform, args.retries, args.delay)
        except RuntimeError as exc:
            print(f"  {r['name']}: {exc}", file=sys.stderr)
            r["trend_7d_pct"] = None
        t7 = r["trend_7d_pct"]
        if t7 is not None and t7 < -args.max_drop_7d:
            r["pass"] = False
            r["note"] = f"in calo {t7}% in 7 giorni"
        print(f"  {r['name']}: {t7 if t7 is not None else 'n/d'}% {r.get('note', '')}")
        time.sleep(args.delay)

    # orari migliori dal Data Hub (una sola richiesta)
    timing = None
    if not args.no_timing:
        try:
            timing = market_timing(session, args.version, args.platform, args.retries, args.delay)
        except RuntimeError as exc:
            print(f"Market timing non disponibile: {exc}", file=sys.stderr)
    for r in results:
        r["category"] = card_category(r["revision"])
        r.update(timing_for_card(timing, r["buy_target"], r["revision"]))

    results.sort(key=lambda r: (r["pass"], r["profit_per_hour_index"]), reverse=True)
    fields = ["pass", "note", "name", "revision", "category", "futbin_id", "list_price", "trend_pct",
              "trend_7d_pct", "ea_average", "sales", "span_h", "sales_per_hour", "sold_min", "sold_median",
              "sold_max", "bids_pct", "buy_target", "sell_target", "profit", "roi_pct", "profit_per_hour_index",
              "cheapest_hour", "cheapest_hour_pct", "dearest_hour", "dearest_hour_pct", "cheapest_day",
              "cheapest_day_pct", "dearest_day", "dearest_day_pct", "slug", "version"]
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)

    passed = [r for r in results if r["pass"]]
    print(f"\n{len(passed)} carte superano i filtri (≥{args.min_sales_per_hour} vendite/h, ROI ≥{args.min_roi}%):")
    for r in passed[:10]:
        t7 = r.get("trend_7d_pct")
        when = (f"  compra verso le {r['cheapest_hour']} ({r['cheapest_day']}), vendi verso le {r['dearest_hour']}"
                if r.get("cheapest_hour") else "")
        print(f"  {r['name']:<30} compra ≤{r['buy_target']:>8}  vendi {r['sell_target']:>8}  "
              f"+{r['profit']} ({r['roi_pct']}%)  {r['sales_per_hour']}/h  "
              f"7g {t7 if t7 is not None else 'n/d'}%{when}")
    print(f"Dettagli in {args.output}")


if __name__ == "__main__":
    main()
