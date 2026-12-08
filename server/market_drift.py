"""Calo atteso dei prezzi FUT.

Di norma i prezzi scendono (nuove promo, pacchetti, SBC che immettono carte). Fanno eccezione
alcune carte e alcuni periodi, come i giorni prima della Weekend League, quando la domanda sale;
alla fine della Weekend League molti rivendono e il calo accelera. Il server parte quindi da un
calo di base (impostazione price_drift_pct_day), corretto dal calendario e dal trend misurato:
un calo misurato peggiore del previsto vale per intero, un rialzo vale solo a metà.

Solo libreria standard.
"""
import time

MAX_MEASURED = 10.0  # %/giorno: oltre e' rumore (pochi punti, picchi); con 20 il max acquisto crollava del 20%


def wl_phase(t=None):
    """'pre_wl' (mercoledi' 12:00 - venerdi' 18:00), 'post_wl' (domenica 18:00 - martedi' 12:00) o 'normal'.

    Ore locali del PC del server: la Weekend League va da giovedi' a lunedi' (ora UK, 1 ora di scarto
    per l'Italia, trascurabile per questo uso)."""
    lt = time.localtime(time.time() if t is None else t)
    h = lt.tm_wday * 24 + lt.tm_hour  # lunedi' 0:00 = 0
    if 2 * 24 + 12 <= h < 4 * 24 + 18:
        return "pre_wl"
    if h >= 6 * 24 + 18 or h < 1 * 24 + 12:
        return "post_wl"
    return "normal"


PHASE_LABEL = {"pre_wl": "prima della Weekend League", "post_wl": "fine Weekend League", "normal": ""}


def prior_pct_day(base_drift, t=None, calendar=True):
    """Variazione %/giorno attesa senza guardare la carta (negativa = calo)."""
    base = -abs(float(base_drift or 0))
    if not calendar:
        return base
    phase = wl_phase(t)
    if phase == "pre_wl":
        return 0.0  # domanda alta: prezzi fermi o in salita
    if phase == "post_wl":
        return base * 2
    return base


def expected_pct_day(measured, base_drift, t=None, calendar=True):
    """Variazione %/giorno attesa: calendario + trend misurato della carta (None = nessun dato)."""
    prior = prior_pct_day(base_drift, t, calendar)
    if measured is None:
        return round(prior, 2)
    m = max(-MAX_MEASURED, min(MAX_MEASURED, float(measured)))
    if m <= prior:
        return round(m, 2)  # scende piu' del previsto: vale il dato
    return round(prior + (m - prior) / 2, 2)  # sale: ottimismo dimezzato


def trend_pct_day(points, min_points=3, min_span_h=12):
    """Pendenza %/giorno (regressione lineare) di [[ts, prezzo], ...]; None se i dati non bastano."""
    pts = [(float(t), float(p)) for t, p in points if p]
    if len(pts) < min_points:
        return None
    span = pts[-1][0] - pts[0][0]
    if span < min_span_h * 3600:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mp = sum(p for _, p in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if not var or not mp:
        return None
    slope = sum((t - mt) * (p - mp) for t, p in pts) / var  # crediti al secondo
    return round(slope * 86400 / mp * 100, 2)


def project(price, pct_day, hours):
    """Prezzo atteso tra `hours` ore con variazione `pct_day` %/giorno."""
    return int(price * (1 + pct_day / 100 * hours / 24))
