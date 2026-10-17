"""Scanner occasioni su Futbin per il server (solo libreria standard).

Obiettivo: pochi scambi con profitto assoluto alto, dentro il budget.
1. lista mercato Futbin nella fascia [min_price, max_price], carte con prezzo aggiornato di recente
   (sono le più scambiate);
2. per ogni candidata, pagina vendite: vendite/ora e distribuzione dei prezzi di vendita;
   acquisto = percentile basso, vendita = percentile alto, profitto = vendita x 0,95 - acquisto;
3. per le carte che rendono almeno min_profit: pagina giocatore per trend a 7 giorni e ID EA;
4. ora e giorno migliori: timing personalizzato dalle vendite della carta + Market timing del Data Hub.

Ricerche specifiche: la lista parte sempre dalle carte aggiornate di recente, con i filtri di Futbin.
- market-player-list (60 carte a pagina) accetta prezzo, ruolo, versione, campionato, nazione e club;
- /27/players (30 a pagina, stesso ordine "aggiornate di recente") accetta in piu' overall, PlayStyle,
  PlayStyle+, ruoli EA e piede, e mostra skill, piede debole e statistiche, filtrate qui;
- nome giocatore: /players/search (tutte le versioni della carta con quel nome).

Se Futbin da' meno carte di quelle da analizzare (console, filtri compatibili), l'elenco si completa con
EasySBC (/players filtrato per prezzo, ordinato per meta rating) e le vendite si leggono da fut.gg
(ultime ~100 aste concluse + storico giornaliero per il trend): stessi analyse()/filtri/gain_score.
"""
import gzip
import html
import itertools
import json
import re
import statistics
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import futgg_prices
import market_drift

BASE_URL = "https://www.futbin.com"
VERSION = "27"
EA_TAX = 0.05
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
}
LONDON = ZoneInfo("Europe/London")

ROW_RE = re.compile(r'<tr class="player-row.*?</tr>', re.S)
PLAYER_LINK_RE = re.compile(r'href="/(\d+)/player/(\d+)/([^"]+)" class="table-player-name">([^<]+)</a>')
REVISION_RE = re.compile(r'table-player-revision[^"]*">([^<]+)<')
CELL_RE = r'<td class="table-{name} no-wrap platform-{platform}-only">\s*(.*?)</td>'
SALES_TABLE_RE = re.compile(r'<table class="auctions-table">.*?<tbody[^>]*>(.*?)</tbody>', re.S)
SALES_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.S)
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
DATE_RE = re.compile(r'sales-date-time">([^<]+)<')
SERIES_RE = re.compile(r'data-(ps|pc)-data="([^"]*)"')
# Futbin: og:image e /img/players/<n>.png sono spesso l'assetId (volto del giocatore);
# le carte speciali usano /img/players/p<resourceId>.png nella playercard (definitionId EA).
# Preferire sempre il resourceId con prefisso "p", altrimenti scheda/watchlist puntano all'asset
# e fut.gg/EasySBC rispondono 404 (es. Jonathan David TOTW: 243630 vs 67352494).
SPECIAL_CARD_IMG_RE = re.compile(r"/img/players/p(\d+)\.png")
CARD_IMG_RE = re.compile(r"/img/players/p?(\d+)\.png")
OG_IMG_RE = re.compile(r'og:image" content="[^"]*/img/players/p?(\d+)\.png')
RATING_RE = re.compile(r'class="playercard-\d+-rating">(\d+)')
TIMING_JSON_RE = re.compile(r'\{"byPlatform":')
BASE_REVISIONS = {"normal", "rare", "non-rare", "common"}
# righe di /27/players
ROW_RATING_RE = re.compile(r'table-rating">\s*<div[^>]*>(\d+)<')
ROW_POS_RE = re.compile(r'table-pos-main[^>]*><span>([A-Z]+)</span>')
ROW_SKILLS_RE = re.compile(r'table-skills">(\d)')
ROW_WF_RE = re.compile(r'table-weak-foot">(\d)')
ROW_STAT_RE = re.compile(r'<td class="table-(pace|shooting|passing|dribbling|defending|physicality)">.*?table-key-stats[^>]*>(\d+)<', re.S)
OPTION_RE = r'searchable-{kind}" data-filter-search-key="[^"]*"><a href="/{v}/market-player-list\?{kind}=([^&"]+)[^"]*"[^>]*>(?:<img[^>]*>)?\s*([^<]+)<'

