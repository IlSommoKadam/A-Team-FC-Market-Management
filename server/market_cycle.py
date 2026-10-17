"""Ciclo settimanale del mercato FUT.

Dai prezzi orari Futbin (ottobre 2026) le carte "da gioco" gia' uscite da una settimana (Heroes, TOTW)
toccano il minimo tra mercoledi' notte e giovedi' mattina e risalgono verso la Weekend League,
con il massimo il sabato a meta' giornata. Le promo appena uscite invece scendono e basta.
Qui: finestre di acquisto/vendita, gruppi di carte e resa settimana per settimana dallo storico.

Solo libreria standard.
"""
import statistics
import time

DAYS_IT = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")
WEEK_H = 7 * 24
CYCLE_GROUPS = ("Heroes", "TOTW")  # gruppi su cui il ciclo e' stato misurato
STABLE_AGE_DAYS = 7    # carta sul mercato da almeno una settimana (le promo nuove crollano)
STABLE_MAX_DROP = 15   # % massima di calo nell'ultima settimana per dirla stabile


def week_hour(t=None):
    """Ora della settimana, ora locale del server: lunedi' 0:00 = 0.0, domenica 23:59 ~ 167.98."""
    lt = time.localtime(time.time() if t is None else t)
    return lt.tm_wday * 24 + lt.tm_hour + lt.tm_min / 60


def in_window(t, day, hour, hours):
    """True se t cade nella finestra che parte il giorno `day` (0 = lunedi') alle `hour` e dura `hours` ore."""
    return (week_hour(t) - (day * 24 + hour)) % WEEK_H < hours


def hours_left(t, day, hour, hours):
    """Ore che mancano alla fine della finestra (0 se fuori)."""
    if not in_window(t, day, hour, hours):
        return 0.0
    return hours - (week_hour(t) - (day * 24 + hour)) % WEEK_H


def next_start(t, day, hour):
    """Timestamp del prossimo inizio finestra (adesso se e' proprio l'inizio)."""
    delta_h = ((day * 24 + hour) - week_hour(t)) % WEEK_H
    return t + delta_h * 3600


def window_label(day, hour, hours):
    end_h = (day * 24 + hour + hours) % WEEK_H
    return f"{DAYS_IT[day]} {hour:02d}:00 → {DAYS_IT[int(end_h // 24)]} {int(end_h % 24):02d}:00"


def group_of(revision, category=""):
    """Gruppo della carta per il ciclo: Heroes, TOTW, Promo (altre speciali) o Base."""
    rev = (revision or "").lower()
    if "hero" in rev:
        return "Heroes"
    if "totw" in rev or "team of the week" in rev:
        return "TOTW"
    if rev in ("normal", "rare", "common", "non rare", "") and category != "special":
        return "Base"
    return "Promo"


def stability(points, now=None):
    """Eta' e calo della carta dai punti [(ts, prezzo)] ordinati: (stabile, eta_giorni, variazione_7g_%)."""
    if len(points) < 2:
        return False, 0.0, None
    now = now or points[-1][0]
    age = (now - points[0][0]) / 86400
    week = [p for t, p in points if t >= now - STABLE_AGE_DAYS * 86400]
    first = week[0] if week else points[0][1]
    last = points[-1][1]
    change = round((last - first) / first * 100, 1) if first else None
    # Futbin da' 7 giorni di storico: il primo punto piu' recente di ~6,5 giorni = carta uscita da poco
    stable = age >= STABLE_AGE_DAYS - 0.5 and change is not None and change > -STABLE_MAX_DROP
    return stable, round(age, 1), change


def weekly_returns(points, buy_win, sell_win, tax=0.05, min_pts=2):
    """Resa del ciclo settimana per settimana dai punti [(ts, prezzo)].

    buy_win/sell_win = (giorno, ora, durata). Per ogni finestra di acquisto con almeno min_pts punti:
    acquisto = mediana dei prezzi nella finestra, vendita = mediana nella finestra di vendita successiva
    (entro una settimana). Ritorna [{"week": inizio acquisto, "buy", "sell", "net_pct"}]."""
    pts = sorted((int(t), int(p)) for t, p in points if p)
    if not pts:
        return []
    out = []
    bd, bh, bn = buy_win
    sd, sh, sn = sell_win
    start = next_start(pts[0][0] - WEEK_H * 3600, bd, bh)
    while start <= pts[-1][0]:
        b_end = start + bn * 3600
        buy = [p for t, p in pts if start <= t < b_end]
        s_start = next_start(b_end, sd, sh)
        s_end = s_start + sn * 3600
        sell = [p for t, p in pts if s_start <= t < s_end]
        if len(buy) >= min_pts and len(sell) >= min_pts and s_start - start < WEEK_H * 3600:
            b, s = statistics.median(buy), statistics.median(sell)
            out.append({"week": int(start), "buy": int(b), "sell": int(s),
                        "net_pct": round((s * (1 - tax) - b) / b * 100, 2)})
        start += WEEK_H * 3600
    return out


def summarize(returns):
    """Riassunto di una lista di net_pct: n, mediana, media, vincenti."""
    v = [r["net_pct"] for r in returns]
    if not v:
        return {"n": 0, "median": None, "mean": None, "wins": 0}
    return {"n": len(v), "median": round(statistics.median(v), 2), "mean": round(statistics.mean(v), 2),
            "wins": sum(1 for x in v if x > 0)}


def gross_rise(returns, tax=0.05):
    """Rialzo lordo mediano (vendita / acquisto - 1, in %) dalle rese nette."""
    if not returns:
        return None
    return round(statistics.median([(1 + r["net_pct"] / 100) / (1 - tax) - 1 for r in returns]) * 100, 2)
