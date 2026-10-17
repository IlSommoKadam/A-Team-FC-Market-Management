"""Scarica lo storico prezzi dei giocatori da Futbin e lo salva in CSV (formato long).

Uso:
    py futbin_history.py --input players.txt --output prices.csv
"""
import argparse
import csv
import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://www.futbin.com"
DEFAULT_VERSION = "27"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
DAY_MS = 86_400_000
HOUR_MS = 3_600_000

SERIES_RE = re.compile(r'data-(ps|pc)-data="([^"]*)"')
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S)
URL_RE = re.compile(r"futbin\.com/(\d+)/player/(\d+)/([^/?#\s]+)")


def parse_player_line(line, version):
    """Accetta un URL Futbin oppure 'id slug' / 'id/slug'. Ritorna (version, id, slug) o None."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    m = URL_RE.search(line)
    if m:
        return m.group(1), m.group(2), m.group(3)
    parts = re.split(r"[\s/,;]+", line)
    if parts[0].isdigit():
        return version, parts[0], parts[1] if len(parts) > 1 else "player"
    raise ValueError(f"Riga non riconosciuta: {line!r}")


def fetch(session, url, cache_dir, retries, delay):
    if cache_dir:
        cache_file = cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html")
        if cache_file.exists():
            return cache_file.read_text(encoding="utf-8"), True
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, headers=HEADERS, timeout=30)
            if resp.status_code == 200:
                if cache_dir:
                    cache_file.write_text(resp.text, encoding="utf-8")
                return resp.text, False
            if resp.status_code == 404:
                raise RuntimeError("404 Not Found")
            print(f"  HTTP {resp.status_code} (tentativo {attempt}/{retries})", file=sys.stderr)
        except requests.RequestException as exc:
            print(f"  errore rete: {exc} (tentativo {attempt}/{retries})", file=sys.stderr)
        time.sleep(delay * attempt)
    raise RuntimeError(f"impossibile scaricare {url}")


def player_name(page):
    m = TITLE_RE.search(page)
    if not m:
        return ""
    # es. "Pele Icon  EA FC 27 - 95 - Rating and Price | FUTBIN"
    title = html.unescape(m.group(1)).strip()
    return re.split(r"\s+EA FC \d+", title)[0].strip()


def extract_series(page):
    """Ritorna {(platform, granularity): {timestamp_ms: price}} con zeri scartati e punti deduplicati."""
    out = {}
    for platform, raw in SERIES_RE.findall(page):
        try:
            points = json.loads(html.unescape(raw))
        except json.JSONDecodeError:
            continue
        points = [(int(t), int(p)) for t, p in points if p]
        if not points:
            continue
        times = sorted(t for t, _ in points)
        step = min((b - a for a, b in zip(times, times[1:])), default=DAY_MS)
        granularity = "daily" if step >= DAY_MS else "hourly"
        bucket = out.setdefault((platform, granularity), {})
        for t, p in points:
            bucket[t] = p
    return out


def iso(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    ap = argparse.ArgumentParser(description="Storico prezzi Futbin -> CSV")
    ap.add_argument("--input", "-i", default="players.txt",
                    help="file con un giocatore per riga: URL Futbin oppure 'id slug'")
    ap.add_argument("--output", "-o", default="futbin_prices.csv")
    ap.add_argument("--delay", type=float, default=4.0, help="secondi di attesa tra richieste")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--version", default=DEFAULT_VERSION, help="versione FC per righe senza URL")
    ap.add_argument("--cache-dir", default=None, help="cartella per salvare/riusare l'HTML scaricato")
    ap.add_argument("--platform", choices=["ps", "pc", "all"], default="all")
    ap.add_argument("--granularity", choices=["daily", "hourly", "all"], default="all")
    args = ap.parse_args()

    lines = Path(args.input).read_text(encoding="utf-8").splitlines()
    players = [p for p in (parse_player_line(l, args.version) for l in lines) if p]
    cache_dir = Path(args.cache_dir) if args.cache_dir else None
    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    rows = 0
    failed = []
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["player_id", "name", "version", "platform", "granularity", "timestamp_utc", "price"])
        for n, (version, pid, slug) in enumerate(players, 1):
            url = f"{BASE_URL}/{version}/player/{pid}/{slug}"
            print(f"[{n}/{len(players)}] {url}")
            try:
                page, cached = fetch(session, url, cache_dir, args.retries, args.delay)
            except RuntimeError as exc:
                print(f"  SALTATO: {exc}", file=sys.stderr)
                failed.append(url)
                continue
            name = player_name(page)
            series = extract_series(page)
            if not series:
                print("  nessun dato prezzi trovato", file=sys.stderr)
            for (platform, gran), points in sorted(series.items()):
                if args.platform != "all" and platform != args.platform:
                    continue
                if args.granularity != "all" and gran != args.granularity:
                    continue
                for t in sorted(points):
                    writer.writerow([pid, name, version, platform, gran, iso(t), points[t]])
                    rows += 1
                print(f"  {platform} {gran}: {len(points)} punti")
            if not cached and n < len(players):
                time.sleep(args.delay)

    print(f"\nScritte {rows} righe in {args.output}")
    if failed:
        print(f"{len(failed)} giocatori non scaricati:", *failed, sep="\n  ", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