# ---- filtri delle ricerche specifiche
POSITIONS = ["GK", "RB", "RWB", "CB", "LB", "LWB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST"]
# etichette UI: sigla IT (codice EN) — anche posizioni extra della scheda carta
POSITION_LABELS = {
    "GK": "PT (GK)", "SW": "LI (SW)",
    "RWB": "ED (RWB)", "RB": "TD (RB)", "RCB": "DCD (RCB)", "CB": "DC (CB)", "LCB": "DCS (LCB)",
    "LB": "TS (LB)", "LWB": "ES (LWB)",
    "RDM": "CDD (RDM)", "CDM": "CDC (CDM)", "LDM": "CDS (LDM)",
    "RM": "ED (RM)", "RCM": "CCD (RCM)", "CM": "CC (CM)", "LCM": "CCS (LCM)", "LM": "ES (LM)",
    "RAM": "COD (RAM)", "CAM": "COC (CAM)", "LAM": "COS (LAM)",
    "RF": "AD (RF)", "CF": "CA (CF)", "LF": "AS (LF)",
    "RW": "AD (RW)", "RS": "PD (RS)", "ST": "AT (ST)", "LS": "PS (LS)", "LW": "AS (LW)",
}
# sigle IT usate anche nel prefisso dei ruoli EA (es. LB-RB → TS/TD)
POSITION_ABBR = {k: v.split(" (", 1)[0] for k, v in POSITION_LABELS.items()}
PLAYSTYLES = {
    "Finishing": ["Finesse Shot", "Chip Shot", "Power Shot", "Dead Ball", "Precision Header", "Acrobatic",
                  "Low Driven Shot", "Gamechanger"],
    "Passing": ["Incisive Pass", "Pinged Pass", "Long Ball Pass", "Tiki Taka", "Whipped Pass", "Inventive"],
    "Defending": ["Jockey", "Block", "Intercept", "Anticipate", "Slide Tackle", "Aerial Fortress"],
    "Ball Control": ["Technical", "Rapid", "First Touch", "Trickster", "Press Proven", "Quick Step"],
    "Physical": ["Relentless", "Long Throw", "Bruiser", "Enforcer"],
    "Goalkeeper": ["Far Throw", "Footwork", "Cross Claimer", "Rush Out", "Far Reach", "Deflector"],
}
# codice Futbin → etichetta UI italiano (inglese)
ROLES = [
    ("GK_GK", "Portiere (Goalkeeper)"), ("GK_SK", "Portiere libero (Sweeper Keeper)"),
    ("GK_BPK", "Portiere costruttore (Ball-Playing Keeper)"),
    ("LB-RB_FB", "Terzino (Fullback)"), ("LB-RB_WB", "Esterno difensivo (Wingback)"),
    ("LB-RB_FAB", "Falso terzino (Falseback)"),
    ("LB-RB_AWB", "Esterno offensivo (Attacking Wingback)"),
    ("LB-RB_IWB", "Esterno invertito (Inverted Wingback)"),
    ("CB_D", "Difensore (Defender)"), ("CB_S", "Stopper (Stopper)"),
    ("CB_BPD", "Difensore costruttore (Ball-Playing Defender)"),
    ("CB_WDB", "Difensore laterale (Wide Back)"),
    ("CM_BTB", "Centrocampista completo (Box-to-Box)"), ("CM_H", "Mediano (Holding)"),
    ("CM_DLP", "Regista (Deep-Lying Playmaker)"), ("CM_PL", "Playmaker (Playmaker)"),
    ("CM_HW", "Semi-ala (Half Winger)"), ("CDM_H", "Mediano (Holding)"),
    ("CDM_DLP", "Regista (Deep-Lying Playmaker)"), ("CDM_CH", "Mediano centrale (Centre Half)"),
    ("CDM_WH", "Mediano laterale (Wide Half)"), ("CDM_BC", "Insertore (Box Crasher)"),
    ("CAM_PL", "Playmaker (Playmaker)"), ("CAM_HW", "Semi-ala (Half Winger)"),
    ("CAM_SS", "Seconda punta (Shadow Striker)"), ("CAM_C10", "Numero 10 (Classic 10)"),
    ("LM-RM_W", "Ala (Winger)"), ("LM-RM_WP", "Playmaker laterale (Wide Playmaker)"),
    ("LM-RM_WM", "Centrocampista laterale (Wide Midfielder)"),
    ("LM-RM_IF", "Interno d'attacco (Inside Forward)"), ("LW-RW_W", "Ala (Winger)"),
    ("LW-RW_WP", "Playmaker laterale (Wide Playmaker)"),
    ("LW-RW_IF", "Interno d'attacco (Inside Forward)"),
    ("ST_AF", "Punta avanzata (Advanced Forward)"), ("ST_TF", "Prima punta (Target Forward)"),
    ("ST_F9", "Falso nove (False 9)"), ("ST_PO", "Riempitore d'area (Poacher)"),
]
STAT_KEYS = {"pace": "pace", "shooting": "shooting", "passing": "passing", "dribbling": "dribbling",
             "defending": "defending", "physical": "physicality"}
LIST_KEYS = ("positions", "versions", "leagues", "nations", "clubs", "playstyles", "playstyles_plus", "roles")
INT_KEYS = ("min_price", "max_price", "rating_min", "rating_max", "skills_min", "wf_min", "min_profit",
            "min_sales_per_hour", "top", *(f"{k}_min" for k in STAT_KEYS))
# ripiego EasySBC + fut.gg: solo filtri che EasySBC sa applicare (versioni, PlayStyle, ruoli... no)
EASYSBC_LIST = "https://api-fc" + VERSION + ".easysbc.io/players?v2&page={page}&sort-meta-rating&{query}"
EXTRA_FILTER_KEYS = {"min_price", "max_price", "min_profit", "min_sales_per_hour", "top", "rating_min",
                     "rating_max", "positions", "pos_type", "leagues", "nations", "clubs"}
EXTRA_MAX_PAGES = 6  # 24 carte a pagina
MAX_PS_EITHER = 3  # PlayStyle "base o +": ognuno raddoppia le liste da leggere


class Fetcher:
    """GET con pausa minima tra richieste (gentile con Futbin) e qualche tentativo."""

    def __init__(self, delay=3.0, retries=3, cancel=None):
        self.delay = delay
        self.retries = retries
        self.cancel = cancel or (lambda: False)
        self.last = 0.0
        self.count = 0

    def get(self, path):
        url = path if path.startswith("http") else BASE_URL + path
        for attempt in range(1, self.retries + 1):
            if self.cancel():
                raise RuntimeError("scansione annullata")
            wait = self.last + self.delay - time.time()
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.count += 1
            try:
                req = urllib.request.Request(url, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                    enc = r.headers.get("Content-Encoding", "")
                if enc == "gzip":
                    data = gzip.decompress(data)
                elif enc == "deflate":
                    data = zlib.decompress(data)
                return data.decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise RuntimeError(f"404 {url}")
                err = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                err = str(e)
            time.sleep(self.delay * attempt)
        raise RuntimeError(f"impossibile scaricare {url}: {err}")


# --------------------------------------------------------------------------- parsing
def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s)).strip()


def parse_coins(text):
    t = strip_tags(text).replace(",", "").split()
    if not t:
        return None
    m = re.match(r"^([\d.]+)([KM]?)$", t[0])
    if not m:
        return None
    return int(float(m.group(1)) * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2)])


def ea_step(price):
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


BAND_STEPS = (1_000, 3_000, 10_000, 30_000, 100_000, 300_000, 1_000_000, 3_000_000, 10_000_000)


