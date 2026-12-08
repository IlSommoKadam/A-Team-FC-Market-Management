"""Scanner occasioni su Futbin per il server (solo libreria standard).

Obiettivo: pochi scambi con profitto assoluto alto, dentro il budget.
1. lista mercato Futbin nella fascia [min_price, max_price], carte con prezzo aggiornato di recente
   (sono le più scambiate);
2. per ogni candidata, pagina vendite: vendite/ora e distribuzione dei prezzi di vendita;
   acquisto = percentile basso, vendita = percentile alto, profitto = vendita x 0,95 - acquisto;
3. per le carte che rendono almeno min_profit: pagina giocatore per trend a 7 giorni e ID EA;
4. ora e giorno migliori: timing personalizzato dalle vendite della carta + Market timing del Data Hub.

Ricerche specifiche: la lista parte sempre dalle carte aggiornate di recente, con i filtri di Futbin.
- market-player-list (storicamente 60 carte a pagina, oggi spesso meno) accetta prezzo, ruolo, versione, campionato, nazione e club;
- /27/players (storicamente 30 a pagina, stesso ordine "aggiornate di recente") accetta in piu' overall, PlayStyle,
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
# pagina giocatore: la versione e' solo nei dati strutturati (JSON-LD)
PAGE_PROMO_RE = re.compile(r'"name":"Promo Program","value":"([^"]+)"')
PAGE_CARD_TYPE_RE = re.compile(r'"name":"Card Type","value":"([^"]+)"')
BASE_CARD_TYPES = {"gold", "silver", "bronze"}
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
MAX_TOP = 300  # carte analizzate al massimo: una richiesta Futbin ciascuna (3 s), ~15 minuti
MAX_POOL = 3000  # candidate raccolte al massimo dall'estensione (10x di 300)
MAX_PS_EITHER = 3  # PlayStyle "base o +": ognuno raddoppia le liste da leggere
# "pagina piena" per decidere se esistono altre pagine: soglia bassa perche' Futbin non garantisce
# sempre 60/30 righe (layout/filtri). Con soglia 60 una pagina da ~46 carte chiudeva la lista troppo presto.
MARKET_PAGE_FULL = 20
PLAYERS_PAGE_FULL = 15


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
    sort = (filters or {}).get("scout_sort") or "updated"  # updated | trend (CLI Futbin)
    if sort not in ("updated", "trend", "price", "ea_average"):
        sort = "updated"
    q.update(sort=f"{platform}_{sort}", order="desc", page=page)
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
        full = PLAYERS_PAGE_FULL if uses_players_page(variant) else MARKET_PAGE_FULL
        more = more or len(rows) >= full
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


def dip_prices(median, dip_pct, min_profit):
    """Prezzo d'acquisto e di vendita del rimbalzo, già sul passo EA.

    Si compra al ribasso di dip_pct sotto la mediana, ma mai a un prezzo che dopo la tassa
    renda meno di min_profit: se quel ribasso non basta, il massimo d'acquisto scende finché
    il profitto c'è. Ritorna (buy, sell, profit)."""
    sell = round_down(median)
    if sell <= 0:
        return 0, 0, 0
    buy = round_down(sell * (1 - float(dip_pct) / 100))
    cap = int(sell * (1 - EA_TAX)) - int(min_profit)
    if cap > 0:
        buy = min(buy, round_down(cap))
    profit = int(sell * (1 - EA_TAX)) - buy
    return buy, sell, profit


def dip_plan(median, list_price, sales_per_hour, trend_7d=None, *, dip_pct=8, min_profit=1200,
             min_sph=8, max_drop=10):
    """Rimbalzo: carta liquida, prezzo live vicino alla mediana delle vendite, profitto netto
    almeno min_profit comprando sotto la mediana e rivendendo alla mediana.

    Ritorna {ok, buy, sell, profit, reason}. ok è falso se manca il prezzo, la carta è poco
    scambiata, il vivo è lontano dalla mediana (estinta o altro mercato) o il trend 7 giorni
    è già un crollo. Il 6% su una mediana da 50.000 non copre min_profit 1200: il buy che
    esce è più basso del 6%, così non si paga quel prezzo."""
    if not median or not list_price or median <= 0 or list_price <= 0:
        return {"ok": False, "buy": 0, "sell": 0, "profit": 0, "reason": "prezzo mancante"}
    sph = float(sales_per_hour or 0)
    if sph < min_sph:
        return {"ok": False, "buy": 0, "sell": 0, "profit": 0,
                "reason": f"vendite/ora {sph:g} sotto {min_sph:g}"}
    ratio = list_price / median
    if ratio < 0.75 or ratio > 1.35:
        return {"ok": False, "buy": 0, "sell": 0, "profit": 0,
                "reason": "prezzo live lontano dalla mediana"}
    if trend_7d is not None and float(trend_7d) < -float(max_drop):
        return {"ok": False, "buy": 0, "sell": 0, "profit": 0,
                "reason": f"trend {trend_7d}% sotto -{max_drop:g}%"}
    buy, sell, profit = dip_prices(median, dip_pct, min_profit)
    if buy <= 0 or profit < min_profit:
        return {"ok": False, "buy": buy, "sell": sell, "profit": profit,
                "reason": f"profitto {profit} sotto {min_profit}"}
    return {"ok": True, "buy": buy, "sell": sell, "profit": profit, "reason": "rimbalzo"}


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


def cap_sales_7d(stats, history_h):
    """Carta uscita da meno di 7 giorni: gli scambi "in 7 giorni" sono quelli delle ore di storico,
    non il ritmo orario moltiplicato per una settimana che la carta non ha."""
    history_h = float(history_h or 0)
    if 0 < history_h < 7 * 24 and stats.get("sales_7d") is not None:
        stats["sales_7d"] = min(stats["sales_7d"], round(stats["sales_per_hour"] * history_h))
        stats["sales_7d_h"] = round(history_h)
    return stats


def gain_score(r):
    """Guadagno probabile: profitto a scambio x scambi/ora dell'ultima settimana (tetto 60/h,
    oltre non si riesce comunque a comprare di piu'). Ordina i risultati della ricerca."""
    per_hour = min((r.get("sales_7d") or 0) / (r.get("sales_7d_h") or 7 * 24), 60)
    return int(r.get("profit", 0) * per_hour)


def movers_score(r):
    """Ordine scout movers: privilegia profitto/ROI, non la liquidita' (altrimenti le illiquide finiscono in fondo)."""
    profit = int(r.get("profit") or 0)
    roi = float(r.get("roi_pct") or 0)
    return (profit, roi)


SCOUT_MODES = ("liquid", "movers", "popular", "trending", "momentum")
SCOUT_LIST_MODES = frozenset({"popular", "trending", "momentum"})  # liste dedicate, non market-player-list


def resolve_scout_mode(scout_mode, filters):
    """Sceglie la sorgente di discovery (non e' una finestra oraria fissa).

    liquid/movers = lista mercato Futbin (updated/trend). popular = Futbin /popular.
    trending = fut.gg pageviews. momentum = fut.gg momentum prezzo 24h.
    Con filtri /players, movers non e' affidabile: fallback a liquid.
    """
    mode = (scout_mode or "liquid").strip().lower()
    if mode not in SCOUT_MODES:
        mode = "liquid"
    if mode == "movers" and uses_players_page(filters or {}):
        return "liquid", "movers non disponibile con questi filtri (pagina /players): uso liquide"
    return mode, ""


def parse_futbin_price_token(raw):
    """'45.5K' / '1.2M' / '12,000' -> int o None."""
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "").replace(" ", "")
    if not text:
        return None
    try:
        if text[-1] in "Kk":
            return int(float(text[:-1]) * 1000)
        if text[-1] in "Mm":
            return int(float(text[:-1]) * 1_000_000)
        return int(float(text))
    except ValueError:
        return None


def futbin_popular(f):
    """Carte dalla pagina Popular Futbin (~250), con prezzo console se presente."""
    page_html = f.get(f"/{VERSION}/popular")
    out, seen = [], set()
    for part in re.split(r'class="playercard-wrapper"', page_html)[1:]:
        m = re.search(r'href="/' + VERSION + r'/player/(\d+)/([^"]+)"', part)
        if not m:
            continue
        fid = int(m.group(1))
        if fid in seen:
            continue
        seen.add(fid)
        slug = m.group(2)
        pm = re.search(
            r'platform-ps-only[^>]*>.*?class="price-segment">\s*([^<]+)',
            part, re.S,
        )
        if not pm:
            pm = re.search(
                r'platform-price-wrapper-small platform-ps-only[^>]*>\s*([^<]+)',
                part, re.S,
            )
        price = parse_futbin_price_token(pm.group(1) if pm else None)
        out.append({
            "futbin_id": fid, "slug": slug, "name": slug.replace("-", " "),
            "revision": "Normal", "list_price": price or 0, "source": "futbin_popular",
        })
    return out


def _enrich_futgg_list_price(card):
    """Se la lista fut.gg non ha prezzo, prova il blob CDN (una volta sola in cache)."""
    if card.get("list_price"):
        return card
    ea = card.get("ea_id")
    if not ea:
        return card
    try:
        import site_prices
        price, info = site_prices.futgg_price(ea)
        if price and not (info or {}).get("isExtinct"):
            card = {**card, "list_price": int(price)}
    except (RuntimeError, ValueError, TypeError, OSError):
        pass
    return card