def price_bands(min_price, max_price, n_max):
    """Sotto-fasce [lo, hi] di [min_price, max_price] sui gradini 1-3-10, al piu' n_max; si saltano i
    gradini troppo vicini agli estremi (sotto-fasce strettissime)."""
    cuts = [s for s in BAND_STEPS if min_price * 1.5 <= s <= max_price / 1.5]
    if len(cuts) + 1 > n_max:  # troppe: si tengono n_max - 1 gradini distribuiti sulla fascia
        cuts = [cuts[round((k + 1) * (len(cuts) + 1) / n_max) - 1] for k in range(n_max - 1)]
    edges = [min_price, *cuts, max_price]
    return [(lo if i == 0 else lo + ea_step(lo), hi) for i, (lo, hi) in enumerate(zip(edges, edges[1:]))]


def percentile(values, q):
    idx = (len(values) - 1) * q
    lo, hi = int(idx), min(int(idx) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (idx - lo)


# --------------------------------------------------------------------------- filtri
def clean_filters(raw):
    """Normalizza i filtri di una ricerca (dashboard/API): liste, interi, valori ammessi."""
    raw = raw or {}
    out = {}
    for k in LIST_KEYS:
        v = raw.get(k) or []
        if isinstance(v, str):
            v = v.split(",")
        v = [str(x).strip() for x in v if str(x).strip()]
        if k in ("leagues", "nations", "clubs"):
            v = [x for x in v if x.isdigit()]
        if v:
            out[k] = v
    for k in INT_KEYS:
        try:
            v = int(raw.get(k) or 0)
        except (TypeError, ValueError):
            v = 0
        if v > 0:
            out[k] = v
    if raw.get("pos_type") in ("main", "alt"):
        out["pos_type"] = raw["pos_type"]
    if raw.get("role_level") in ("+", "++"):
        out["role_level"] = raw["role_level"]
    if raw.get("foot") in ("Left", "Right"):
        out["foot"] = raw["foot"]
    name = str(raw.get("player_name") or "").strip()[:60]
    if name:
        out["player_name"] = name
    return out


def local_filters(filters):
    """Filtri applicati qui sulle righe di /27/players (Futbin non li ha nell'URL)."""
    return {k: v for k, v in filters.items() if k in ("skills_min", "wf_min") or
            (k.endswith("_min") and k[:-4] in STAT_KEYS)}


def uses_players_page(filters):
    return bool(local_filters(filters)) or any(
        k in filters for k in ("rating_min", "rating_max", "playstyles", "playstyles_plus", "roles", "foot"))


def list_query(filters, platform, min_price, max_price, page):
    q = {f"{platform}_price": f"{min_price}-{max_price}"}
    if filters.get("positions"):
        q["position"] = ",".join(filters["positions"])
        if filters.get("pos_type"):
            q["pos_type"] = filters["pos_type"]
    for key, param in (("versions", "version"), ("leagues", "league"), ("nations", "nation"), ("clubs", "club")):
        if filters.get(key):
            q[param] = ",".join(filters[key])
    if filters.get("rating_min") or filters.get("rating_max"):
        q["player_rating"] = f"{filters.get('rating_min', 40)}-{filters.get('rating_max', 99)}"
    if filters.get("playstyles"):
        q["playstyles"] = ",".join(filters["playstyles"])
    if filters.get("playstyles_plus"):
        q["playstylesplus"] = ",".join(filters["playstyles_plus"])
    if filters.get("roles"):
        q["roles"] = ",".join(r + filters.get("role_level", "") for r in filters["roles"])
    if filters.get("foot"):
        q["foot"] = filters["foot"]
    q.update(sort=f"{platform}_updated", order="desc", page=page)
    path = "players" if uses_players_page(filters) else "market-player-list"
    return f"/{VERSION}/{path}?" + urllib.parse.urlencode(q, safe=",")


def matches_local(card, filters):
    if filters.get("skills_min") and (card.get("skills") or 0) < filters["skills_min"]:
        return False
    if filters.get("wf_min") and (card.get("weak_foot") or 0) < filters["wf_min"]:
        return False
    for k, col in STAT_KEYS.items():
        need = filters.get(f"{k}_min")
        if need and (card.get("stats", {}).get(col) or 0) < need:
            return False
    return True


def search_by_name(f, query):
    """Tutte le carte Futbin il cui nome corrisponde a ``query`` (autocomplete / filtro nome)."""
    path = "/players/search?" + urllib.parse.urlencode({
        "targetPage": "PLAYER_PAGE", "query": query, "year": VERSION, "evolutions": "false",
    })
    try:
        data = json.loads(f.get(path))
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    cards, seen = [], set()
    for p in data:
        url = ((p.get("location") or {}).get("url") or "").strip()
        m = re.match(rf"/{VERSION}/player/(\d+)/([^/?#]+)", url)
        if not m:
            continue
        fid = int(m.group(1))
        if fid in seen:
            continue
        seen.add(fid)
        rating = (p.get("ratingSquare") or {}).get("rating")
        try:
            rating = int(rating) if rating is not None and str(rating).strip().isdigit() else None
        except (TypeError, ValueError):
            rating = None
        cards.append({
            "futbin_id": fid, "slug": m.group(2),
            "name": html.unescape(str(p.get("name") or "")).strip(),
            "revision": html.unescape(str(p.get("version") or "")).strip(),
            "list_price": None, "rating": rating, "position": str(p.get("position") or ""),
        })
    return cards


def playstyles_either(filters):
    """PlayStyle scelti sia base sia +: vuol dire l'uno o l'altro."""
    plus = set(filters.get("playstyles_plus") or [])
    return [p for p in filters.get("playstyles") or [] if p in plus]


def playstyle_variants(filters):
    """Futbin tratta PlayStyle e PlayStyle+ come esclusivi (nessuna carta li ha entrambi): per l'"uno o
    l'altro" si legge una lista per ogni combinazione base/+ e si uniscono le carte."""
    either = playstyles_either(filters)
    out = []
    for combo in itertools.product((False, True), repeat=len(either)):
        plus = dict(zip(either, combo))
        out.append({**filters,
                    "playstyles": [p for p in filters.get("playstyles") or [] if not plus.get(p, False)],
                    "playstyles_plus": [p for p in filters.get("playstyles_plus") or [] if plus.get(p, True)]})
    return out


def market_list(f, platform, min_price, max_price, page, filters=None):
    """Carte aggiornate di recente (le piu' scambiate) nella fascia di prezzo, con i filtri della ricerca.
    Ritorna (carte, altre pagine possibili)."""
    cards, more, seen = [], False, set()
    for variant in playstyle_variants(filters or {}):
        rows = _market_page(f, platform, min_price, max_price, page, variant)
        more = more or len(rows) >= (30 if uses_players_page(variant) else 60)
        for c in rows:
            if c["futbin_id"] not in seen:
                seen.add(c["futbin_id"])
                cards.append(c)
    return cards, more


def _market_page(f, platform, min_price, max_price, page, filters):
    page_html = f.get(list_query(filters, platform, min_price, max_price, page))
    cards = []
    for row in ROW_RE.findall(page_html):
        link = PLAYER_LINK_RE.search(row)
        if not link:
            continue
        price = re.search(CELL_RE.format(name="price", platform=platform), row, re.S)
        rev = REVISION_RE.search(row)
        card = {
            "futbin_id": int(link.group(2)), "slug": link.group(3),
            "name": html.unescape(link.group(4)).strip(),
            "revision": html.unescape(rev.group(1)).strip() if rev else "",
            "list_price": parse_coins(price.group(1)) if price else None,
        }
        rating, pos = ROW_RATING_RE.search(row), ROW_POS_RE.search(row)
        if rating:  # solo /27/players
            sk, wf = ROW_SKILLS_RE.search(row), ROW_WF_RE.search(row)
            card.update(rating=int(rating.group(1)), position=pos.group(1) if pos else "",
                        skills=int(sk.group(1)) if sk else None, weak_foot=int(wf.group(1)) if wf else None,
                        stats={k: int(v) for k, v in ROW_STAT_RE.findall(row)})
        cards.append(card)
    return cards


def filter_options(f):
    """Valori dei filtri: campionati, nazioni e versioni presi da Futbin (cambiano con le promo)."""
    page_html = f.get(f"/{VERSION}/market-player-list")
    opts = {}
    for kind, key in (("league", "leagues"), ("nation", "nations"), ("version", "versions")):
        seen = {}
        for value, label in re.findall(OPTION_RE.format(kind=kind, v=VERSION), page_html):
            seen.setdefault(html.unescape(value), html.unescape(label).strip())
        opts[key] = sorted(([v, n] for v, n in seen.items()), key=lambda x: x[1].lower())
    opts.update(positions=POSITIONS, position_labels=POSITION_LABELS, position_abbr=POSITION_ABBR,
                playstyles=PLAYSTYLES, roles=ROLES, stats=list(STAT_KEYS))
    return opts


def card_slug(card):
    """Slug Futbin; 'x' basta: la pagina risponde comunque con il giocatore giusto."""
    return card.get("slug") or "x"


def sales(f, card, platform):
    page_html = f.get(f"/{VERSION}/sales/{card['futbin_id']}/{card_slug(card)}?platform={platform}")
    table = SALES_TABLE_RE.search(page_html)
    if not table:
        return []
    year = datetime.now().year
    now = datetime.now()
    out = []
    for row in SALES_ROW_RE.findall(table.group(1)):
        if "fa-check" not in row:
            continue
        date = DATE_RE.search(row)
        tds = TD_RE.findall(row)
        if not date or len(tds) < 3:
            continue
        sold = parse_coins(tds[2])
        try:
            when = datetime.strptime(f"{year} {date.group(1).strip()}", "%Y %b %d, %I:%M %p")
        except ValueError:
            continue
        # a inizio anno le date "Dec …" senza anno sono dell'anno precedente
        if when > now.replace(microsecond=0) and (when - now).days > 1:
            when = when.replace(year=year - 1)
        if sold:
            out.append((when, sold))
    return out


def analyse(sold, buy_q, sell_q):
    if len(sold) < 5:
        return None
    times = [t for t, _ in sold]
    span_h = max((max(times) - min(times)).total_seconds() / 3600, 1 / 60)
    prices = sorted(p for _, p in sold)
    buy = round_down(percentile(prices, buy_q))
    sell = round_down(percentile(prices, sell_q))
    per_hour = len(sold) / span_h
    profit = int(sell * (1 - EA_TAX) - buy)
    # scambi dell'ultima settimana: Futbin mostra ~500 vendite, per le carte molto scambiate
    # coprono meno di 7 giorni e si stima dal ritmo orario
    week_ago = max(times) - timedelta(days=7)
    sales_7d = (sum(1 for t in times if t >= week_ago) if span_h >= 7 * 24
                else round(per_hour * 7 * 24))
    return {
        "sales_per_hour": round(per_hour, 1),
        "sold_median": int(statistics.median(prices)),
        "buy_target": buy, "sell_target": sell, "profit": profit,
        "roi_pct": round(profit / buy * 100, 2) if buy else None,
        # quante vendite all'ora avvengono a un prezzo <= acquisto: stima di quanto spesso si riesce a comprare
        "buys_per_hour": round(per_hour * sum(1 for p in prices if p <= buy) / len(prices), 1),
        "sales_7d": sales_7d,
    }


def gain_score(r):
    """Guadagno probabile: profitto a scambio x scambi/ora dell'ultima settimana (tetto 60/h,
    oltre non si riesce comunque a comprare di piu'). Ordina i risultati della ricerca."""
    per_hour = min((r.get("sales_7d") or 0) / (7 * 24), 60)
    return int(r.get("profit", 0) * per_hour)


def _series_on_page(page_html, platform):
    """Serie prezzo dalla pagina giocatore: [(granularity, [[ts_sec, price], ...]), ...]."""
    out = []
    for plat, raw in SERIES_RE.findall(page_html):
        if plat != platform:
            continue
        try:
            points = [(int(t), int(p)) for t, p in json.loads(html.unescape(raw)) if p]
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if len(points) < 2:
            continue
        times = sorted(t for t, _ in points)
        step = min(b - a for a, b in zip(times, times[1:]))
        gran = "daily" if step >= 86_400_000 else "hourly"
        # Futbin usa millisecondi; la scheda lavora in secondi epoch
        out.append((gran, sorted([t // 1000, p] for t, p in points)))
    return out


def price_history(f, card, platform, days=7):
    """Andamento prezzi dalla pagina giocatore Futbin (preferisce orario, poi giornaliero)."""
    page_html = f.get(f"/{VERSION}/player/{card['futbin_id']}/{card_slug(card)}")
    cutoff = time.time() - days * 86400
    hourly, daily = [], []
    for gran, pts in _series_on_page(page_html, platform):
        window = [p for p in pts if p[0] >= cutoff]
        if len(window) < 2:
            window = pts[-min(len(pts), 60):]
        if len(window) < 2:
            continue
        if gran == "hourly" and len(window) >= len(hourly):
            hourly = window
        elif gran == "daily" and len(window) >= len(daily):
            daily = window
    return hourly if len(hourly) >= 2 else daily


def ea_id_from_page(page_html):
    """ID EA (definitionId) della carta dalla pagina giocatore Futbin (immagine della carta)."""
    m = (SPECIAL_CARD_IMG_RE.search(page_html) or CARD_IMG_RE.search(page_html)
         or OG_IMG_RE.search(page_html))
    return int(m.group(1)) if m else None


def player_details(f, card, platform):
    """ID EA (definitionId), valutazione e trend 7 giorni dalla pagina giocatore."""
    page_html = f.get(f"/{VERSION}/player/{card['futbin_id']}/{card_slug(card)}")
    rating = RATING_RE.search(page_html)
    daily = {}
    for gran, pts in _series_on_page(page_html, platform):
        if gran != "daily":
            continue
        daily.update({t * 1000: p for t, p in pts})
    return {"ea_id": ea_id_from_page(page_html),
            "rating": int(rating.group(1)) if rating else None,
            "trend_7d_pct": trend_7d(daily)}


def trend_7d(daily):
    """Variazione % tra l'ultimo prezzo giornaliero e quello di ~7 giorni prima ({ts_ms: prezzo})."""
    if len(daily) < 2:
        return None
    last = max(daily)
    past = min(daily, key=lambda t: abs(t - (last - 7 * 86_400_000)))
    if past == last or not daily[past]:
        return None
    return round((daily[last] - daily[past]) / daily[past] * 100, 2)


def market_timing(f, platform):
    page_html = f.get(f"/{VERSION}/market-timing")
    for m in TIMING_JSON_RE.finditer(page_html):
        try:
            data, _ = json.JSONDecoder().raw_decode(page_html[m.start():])
        except json.JSONDecodeError:
            continue
        plat = data.get("byPlatform", {}).get(platform, {})
        if "clock" in plat:
            return plat
    return None


def card_category(revision):
    r = revision.lower()
    if r in BASE_REVISIONS:
        return "base"
    return "icon-hero" if ("icon" in r or "hero" in r) else "special"


def price_band(price):
    return "400-1k" if price < 1_000 else "1k-10k" if price < 10_000 else "10k-100k" if price < 100_000 else "100k"


def _curve(entries, band, category, key, window=None):
    for b, c in ((band, category), (band, "all"), ("all", category), ("all", "all")):
        for e in entries:
            if e["band"] == b and e["category"] == c and e.get(key) and (window is None or e["window"] == window):
                return e[key]
    return None


def _local_hour(london_hour):
    uk = datetime.now(LONDON).replace(hour=london_hour, minute=0, second=0, microsecond=0)
    return uk.astimezone().hour


def timing_for(timing, price, revision):
    """Orari aggregati Futbin (fascia prezzo + categoria). Chiavi senza prefisso = hub."""
    if not timing:
        return {}
    band, cat = price_band(price), card_category(revision)
    out = {}
    hours = _curve(timing["clock"], band, cat, "hours")
    if hours:
        lo, hi = min(hours, key=lambda h: h["value"]), max(hours, key=lambda h: h["value"])
        out.update(cheapest_hour=_local_hour(lo["londonHour"]), cheapest_hour_pct=lo["value"],
                   dearest_hour=_local_hour(hi["londonHour"]), dearest_hour_pct=hi["value"])
    days = _curve(timing.get("weekdays", []), band, cat, "weekdays", window="30")
    if days:
        lo, hi = min(days, key=lambda d: d["value"]), max(days, key=lambda d: d["value"])
        out.update(cheapest_day=lo["label"], dearest_day=hi["label"])
    return out


DAYS_IT = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")


def personal_timing(sold, min_sales=20, min_per_bucket=2):
    """Ora/giorno più economici e cari stimati dalle vendite di questa carta.

    Usa la mediana del prezzo per fascia oraria / giorno della settimana.
    Ritorna chiavi ``personal_*``; vuoto se i campioni non bastano.
    """
    if len(sold) < min_sales:
        return {}
    by_hour, by_day = {}, {}
    for when, price in sold:
        by_hour.setdefault(when.hour, []).append(price)
        by_day.setdefault(when.weekday(), []).append(price)
    hours = [(h, statistics.median(ps)) for h, ps in by_hour.items() if len(ps) >= min_per_bucket]
    if len(hours) < 2:
        return {}
    lo_h, hi_h = min(hours, key=lambda x: x[1]), max(hours, key=lambda x: x[1])
    out = {"personal_cheapest_hour": lo_h[0], "personal_dearest_hour": hi_h[0],
           "personal_samples": len(sold)}
    days = [(d, statistics.median(ps)) for d, ps in by_day.items() if len(ps) >= min_per_bucket]
    if len(days) >= 2:
        lo_d, hi_d = min(days, key=lambda x: x[1]), max(days, key=lambda x: x[1])
        out.update(personal_cheapest_day=DAYS_IT[lo_d[0]], personal_dearest_day=DAYS_IT[hi_d[0]])
    return out


# --------------------------------------------------------------------------- ripiego EasySBC + fut.gg
def name_key(name):
    """Nome senza accenti e maiuscole, per riconoscere la stessa carta tra siti diversi."""
    n = unicodedata.normalize("NFKD", str(name or ""))
    return " ".join("".join(ch for ch in n if not unicodedata.combining(ch)).lower().split())


def extra_sources_ok(filters, platform):
    return platform == "ps" and set(filters) <= EXTRA_FILTER_KEYS


def easysbc_list(f, min_price, max_price, page, filters=None):
    """Carte scambiabili EasySBC nella fascia di prezzo console. futbin_id = -ID EA: chiave dei risultati
    (Segui, scheda) per le carte senza pagina Futbin."""
    filters = filters or {}
    q = {"priceMin": min_price, "priceMax": max_price}
    if filters.get("rating_min"):
        q["ratingMin"] = filters["rating_min"]
    if filters.get("rating_max"):
        q["ratingMax"] = filters["rating_max"]
    for key, param in (("positions", "position"), ("leagues", "league"), ("nations", "country"),
                       ("clubs", "club")):
        if filters.get(key):
            q[param] = ",".join(filters[key])
    data = json.loads(f.get(EASYSBC_LIST.format(page=page, query=urllib.parse.urlencode(q, safe=","))))
    cards = []
    for p in data.get("players") or []:
        price, rid = p.get("price") or 0, p.get("resourceId")
        if (not rid or p.get("untradeable") or (p.get("priceInfo") or {}).get("source") != "market"
                or not min_price <= price <= max_price):
            continue
        main = p.get("preferredPosition") or ""
        if filters.get("positions"):
            pos = {main} if filters.get("pos_type") == "main" else {main, *(p.get("possiblePositions") or [])}
            if not pos & set(filters["positions"]):
                continue
        cards.append({
            "futbin_id": -int(rid), "ea_id": int(rid), "slug": "", "name": str(p.get("name") or "").strip(),
            "card_name": str(p.get("cardName") or "").strip(),
            "revision": "Normal" if p.get("versionId") == 0 else "Special",
            "list_price": int(price), "rating": p.get("rating"), "position": main, "source": "easysbc",
        })
    return cards, int(data.get("totalPages") or 0)


def _utc_to_local(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone().replace(tzinfo=None)


def futgg_sales(ea_id, platform):
    """(vendite [(datetime locale, prezzo)], trend 7 giorni %) dal dettaglio prezzi fut.gg."""
    detail = futgg_prices.fetch_detail(ea_id, platform="ps5" if platform == "ps" else platform)
    sold = []
    for a in detail.get("completedAuctions") or []:
        try:
            if a.get("soldPrice"):
                sold.append((_utc_to_local(a["soldDate"]), int(a["soldPrice"])))
        except (KeyError, TypeError, ValueError):
            continue
    daily = {}
    for h in detail.get("history") or []:
        try:
            if h.get("price"):
                daily[int(_utc_to_local(h["date"]).timestamp() * 1000)] = int(h["price"])
        except (KeyError, TypeError, ValueError):
            continue
    return sold, trend_7d(daily)


def same_card(card, futbin_cards):
    """La carta EasySBC e' gia' tra quelle Futbin? Futbin in lista non da' l'ID EA: stesso nome e prezzo
    entro il 20% (versioni diverse dello stesso giocatore hanno di solito prezzi lontani)."""
    names = {name_key(card["name"]), name_key(card.get("card_name"))} - {""}
    for c in futbin_cards:
        if name_key(c["name"]) in names and c.get("list_price") and \
                abs(c["list_price"] - card["list_price"]) <= 0.2 * max(c["list_price"], card["list_price"]):
            return True
    return False


def extra_candidates(f, need, min_price, max_price, filters, futbin_cards, progress=lambda msg: None):
    """Fino a ``need`` carte EasySBC non gia' tra le candidate Futbin."""
    out, seen = [], set()
    for page in range(1, EXTRA_MAX_PAGES + 1):
        progress(f"Futbin non basta: lista EasySBC {min_price}-{max_price}, pagina {page}")
        cards, pages = easysbc_list(f, min_price, max_price, page, filters)
        for c in cards:
            if c["ea_id"] in seen or same_card(c, futbin_cards):
                continue
            seen.add(c["ea_id"])
            out.append(c)
            if len(out) >= need:
                return out
        if page >= pages:
            break
    return out


# --------------------------------------------------------------------------- scansione
def coins_it(n):
    return f"{int(n):,}".replace(",", ".")


def pct_it(frac):
    """0.05 -> '5%', 0.075 -> '7,5%'."""
    return f"{round(frac * 100, 2):g}".replace(".", ",") + "%"


def base_profit(min_profit, roi_top, roi_base):
    """Profitto minimo BASE: quello TOP scalato come i rendimenti (4.000 con TOP 10% e BASE 5% -> 2.000).
    Al prezzo minimo della ricerca (profitto TOP / TOP) e' esattamente il rendimento BASE."""
    return int(min_profit * min(roi_base, roi_top) / roi_top) if roi_top else min_profit


def scan_summary(info, filters, min_profit, max_roi_guess, top, roi_base=0.05):
    """Una riga per app e dashboard: fascia di prezzo usata (e perche') e quante carte ha trovato ogni fonte."""
    parts = [f"Profitto minimo TOP {coins_it(min_profit)} ({pct_it(max_roi_guess)}), "
             f"BASE {coins_it(base_profit(min_profit, max_roi_guess, roi_base))} ({pct_it(roi_base)})"]
    if info.get("source") != "name":
        why = []
        if not filters.get("min_price") and info["min_price"] > 1_000:
            why.append(f"minimo = profitto TOP {coins_it(min_profit)} ÷ {pct_it(max_roi_guess)}")
        if info.get("max_by") == "single":
            why.append("massimo = max singolo acquisto")
        elif info.get("max_by") == "total":
            why.append("massimo = max totale, crediti − riserva − in corso")
        parts.append(f"Fascia {coins_it(info['min_price'])}–{coins_it(info['max_price'])}"
                     + (f" ({', '.join(why)})" if why else ""))
    if "candidates" in info:
        n, extra = info["candidates"], info.get("extra_candidates")
        found = f"{n} carte trovate su {top} cercate"
        if extra is not None:
            found += f": {n - extra} Futbin + {extra} EasySBC"
        elif info.get("source") != "name" and n < top:
            found += ": solo Futbin (EasySBC non usato con questi filtri o piattaforma)"
        parts.append(found)
    if info.get("extra_error"):
        parts.append(f"EasySBC non raggiungibile: {info['extra_error']}")
    if "analyzed" in info and info["analyzed"] < info.get("candidates", 0):
        parts.append(f"{info['analyzed']} con vendite utilizzabili")
    return " · ".join(parts)


def apply_drift(r, drift_pct_day, calendar=True, hold_hours=24):
    """Abbassa il prezzo di rivendita del calo atteso tra acquisto e vendita (mai lo alza)."""
    measured = r["trend_7d_pct"] / 7 if r.get("trend_7d_pct") is not None else None
    pct = market_drift.expected_pct_day(measured, drift_pct_day, calendar=calendar)
    r["drift_pct_day"] = pct
    r["sell_target_raw"] = r["sell_target"]
    if pct < 0:
        r["sell_target"] = round_down(market_drift.project(r["sell_target"], pct, hold_hours))
        r["profit"] = int(r["sell_target"] * (1 - EA_TAX) - r["buy_target"])
        r["roi_pct"] = round(r["profit"] / r["buy_target"] * 100, 2) if r["buy_target"] else None
    return r


def scan(budget, min_profit, platform="ps", buy_q=0.1, sell_q=0.75, min_sales_per_hour=5.0,
         max_drop_7d=10.0, max_roi_guess=0.10, pages=2, top=20, delay=3.0,
         progress=lambda msg: None, cancel=None, filters=None, drift_pct_day=0.0, calendar=True,
         hold_hours=24, roi_base=0.05, max_buy=0):
    """Ritorna (risultati ordinati per guadagno probabile, info). Ogni risultato con 'ok' True supera tutti i filtri.

    La fascia di prezzo parte da min_profit / max_roi_guess (rendimento TOP): sotto quel prezzo è
    irrealistico guadagnare min_profit con un solo scambio. Rendimento netto sotto roi_base (BASE):
    fuori parametri; ogni risultato ha tier "TOP", "BASE" o "". Una ricerca specifica (filters) puo' fissare fascia,
    profitto minimo, vendite/ora minime e numero di carte analizzate.

    I prezzi tendono a scendere: il prezzo di rivendita viene abbassato del calo atteso nelle
    hold_hours ore tra acquisto e vendita (market_drift, con calendario Weekend League e trend 7 giorni)."""
    filters = clean_filters(filters)
    min_profit = filters.get("min_profit", min_profit)  # profitto minimo TOP
    roi_base = min(roi_base, max_roi_guess)
    min_profit_base = base_profit(min_profit, max_roi_guess, roi_base)
    min_sales_per_hour = filters.get("min_sales_per_hour", min_sales_per_hour)
    top = min(filters.get("top", top), 100)
    f = Fetcher(delay=delay, cancel=cancel)
    # tetto: max totale (budget = crediti - riserva - in corso), max singolo acquisto, filtro della ricerca
    caps = {"total": budget, "single": max_buy or budget}
    if filters.get("max_price"):
        caps["filter"] = filters["max_price"]
    max_by = min(caps, key=lambda k: (caps[k], k != "filter"))
    max_price = round_down(caps[max_by])
    min_price = max(1_000, round_down(filters.get("min_price") or min_profit / max_roi_guess))
    by_name = bool(filters.get("player_name"))
    info = {"min_price": min_price, "max_price": max_price, "max_by": max_by, "min_profit_base": min_profit_base, "requests": 0, "candidates": 0,
            "source": "name" if by_name else ("players" if uses_players_page(filters) else "market")}
    if len(playstyles_either(filters)) > MAX_PS_EITHER:
        info["error"] = f"al massimo {MAX_PS_EITHER} PlayStyle con base e + insieme (uno o l'altro)"
        return [], info
    if not by_name and max_price < min_price:
        if max_by == "filter":
            info["error"] = f"fascia di prezzo vuota: da {min_price:,} a {max_price:,}".replace(",", ".")
        else:
            info["error"] = (f"{'max singolo acquisto' if max_by == 'single' else 'budget'} {max_price:,} "
                             f"troppo basso per un profitto di {min_profit:,} "
                             f"(servono carte da almeno {min_price:,})").replace(",", ".")
        info["summary"] = scan_summary(info, filters, min_profit, max_roi_guess, top, roi_base)
        return [], info

    candidates, seen = [], set()
    if by_name:
        # ricerca per nome: tutte le versioni della carta su Futbin (non la lista mercato)
        progress(f"Cerco «{filters['player_name']}» su Futbin…")
        for c in search_by_name(f, filters["player_name"]):
            if c["futbin_id"] in seen:
                continue
            if filters.get("rating_min") and (c.get("rating") or 0) < filters["rating_min"]:
                continue
            if filters.get("rating_max") and (c.get("rating") or 99) > filters["rating_max"]:
                continue
            if filters.get("positions") and c.get("position") and c["position"] not in filters["positions"]:
                continue
            seen.add(c["futbin_id"])
            candidates.append(c)
            if len(candidates) >= top:
                break
    else:
        # /27/players ha 30 carte a pagina (market-player-list 60) e i filtri locali ne scartano altre:
        # si scorrono piu' pagine finche' le candidate bastano
        # La lista e' ordinata per aggiornamento recente e le carte economiche si aggiornano piu' spesso:
        # su tutta la fascia uscirebbero solo carte vicine al prezzo minimo. Si divide la fascia in
        # sotto-fasce e si prende una quota di candidate da ognuna.
        per_page = 30 if info["source"] == "players" else 60
        bands = price_bands(min_price, max_price, max(1, top // 4))
        quota = -(-top // len(bands))
        band_pages = max(1, -(-quota // per_page)) + (3 if local_filters(filters) else 0)
        max_pages = max(pages, -(-top // per_page) + 1) + (3 if local_filters(filters) else 0)
        per_band = [[] for _ in bands]
        next_page, open_band = [1] * len(bands), [True] * len(bands)
        info["bands"] = [f"{lo}-{hi}" for lo, hi in bands]

        def read_page(i):
            lo, hi = bands[i]
            progress(f"Lista mercato Futbin {lo}-{hi}, pagina {next_page[i]}")
            rows, more = market_list(f, platform, lo, hi, next_page[i], filters)
            next_page[i] += 1
            for c in rows:
                if (c["futbin_id"] not in seen and c["list_price"] and lo <= c["list_price"] <= hi
                        and matches_local(c, filters)):
                    seen.add(c["futbin_id"])
                    per_band[i].append(c)
            if not more:
                open_band[i] = False

        for i in range(len(bands)):
            while open_band[i] and len(per_band[i]) < quota and next_page[i] <= band_pages:
                read_page(i)
        # sotto-fasce povere: si completa con le altre, una pagina alla volta
        while sum(map(len, per_band)) < top:
            todo = [i for i in range(len(bands)) if open_band[i] and next_page[i] <= max_pages]
            if not todo:
                break
            for i in todo:
                read_page(i)
        # alternate tra le sotto-fasce, dalla piu' cara: il taglio a top non ne svuota nessuna
        for k in range(max(map(len, per_band))):
            candidates += [b[k] for b in reversed(per_band) if k < len(b)]
        if len(candidates) < top and extra_sources_ok(filters, platform):
            try:
                extra = extra_candidates(Fetcher(delay=1.0, retries=2, cancel=cancel), top - len(candidates),
                                         min_price, max_price, filters, candidates, progress)
            except (RuntimeError, ValueError) as e:  # EasySBC giu': si resta con le carte Futbin
                if "annullata" in str(e):
                    raise
                extra, info["extra_error"] = [], str(e)
            candidates += extra
            info["extra_candidates"] = len(extra)
    info["candidates"] = len(candidates)
    if not candidates:
        info.update(requests=f.count,
                    error=("nessuna carta Futbin con quel nome" if by_name
                           else "nessuna carta di Futbin rispetta i filtri in questa fascia di prezzo"))
        info["summary"] = scan_summary(info, filters, min_profit, max_roi_guess, top, roi_base)
        return [], info

    results = []
    for n, card in enumerate(candidates[:top], 1):
        extra = card.get("source") == "easysbc"
        progress(f"Vendite {n}/{min(top, len(candidates))}{' (fut.gg)' if extra else ''}: {card['name']}")
        trend = {}
        try:
            if extra:
                if cancel and cancel():
                    raise RuntimeError("scansione annullata")
                sold, t7 = futgg_sales(card["ea_id"], platform)
                trend = {"trend_7d_pct": t7}
            else:
                sold = sales(f, card, platform)
            stats = analyse(sold, buy_q, sell_q)
        except RuntimeError as e:
            if "annullata" in str(e):
                raise
            continue
        if not stats:
            continue
        row = {"source": "futbin", **card, **stats, **trend, "category": card_category(card["revision"]),
               "ok": True, "note": "",
               # vendite recenti [epoch, prezzo]: andamento del prezzo nella scheda di una carta non seguita
               "sales": sorted([int(t.timestamp()), p] for t, p in sold),
               **personal_timing(sold)}
        if stats["sales_per_hour"] < min_sales_per_hour:
            row.update(ok=False, note=f"poco scambiata ({stats['sales_per_hour']}/h)")
        elif stats["profit"] < min_profit_base:
            row.update(ok=False, note=f"profitto {stats['profit']} sotto il minimo BASE {coins_it(min_profit_base)}")
        elif stats["buy_target"] > budget:
            row.update(ok=False, note="sopra il budget")
        elif max_buy and stats["buy_target"] > max_buy:
            row.update(ok=False, note="sopra il max singolo acquisto")
        elif (stats["roi_pct"] or 0) < roi_base * 100:
            row.update(ok=False, note=f"rendimento {stats['roi_pct']}% sotto BASE {pct_it(roi_base)}")
        results.append(row)

    for r in [r for r in results if r["ok"]]:
        if r["source"] == "futbin":  # le carte EasySBC hanno gia' ID EA e trend (fut.gg)
            progress(f"Dettagli e trend 7 giorni: {r['name']}")
            try:
                r.update(player_details(f, r, platform))
            except RuntimeError as e:
                if "annullata" in str(e):
                    raise
                continue
        if r.get("trend_7d_pct") is not None and r["trend_7d_pct"] < -max_drop_7d:
            r.update(ok=False, note=f"in calo {r['trend_7d_pct']}% in 7 giorni")
            continue
        apply_drift(r, drift_pct_day, calendar, hold_hours)
        if r["profit"] < min_profit_base:
            r.update(ok=False, note=f"con il calo atteso ({r['drift_pct_day']}%/giorno) profitto {r['profit']} "
                                    f"sotto il minimo BASE {coins_it(min_profit_base)}")
        elif (r["roi_pct"] or 0) < roi_base * 100:
            r.update(ok=False, note=f"con il calo atteso ({r['drift_pct_day']}%/giorno) rendimento "
                                    f"{r['roi_pct']}% sotto BASE {pct_it(roi_base)}")

    # TOP: profitto minimo TOP e rendimento TOP; BASE: almeno i minimi BASE (rendimento netto, tassa EA inclusa)
    for r in results:
        roi, profit = r.get("roi_pct") or 0, r.get("profit") or 0
        r["tier"] = ("TOP" if profit >= min_profit and roi >= max_roi_guess * 100 else
                     "BASE" if profit >= min_profit_base and roi >= roi_base * 100 else "")

    # la stessa carta da Futbin e da EasySBC (ID EA uguale): resta quella Futbin, con piu' vendite
    futbin_ea = {r.get("ea_id") for r in results if r["source"] == "futbin"} - {None}
    results = [r for r in results if r["source"] == "futbin" or r["ea_id"] not in futbin_ea]

    progress("Orari migliori (Data Hub + personalizzati)")
    try:
        timing = market_timing(f, platform)
    except RuntimeError:
        timing = None
    for r in results:
        r.update(timing_for(timing, r["buy_target"], r["revision"]))

    # prima le carte con il guadagno probabile piu' alto (profitto x quanto e' scambiata)
    for r in results:
        r["gain_score"] = gain_score(r)
    results.sort(key=lambda r: (r["ok"], r["tier"] == "TOP", r["gain_score"], r["profit"]), reverse=True)
    for n, r in enumerate(results, 1):
        r["rank"] = n  # classifica: 1 = candidato migliore
    info["requests"] = f.count
    info["analyzed"] = len(results)
    info["summary"] = scan_summary(info, filters, min_profit, max_roi_guess, top, roi_base)
    return results, info