def scout_list_fill(f, scout_mode, min_price, max_price, need, filters, progress=lambda msg: None,
                    pool_info=None):
    """Candidate da Popular / Trending / Momentum nella fascia, poi le ``need`` migliori.

    Se in fascia ce ne sono piu' di ``need`` (es. Popular 250, analisi 100), si tengono le migliori
    nell'ordine della sorgente (Popular/Trending = ranking sito; Momentum = momentum %).
    """
    out, seen = [], set()
    filters = filters or {}
    # raccogli piu' del bisogno prima di tagliare: cosi' "i migliori N" non sono un taglio precoce
    pool_cap = max(need * 3, 250)

    def accept(card):
        key = card.get("ea_id") or card.get("futbin_id")
        if key is None or key in seen:
            return False
        if not card.get("list_price") or not (min_price <= card["list_price"] <= max_price):
            return False
        if filters.get("rating_min") and (card.get("rating") or 0) < filters["rating_min"]:
            return False
        if filters.get("rating_max") and (card.get("rating") or 99) > filters["rating_max"]:
            return False
        if filters.get("positions") and card.get("position") and card["position"] not in filters["positions"]:
            return False
        if not matches_local(card, filters):
            return False
        seen.add(key)
        out.append(card)
        return True

    if scout_mode == "popular":
        progress(f"Lista Popular Futbin {min_price}-{max_price}")
        for c in futbin_popular(f):
            accept(c)  # tutta la pagina (~250), poi si taglia alle need migliori
    else:
        # trending / momentum: pagine fino a pool_cap in fascia o lista esaurita
        max_pages = 25
        for page in range(1, max_pages + 1):
            progress(f"Lista {'Trending' if scout_mode == 'trending' else 'Momentum'} fut.gg "
                     f"{min_price}-{max_price}, pagina {page}")
            try:
                if scout_mode == "trending":
                    rows, more = futgg_prices.trending_players(page=page)
                else:
                    rows, more = futgg_prices.momentum_players(hours=24, page=page)
            except RuntimeError as e:
                if "annullata" in str(e):
                    raise
                break
            for c in rows:
                accept(_enrich_futgg_list_price(c))
            if len(out) >= pool_cap or not more:
                break

    if scout_mode == "momentum":
        out.sort(key=lambda c: (c.get("momentum_pct") or 0), reverse=True)
    # popular/trending: ordine gia' dal sito (piu' viste / piu' popolari per primi)
    if pool_info is not None:
        pool_info["scout_pool"] = len(out)
    # pool intero (fino a pool_cap): l'analisi prende le ``need`` utili
    # (salta quelle sopra budget senza bruciare lo slot)
    return out[:pool_cap]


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


_card_ids = {}  # (ID dalla pagina, overall, versione) -> ID carta: fut.gg una volta sola per carta


def card_ea_id(ea_id, name, rating=None, revision=""):
    """ID EA della carta (definitionId, quello che cerca la Web App). Sulle carte base la pagina Futbin da'
    l'ID del giocatore (es. Barcola 264652 invece di 50596300), che EA, fut.gg ed EasySBC non trovano: si
    cerca su fut.gg per nome la carta di quel giocatore con lo stesso overall. fut.gg giu' o nessuna carta
    che corrisponde: resta l'ID di Futbin."""
    name = (name or "").strip()
    if not name:
        return ea_id
    key = (ea_id, rating, (revision or "").strip().lower())
    if key in _card_ids:
        return _card_ids[key]
    try:
        cards = futgg_prices.search_by_name(name)
    except Exception as e:
        print("ID carta fut.gg", name, e, flush=True)
        return ea_id
    if ea_id and any(c["ea_id"] == ea_id for c in cards):
        pick = ea_id  # e' gia' l'ID di una carta
    else:
        mine = [c for c in cards if (not ea_id or c["asset_id"] == ea_id) and (not rating or c["rating"] == rating)]
        rev = key[2]
        base = rev in ("", "normal", "rare", "non rare", "non-rare", "common")
        same = [c for c in mine if c["rarity"].lower() == rev or (base and c["rarity"].lower() in ("rare", "common"))]
        pick = (same or mine or [{"ea_id": ea_id}])[0]["ea_id"]
    _card_ids[key] = pick
    return pick


def card_ea_id_from_page(page_html, name, rating=None, revision=""):
    """ID EA della carta dalla pagina Futbin: le speciali lo mostrano (p<resourceId>), le base vanno verificate."""
    ea_id = ea_id_from_page(page_html)
    if not ea_id or SPECIAL_CARD_IMG_RE.search(page_html):
        return ea_id
    return card_ea_id(ea_id, name, rating, revision or revision_from_page(page_html))


def revision_from_page(page_html):
    """Versione scritta nella pagina (Holo TOTW, Team of the Week, …). Vuota se la pagina non la mostra
    o se e' una carta base (Card Type oro/argento/bronzo): resta la versione della lista."""
    m = REVISION_RE.search(page_html or "") or PAGE_PROMO_RE.search(page_html or "")
    if not m:
        m = PAGE_CARD_TYPE_RE.search(page_html or "")
        if m and m.group(1).strip().lower() in BASE_CARD_TYPES:
            return ""
    return html.unescape(m.group(1)).strip() if m else ""


def player_details(f, card, platform, trend_hours=12):
    """ID EA, valutazione, versione e metriche di stabilità dalla pagina giocatore."""
    page_html = f.get(f"/{VERSION}/player/{card['futbin_id']}/{card_slug(card)}")
    rating = RATING_RE.search(page_html)
    daily = {}
    hourly = []
    for gran, pts in _series_on_page(page_html, platform):
        if gran == "daily":
            daily.update({t * 1000: p for t, p in pts})
        elif gran == "hourly" and len(pts) > len(hourly):
            hourly = pts
    rev = revision_from_page(page_html)
    series = hourly or sorted([t // 1000, p] for t, p in daily.items())
    series_span_h = ((series[-1][0] - series[0][0]) / 3600 if len(series) >= 2 else 0.0)
    rating = int(rating.group(1)) if rating else None
    name = card.get("name") or (card_slug(card).replace("-", " ") if card_slug(card) != "x" else "")
    out = {"ea_id": card_ea_id_from_page(page_html, name, rating, rev or card.get("revision") or ""),
           "rating": rating,
           "trend_7d_pct": trend_7d(daily),
           "daily_span_h": round(daily_span_h(daily), 1),
           "market_history_h": round(max(daily_span_h(daily), series_span_h), 1),
           "trend_12h_pct": recent_trend_pct(series, 12),
           "trend_12h_span_h": round(min(series_span_h, 12), 1),
           "trend_recent_pct": recent_trend_pct(series, trend_hours),
           "trend_recent_window_h": trend_hours}
    if rev:
        out["revision"] = rev
    return out


def daily_span_h(daily):
    """Ore fra il primo e l'ultimo prezzo giornaliero. Meno di due punti: la carta non ha uno storico."""
    if not daily or len(daily) < 2:
        return 0.0
    return (max(daily) - min(daily)) / 3_600_000


def has_daily_history(span_h, hours=24):
    """Vero se il grafico giornaliero copre almeno un giorno. Le ultime aste non bastano:
    una speciale appena uscita può stamparne ottanta in un pomeriggio."""
    return float(span_h or 0) >= hours


def recent_trend_pct(points, hours=12):
    """Variazione robusta tra inizio e fine finestra: mediane dei primi/ultimi campioni.
    Richiede almeno l'80% della finestra per non scambiare un movimento di pochi minuti per un trend."""
    pts = sorted((float(t), int(p)) for t, p in (points or []) if t and p)
    if len(pts) < 3:
        return None
    end = pts[-1][0]
    window = [(t, p) for t, p in pts if t >= end - hours * 3600]
    if len(window) < 3 or window[-1][0] - window[0][0] < hours * 3600 * 0.8:
        return None
    n = max(1, min(3, len(window) // 3))
    first = statistics.median(p for _, p in window[:n])
    last = statistics.median(p for _, p in window[-n:])
    return round((last - first) / first * 100, 2) if first else None


def is_holographic(revision):
    """Holo TOTW e le altre olografiche: il nome di oggi delle speciali da speculazione."""
    return "holo" in (revision or "").lower()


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
    # scout_sort e' interno (ordinamento della lista Futbin), non un filtro della ricerca
    return platform == "ps" and set(filters) - {"scout_sort"} <= EXTRA_FILTER_KEYS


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


# rendimento netto minimo per fascia di prezzo d'acquisto: (fino a questo prezzo, rendimento), l'ultima senza tetto.
# Le carte care si muovono meno in percentuale: il 10% chiesto a una da 500k la escluderebbe quasi sempre
DEFAULT_ROI_BANDS = ((100_000, 0.10), (500_000, 0.075), (None, 0.05))


def roi_band(price, bands=DEFAULT_ROI_BANDS):
    """(rendimento minimo, descrizione) della fascia in cui cade il prezzo d'acquisto."""
    lower = 0
    for upper, roi in bands:
        if upper is None or price <= upper:
            where = (f"oltre {coins_it(lower)}" if upper is None else
                     f"fino a {coins_it(upper)}" if not lower else f"da {coins_it(lower)} a {coins_it(upper)}")
            return roi, where
        lower = max(lower, upper)
    return bands[-1][1], f"oltre {coins_it(lower)}"


def required_profit(price, min_profit, bands=DEFAULT_ROI_BANDS):
    """Profitto netto minimo di una carta a questo prezzo: il minimo assoluto o il rendimento della sua fascia."""
    return max(int(min_profit), int(price * roi_band(price, bands)[0]))


def floor_price(min_profit, bands=DEFAULT_ROI_BANDS):
    """Prezzo da cui parte la ricerca: sotto, per arrivare al profitto minimo servirebbe piu' del rendimento
    della fascia (5.000 con il 10% fino a 100.000 -> 50.000)."""
    lower = 0
    for upper, roi in bands:
        price = max(lower, min_profit / roi) if roi else lower
        if upper is None or price <= upper:
            return int(price)
        lower = max(lower, upper)
    return int(lower)


def bands_text(bands):
    """'10% fino a 100.000, 7,5% da 100.000 a 500.000, 5% oltre 500.000'."""
    out, lower = [], 0
    for upper, roi in bands:
        if upper is not None and upper <= lower:
            continue  # fascia vuota (tetto non sopra quello precedente)
        out.append(f"{pct_it(roi)} {roi_band(upper if upper is not None else lower + 1, bands)[1]}")
        if upper is None:
            break
        lower = upper
    return ", ".join(out)


def out_of_params(profit, roi_pct, price, min_profit, bands=DEFAULT_ROI_BANDS):
    """Perche' una carta e' fuori parametri ("" se ci sta): profitto minimo e rendimento della sua fascia."""
    if profit < min_profit:
        return f"profitto {coins_it(profit)} sotto il minimo {coins_it(min_profit)}"
    roi, where = roi_band(price, bands)
    if (roi_pct or 0) < roi * 100:
        return f"rendimento {roi_pct}% sotto il {pct_it(roi)} della fascia {where}"
    return ""


def scan_summary(info, filters, min_profit, roi_bands, top):
    """Una riga per app e dashboard: fascia di prezzo usata (e perche') e quante carte ha trovato ogni fonte."""
    parts = [f"Profitto minimo {coins_it(min_profit)}, rendimento minimo {bands_text(roi_bands)}"]
    mode = info.get("scout_mode") or "liquid"
    scout_labels = {
        "liquid": "Scout: liquide (prezzo Futbin aggiornato di recente; non ultime N ore)",
        "movers": "Scout: picchi Futbin (trend; non e' una finestra oraria fissa)",
        "popular": "Scout: Popular Futbin (interesse sul sito, non vendite/ora)",
        "trending": "Scout: Trending fut.gg (pageviews, non vendite/ora)",
        "momentum": "Scout: Momentum fut.gg (prezzo in movimento 24h)",
    }
    parts.append(scout_labels.get(mode, scout_labels["liquid"]))
    if mode in ("movers", "popular", "trending", "momentum") and info.get("min_sales_per_hour") is not None:
        parts.append(f"vendite/ora min {info['min_sales_per_hour']:g}")
    # es. Popular 180 in fascia → fino a scan_top in analisi (le migliori; sopra budget saltate)
    if info.get("scout_pool") and info["scout_pool"] > top:
        parts.append(f"in fascia {info['scout_pool']}: analisi delle {top} migliori")
    if info.get("skipped_budget"):
        parts.append(f"{info['skipped_budget']} saltate (sopra budget/max acquisto)")
    if info.get("skipped_seen"):
        parts.append(f"{info['skipped_seen']} gia' analizzate nei giri precedenti")
    if info.get("scout_note"):
        parts.append(info["scout_note"])
    if info.get("source") != "name":
        why = []
        if not filters.get("min_price") and info["min_price"] > 1_000:
            why.append(f"minimo = profitto minimo {coins_it(min_profit)} ÷ "
                       f"{pct_it(roi_band(info['min_price'], roi_bands)[0])}")
        if info.get("max_by") == "single":
            why.append("massimo = max singolo acquisto")
        elif info.get("max_by") == "total":
            why.append("massimo = max totale, crediti − riserva − in corso")
        parts.append(f"Fascia {coins_it(info['min_price'])}–{coins_it(info['max_price'])}"
                     + (f" ({', '.join(why)})" if why else ""))
    if "candidates" in info:
        n, extra = info["candidates"], info.get("extra_candidates")
        top = info.get("pool") or top
        found = f"{n} carte trovate su {top} cercate"
        if extra is not None:
            found += f": {n - extra} Futbin + {extra} EasySBC"
        elif info.get("source") != "name" and n < top:
            found += ": solo Futbin (EasySBC non usato con questi filtri o piattaforma)"
        if info.get("widen_min"):
            found += (f" (fascia allargata da {coins_it(info['widen_min'])} per avvicinare "
                      f"le {top} cercate)")
        if info.get("list_end") and n < top:
            found += f" (Futbin ha solo {info['list_end']} carte in questa fascia: allargala per averne di piu')"
        elif info.get("page_cap") and n < top:
            found += (f" (tetto pagine lista raggiunto ({info['page_cap']}): "
                      f"Futbin ne avrebbe ancora)")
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
         max_drop_7d=10.0, roi_bands=DEFAULT_ROI_BANDS, pages=2, top=20, delay=3.0,
         progress=lambda msg: None, cancel=None, filters=None, drift_pct_day=0.0, calendar=True,
         hold_hours=24, max_buy=0, scout_mode="liquid",
         entry_min_history_h=0, entry_trend_window_h=12, entry_max_drop_pct=2.0, pool=0, exclude=()):
    """Ritorna (risultati ordinati per guadagno probabile, info). Ogni risultato con 'ok' True supera tutti i filtri.

    Una sola soglia: profitto netto almeno min_profit e rendimento netto almeno quello della fascia di prezzo
    d'acquisto (roi_bands). La fascia di prezzo della ricerca parte da floor_price: sotto è irrealistico
    guadagnare min_profit con un solo scambio. Una ricerca specifica (filters) puo' fissare fascia,
    profitto minimo, vendite/ora minime e numero di carte analizzate.

    I prezzi tendono a scendere: il prezzo di rivendita viene abbassato del calo atteso nelle
    hold_hours ore tra acquisto e vendita (market_drift, con calendario Weekend League e trend 7 giorni).

    Estensione (ricerca generale senza esito): pool = candidate da raccogliere (es. 2x = 200), exclude = carte
    (futbin_id) gia' analizzate dai giri precedenti, che si saltano senza richieste: si analizzano le ``top`` dopo."""
    filters = clean_filters(filters)
    min_profit = filters.get("min_profit", min_profit)
    sales_from_filter = "min_sales_per_hour" in filters
    min_sales_per_hour = filters.get("min_sales_per_hour", min_sales_per_hour)
    top = min(filters.get("top", top), MAX_TOP)
    exclude = set(exclude or ())
    want = max(top, min(int(pool or 0), MAX_POOL))  # candidate da raccogliere (top, o top x estensione)
    scout_mode, scout_note = resolve_scout_mode(scout_mode, filters)
    # movers: lista Futbin per trend (picchi); popular/trending/momentum: liste dedicate
    filters = {**filters, "scout_sort": "trend" if scout_mode == "movers" else "updated"}
    if scout_mode in ("movers", "popular", "trending", "momentum") and not sales_from_filter:
        # liste non ordinate per liquidita': soglia vendite meno aggressiva (meta', floor 1)
        min_sales_per_hour = max(1.0, min_sales_per_hour / 2)
    f = Fetcher(delay=delay, cancel=cancel)
    # tetto: max totale (budget = crediti - riserva - in corso), max singolo acquisto, filtro della ricerca
    caps = {"total": budget, "single": max_buy or budget}
    if filters.get("max_price"):
        caps["filter"] = filters["max_price"]
    max_by = min(caps, key=lambda k: (caps[k], k != "filter"))
    max_price = round_down(caps[max_by])
    min_price = max(1_000, round_down(filters.get("min_price") or floor_price(min_profit, roi_bands)))
    by_name = bool(filters.get("player_name"))
    if by_name:
        src = "name"
    elif scout_mode in SCOUT_LIST_MODES:
        src = scout_mode
    elif uses_players_page(filters):
        src = "players"
    else:
        src = "market"
    info = {"min_price": min_price, "max_price": max_price, "max_by": max_by, "requests": 0, "candidates": 0,
            "source": src, "scout_mode": scout_mode, "min_sales_per_hour": min_sales_per_hour}
    if want > top:
        info["pool"] = want
    if scout_note:
        info["scout_note"] = scout_note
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
        info["summary"] = scan_summary(info, filters, min_profit, roi_bands, top)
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
        list_min = min_price
        # Popular / Trending / Momentum: liste dedicate, poi ripiego mercato Futbin se non bastano
        if scout_mode in SCOUT_LIST_MODES:
            pool_meta = {}
            try:
                scout_cards = scout_list_fill(
                    f, scout_mode, min_price, max_price, want, filters, progress=progress,
                    pool_info=pool_meta)
            except RuntimeError as e:
                if "annullata" in str(e):
                    raise
                scout_cards, info["scout_list_error"] = [], str(e)
            if pool_meta.get("scout_pool") is not None:
                info["scout_pool"] = pool_meta["scout_pool"]
            for c in scout_cards:
                key = c.get("ea_id") or c["futbin_id"]
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(c)
            info["scout_list"] = len(candidates)
            # allarga la fascia verso il basso sulla stessa lista se mancano ancora candidate
            if (not filters.get("min_price") and len(candidates) < want):
                widen_min = max(1_000, round_down(min_price / 2))
                hi_widen = min_price - ea_step(min_price)
                if widen_min <= hi_widen:
                    info["widen_min"] = widen_min
                    progress(f"Scout {scout_mode}: poche in fascia ({len(candidates)}/{want}), "
                             f"allargo da {widen_min}")
                    pool_meta2 = {}
                    more = scout_list_fill(
                        f, scout_mode, widen_min, hi_widen, want - len(candidates), filters,
                        progress=progress, pool_info=pool_meta2)
                    if pool_meta2.get("scout_pool") is not None:
                        info["scout_pool"] = (info.get("scout_pool") or 0) + pool_meta2["scout_pool"]
                    for c in more:
                        key = c.get("ea_id") or c["futbin_id"]
                        if key in seen:
                            continue
                        seen.add(key)
                        candidates.append(c)
                    list_min = widen_min

        use_market = scout_mode not in SCOUT_LIST_MODES or len(candidates) < want
        if use_market and scout_mode in SCOUT_LIST_MODES and len(candidates) < want:
            progress(f"Scout {scout_mode}: completo con lista mercato Futbin "
                     f"({len(candidates)}/{want})")
            info["scout_market_fill"] = True

        if use_market and (scout_mode not in SCOUT_LIST_MODES or len(candidates) < want):
            # /27/players ha 30 carte a pagina (market-player-list 60) e i filtri locali ne scartano altre:
            # si scorrono piu' pagine finche' le candidate bastano
            # La lista e' ordinata per aggiornamento recente e le carte economiche si aggiornano piu' spesso:
            # su tutta la fascia uscirebbero solo carte vicine al prezzo minimo. Si divide la fascia in
            # sotto-fasce e si prende una quota di candidate da ognuna.
            # per_page: stima per le quote; la fine lista la decide market_list (MARKET/PLAYERS_PAGE_FULL)
            per_page = PLAYERS_PAGE_FULL if uses_players_page(filters) else MARKET_PAGE_FULL
            list_calls = 0
            max_list_pages = 40
            need_market = want - len(candidates)

            def fill_from_bands(lo_price, hi_price, need, label=""):
                """Riempie ``candidates`` da liste Futbin nella fascia; ritorna (esaurito, page_cap)."""
                nonlocal list_calls, max_list_pages
                if need <= 0 or lo_price > hi_price:
                    return True, False
                bands = price_bands(lo_price, hi_price, max(1, need // 4))
                quota = -(-need // len(bands))
                band_pages = max(1, -(-quota // per_page)) + 1 + (3 if local_filters(filters) else 0)
                max_list_pages = max(max_list_pages, len(bands) * band_pages, 40)
                per_band = [[] for _ in bands]
                next_page, open_band = [1] * len(bands), [True] * len(bands)
                info.setdefault("bands", [])
                info["bands"] += [f"{lo}-{hi}" for lo, hi in bands]
                info["max_list_pages"] = max_list_pages
                prefix = f"{label} " if label else ""

                def read_page(i):
                    nonlocal list_calls
                    lo, hi = bands[i]
                    progress(f"{prefix}Lista mercato Futbin {lo}-{hi}, pagina {next_page[i]}")
                    rows, more = market_list(f, platform, lo, hi, next_page[i], filters)
                    next_page[i] += 1
                    list_calls += 1
                    for c in rows:
                        if (c["futbin_id"] not in seen and c["list_price"] and lo <= c["list_price"] <= hi
                                and matches_local(c, filters)):
                            seen.add(c["futbin_id"])
                            per_band[i].append(c)
                    if not more:
                        open_band[i] = False

                for i in range(len(bands)):
                    while (open_band[i] and len(per_band[i]) < quota and next_page[i] <= band_pages
                           and list_calls < max_list_pages):
                        read_page(i)
                while sum(map(len, per_band)) < need and list_calls < max_list_pages:
                    todo = [i for i in range(len(bands)) if open_band[i]]
                    if not todo:
                        break
                    for i in todo:
                        if list_calls >= max_list_pages:
                            break
                        read_page(i)
                added = []
                for k in range(max(map(len, per_band), default=0)):
                    added += [b[k] for b in reversed(per_band) if k < len(b)]
                candidates.extend(added[:need])
                exhausted = not any(open_band)
                capped = (not exhausted) and len(added) < need and list_calls >= max_list_pages
                return exhausted, capped

            # 1) fascia (min_price..max_price) — o solo il residuo se scout lista gia' parziale
            exhausted, capped = fill_from_bands(min_price, max_price, need_market)
            info["list_pages"] = list_calls
            if len(candidates) < want and exhausted:
                info["list_end"] = len(candidates)
            elif len(candidates) < want and capped:
                info["page_cap"] = list_calls

            # 2) se Futbin ha finito la fascia e mancano candidate: allarga verso il basso fino a meta' del
            #    prezzo minimo (li' serve il doppio del rendimento). Solo se min_price non e' imposto.
            if (not filters.get("min_price") and info.get("list_end") is not None and len(candidates) < want):
                widen_min = max(1_000, round_down(min_price / 2))
                hi_widen = min_price - ea_step(min_price)
                if widen_min <= hi_widen:
                    info["widen_min"] = widen_min
                    progress(f"Fascia esaurita ({len(candidates)}/{want}): allargo da {widen_min}")
                    w_ex, w_cap = fill_from_bands(widen_min, hi_widen, want - len(candidates), label="Allargata")
                    info["list_pages"] = list_calls
                    list_min = widen_min
                    if len(candidates) < want and w_ex:
                        info["list_end"] = len(candidates)
                    elif len(candidates) < want and w_cap:
                        info["page_cap"] = list_calls
                    else:
                        info.pop("list_end", None)

        # 3) EasySBC sulla fascia effettiva (inclusa l'allargata)
        if len(candidates) < want and extra_sources_ok(filters, platform):
            try:
                extra = extra_candidates(Fetcher(delay=1.0, retries=2, cancel=cancel), want - len(candidates),
                                         list_min, max_price, filters, candidates, progress)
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
                           else "nessuna carta rispetta i filtri in questa fascia di prezzo"))
        info["summary"] = scan_summary(info, filters, min_profit, roi_bands, top)
        return [], info

    results = []
    skipped_budget = 0
    # Si analizzano fino a ``top`` carte utili: sopra budget/max acquisto non entrano in lista
    # (ne' in "fuori parametri") e non bruciano lo slot — si passa alla successiva del pool.
    skipped_seen, checked = 0, []
    for card in candidates:
        if len(results) >= top:
            break
        if card.get("futbin_id") in exclude:
            skipped_seen += 1  # gia' analizzata da un giro precedente dell'estensione
            continue
        lp = int(card.get("list_price") or 0)
        if lp > budget or (max_buy and lp > max_buy):
            skipped_budget += 1
            continue
        checked.append(card.get("futbin_id"))  # richiesta fatta: l'estensione non la ripete
        n = len(results) + 1
        via_futgg = card.get("source") in ("easysbc", "futgg_trending", "futgg_momentum") or (
            card.get("futbin_id", 0) < 0 and card.get("ea_id"))
        progress(f"Vendite {n}/{top}{' (fut.gg)' if via_futgg else ''}: {card['name']}")
        trend = {}
        try:
            if via_futgg:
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
        # target acquisto gia' sopra budget: inutile in classifica / fuori parametri
        if stats["buy_target"] > budget or (max_buy and stats["buy_target"] > max_buy):
            skipped_budget += 1
            continue
        row = {"source": "futbin", **card, **stats, **trend, "category": card_category(card["revision"]),
               "ok": True, "note": "",
               # vendite recenti [epoch, prezzo]: andamento del prezzo nella scheda di una carta non seguita
               "sales": sorted([int(t.timestamp()), p] for t, p in sold),
               **personal_timing(sold)}
        if stats["sales_per_hour"] < min_sales_per_hour:
            row.update(ok=False, note=f"poco scambiata ({stats['sales_per_hour']}/h)")
        elif why := out_of_params(stats["profit"], stats["roi_pct"], stats["buy_target"], min_profit, roi_bands):
            row.update(ok=False, note=why)
        results.append(row)
    if skipped_budget:
        info["skipped_budget"] = skipped_budget
    if exclude:
        info["skipped_seen"] = skipped_seen
    info["checked"] = checked

    for r in [r for r in results if r["ok"]]:
        # Futbin (market/popular): scheda per ID EA e trend; EasySBC/fut.gg li hanno gia'
        if (r.get("futbin_id") or 0) > 0 and r.get("source") not in (
                "easysbc", "futgg_trending", "futgg_momentum"):
            progress(f"Dettagli e trend 7 giorni: {r['name']}")
            try:
                r.update(player_details(f, r, platform, entry_trend_window_h))
            except RuntimeError as e:
                if "annullata" in str(e):
                    raise
                continue
            r["category"] = card_category(r["revision"])  # versione vera dalla pagina (Popular dice "Normal")
            cap_sales_7d(r, r.get("market_history_h"))
        if r.get("trend_7d_pct") is not None and r["trend_7d_pct"] < -max_drop_7d:
            r.update(ok=False, note=f"in calo {r['trend_7d_pct']}% in 7 giorni")
            continue
        if entry_min_history_h:
            history_h = float(r.get("market_history_h") or r.get("daily_span_h") or 0)
            trend = r.get("trend_recent_pct")
            if history_h < entry_min_history_h:
                r.update(ok=False, note=f"carta recente: storico {history_h:g}/{entry_min_history_h:g} ore")
                continue
            if trend is None:
                r.update(ok=False, note=f"trend {entry_trend_window_h:g} ore non ancora disponibile")
                continue
            if float(trend) < -float(entry_max_drop_pct):
                r.update(ok=False, note=f"prezzo ancora in calo: {trend}% in {entry_trend_window_h:g} ore")
                continue
        apply_drift(r, drift_pct_day, calendar, hold_hours)
        why = out_of_params(r["profit"], r["roi_pct"], r["buy_target"], min_profit, roi_bands)
        if why:
            r.update(ok=False, note=f"con il calo atteso ({r['drift_pct_day']}%/giorno) {why}")

    # stessa carta da Futbin e da EasySBC/fut.gg (ID EA uguale): resta quella con pagina Futbin
    futbin_ea = {r.get("ea_id") for r in results if (r.get("futbin_id") or 0) > 0} - {None}
    results = [r for r in results if (r.get("futbin_id") or 0) > 0 or r.get("ea_id") not in futbin_ea]

    progress("Orari migliori (Data Hub + personalizzati)")
    try:
        timing = market_timing(f, platform)
    except RuntimeError:
        timing = None
    for r in results:
        r.update(timing_for(timing, r["buy_target"], r["revision"]))

    # liquid: guadagno probabile (profitto x liquidita'); movers: profitto/ROI (meno bias liquidita')
    for r in results:
        r["gain_score"] = gain_score(r)
        r["movers_score"] = movers_score(r)
    if scout_mode == "movers":
        results.sort(key=lambda r: (r["ok"], r["movers_score"], r["gain_score"]),
                     reverse=True)
    else:
        results.sort(key=lambda r: (r["ok"], r["gain_score"], r["profit"]), reverse=True)
    for n, r in enumerate(results, 1):
        r["rank"] = n  # classifica: 1 = candidato migliore
    info["requests"] = f.count
    info["analyzed"] = len(results)
    info["scan_top"] = top
    info["summary"] = scan_summary(info, filters, min_profit, roi_bands, top)
    return results, info
