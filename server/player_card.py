"""Scheda del giocatore (solo libreria standard): carta, caratteristiche e playstyle.

Fonte: fut.gg (``/api/fut/player-item-definitions/27/<ea_id>/``), che usa lo stesso ID EA della Web App
(resource id) e i codici dei playstyle di EA. Se fut.gg non risponde si ripiega su EasySBC, che ha le
caratteristiche ma non i nomi dei playstyle.
"""
import json
import urllib.error
import urllib.request

GAME = "27"
FUTGG_PLAYER = "https://www.fut.gg/api/fut/player-item-definitions/" + GAME + "/{}/"
FUTGG_ASSETS = "https://game-assets.fut.gg/"
FUTGG_CARD_PNG = FUTGG_ASSETS + "cdn-cgi/image/quality=90,format=png,width=360/{}"
EASYSBC_PLAYER = "https://api-fc" + GAME + ".easysbc.io/players/{}"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/141.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.fut.gg/",
}

# codici EA dei playstyle (gli stessi di fut.gg); i nomi restano quelli inglesi del gioco
PLAYSTYLES = [
    "Finesse Shot", "Chip Shot", "Power Shot", "Dead Ball", "Power Header", "Incisive Pass", "Pinged Pass",
    "Long Ball", "Tiki Taka", "Whipped Pass", "Jockey", "Block", "Intercept", "Anticipate", "Slide Tackle",
    "Bruiser", "Technical", "Rapid", "Flair", "First Touch", "Trickster", "Press Proven", "Quick Step",
    "Relentless", "Trivela", "Acrobatic", "Long Throw", "Aerial", "Far Throw", "Footwork", "Cross Claimer",
    "1v1 Close Down", "Far Reach", "Deflector", "Low Driven", "Aerial Fortress", "Enforcer", "Gamechanger",
    "Inventive", "Precision Header",
]

POSITIONS = ["GK", "SW", "RWB", "RB", "RCB", "CB", "LCB", "LB", "LWB", "RDM", "CDM", "LDM", "RM", "RCM", "CM",
             "LCM", "LM", "RAM", "CAM", "LAM", "RF", "CF", "LF", "RW", "RS", "ST", "LS", "LW"]

ACCELERATE = {"EXPLOSIVE": "Esplosivo", "MOSTLY_EXPLOSIVE": "Prevalentemente esplosivo",
              "CONTROLLED_EXPLOSIVE": "Controllato esplosivo", "CONTROLLED": "Controllato",
              "CONTROLLED_LENGTHY": "Controllato lungo", "MOSTLY_LENGTHY": "Prevalentemente lungo",
              "LENGTHY": "Lungo"}

# (sigla, nome, chiave fut.gg della statistica in copertina, [(caratteristica, chiave fut.gg)])
OUTFIELD = [
    ("VEL", "Velocità", "facePace", [("Accelerazione", "Acceleration"), ("Velocità scatto", "SprintSpeed")]),
    ("TIR", "Tiro", "faceShooting", [("Posizionamento", "Positioning"), ("Finalizzazione", "Finishing"),
                                     ("Potenza di tiro", "ShotPower"), ("Tiri da lontano", "LongShots"),
                                     ("Tiro al volo", "Volleys"), ("Rigori", "Penalties")]),
    ("PAS", "Passaggio", "facePassing", [("Visione di gioco", "Vision"), ("Cross", "Crossing"),
                                         ("Precisione punizioni", "FkAccuracy"), ("Passaggio corto", "ShortPassing"),
                                         ("Passaggio lungo", "LongPassing"), ("Effetto", "Curve")]),
    ("DRI", "Dribbling", "faceDribbling", [("Agilità", "Agility"), ("Equilibrio", "Balance"),
                                           ("Reattività", "Reactions"), ("Controllo palla", "BallControl"),
                                           ("Dribbling", "Dribbling"), ("Freddezza", "Composure")]),
    ("DIF", "Difesa", "faceDefending", [("Intercettamento", "Interceptions"),
                                        ("Precisione di testa", "HeadingAccuracy"),
                                        ("Consapevolezza difensiva", "DefensiveAwareness"),
                                        ("Contrasto in piedi", "StandingTackle"), ("Scivolata", "SlidingTackle")]),
    ("FIS", "Fisico", "facePhysicality", [("Elevazione", "Jumping"), ("Resistenza", "Stamina"),
                                          ("Forza", "Strength"), ("Aggressività", "Aggression")]),
]
GOALKEEPER = [
    ("TUF", "Tuffo", "gkFaceDiving", [("Tuffo", "GkDiving")]),
    ("PRE", "Presa", "gkFaceHandling", [("Presa", "GkHandling")]),
    ("RIN", "Rinvio", "gkFaceKicking", [("Rinvio", "GkKicking")]),
    ("RIF", "Riflessi", "gkFaceReflexes", [("Riflessi", "GkReflexes")]),
    ("VEL", "Velocità", "gkFaceSpeed", [("Accelerazione", "Acceleration"), ("Velocità scatto", "SprintSpeed")]),
    ("PIA", "Piazzamento", "gkFacePositioning", [("Piazzamento", "GkPositioning")]),
]

# nomi dei campi di EasySBC (inGameAttributes) per le stesse caratteristiche
EASYSBC_KEYS = {"FkAccuracy": "freeKickAccuracy", "StandingTackle": "standingTackles",
                "SlidingTackle": "slidingTackles"}


def _get_json(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, timeout=30):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _groups(face_of, attr_of, gk):
    out = []
    for short, label, face_key, attrs in (GOALKEEPER if gk else OUTFIELD):
        out.append({"key": short, "label": label, "value": face_of(face_key),
                    "attrs": [{"label": a, "value": attr_of(k)} for a, k in attrs]})
    return out


def _playstyle_list(ids, plus_ids):
    names = lambda xs: [PLAYSTYLES[i] for i in (xs or []) if isinstance(i, int) and 0 <= i < len(PLAYSTYLES)]
    plus = names(plus_ids)
    return [{"name": n, "plus": True} for n in plus] + [{"name": n, "plus": False} for n in names(ids) if n not in plus]


def from_futgg(d):
    pos = d.get("position")
    gk = pos == 0
    name = d.get("commonName") or d.get("nickname") or f"{d.get('firstName') or ''} {d.get('lastName') or ''}".strip()
    img = d.get("cardImagePath") or d.get("futggCardImagePath") or d.get("simpleCardImagePath")
    by_pos = lambda i: POSITIONS[i] if isinstance(i, int) and 0 <= i < len(POSITIONS) else None
    attr = lambda k: d.get("attribute" + k)
    sub = lambda key: (d.get(key) or {}).get("name")
    return {
        "id": d.get("eaId"),
        "name": name,
        "rating": d.get("overall"),
        "position": by_pos(pos),
        "alt_positions": [p for p in map(by_pos, d.get("alternativePositionIds") or []) if p],
        "version": sub("rarity"),
        "club": sub("club"), "league": sub("league"), "nation": sub("nation"),
        "foot": {1: "Destro", 2: "Sinistro"}.get(d.get("foot")),
        "weak_foot": d.get("weakFoot"), "skill_moves": d.get("skillMoves"),
        "height": d.get("height"), "weight": d.get("weight"), "birth_date": d.get("dateOfBirth"),
        "accelerate": ACCELERATE.get(d.get("accelerateType") or "", d.get("accelerateType")),
        "work_rates": [w for w in (d.get("attackingWorkrate"), d.get("defensiveWorkrate")) if w],
        "goalkeeper": gk,
        "groups": _groups(lambda k: d.get(k), attr, gk),
        "playstyles": _playstyle_list(d.get("playstyles"), d.get("playstylesPlus")),
        "has_playstyles": True,
        "image_url": FUTGG_CARD_PNG.format(img) if img else None,
        "source": "fut.gg",
        "source_url": "https://www.fut.gg" + d["url"] if d.get("url") else None,
        "tradeable": not d.get("isUntradeable"),
    }


def from_easysbc(d):
    pos = d.get("preferredPosition")
    gk = pos == "GK"
    ig = d.get("inGameAttributes") or {}
    attr = lambda k: ig.get(EASYSBC_KEYS.get(k) or (k[0].lower() + k[1:]))
    face = d.get("attributes") or []
    keys = [g[2] for g in (GOALKEEPER if gk else OUTFIELD)]
    face_of = lambda k: face[keys.index(k)] if keys.index(k) < len(face) else None
    return {
        "id": d.get("resourceId"),
        "name": d.get("cardName") or d.get("name"),
        "rating": d.get("rating"),
        "position": pos,
        "alt_positions": [p for p in d.get("possiblePositions") or [] if p != pos],
        "version": d.get("cardType"),
        "club": None, "league": None, "nation": None,
        "foot": {"Right": "Destro", "Left": "Sinistro"}.get(d.get("preferredFoot"), d.get("preferredFoot")),
        "weak_foot": d.get("weakFoot"), "skill_moves": d.get("skillMoves"),
        "height": d.get("height"), "weight": d.get("weight"), "birth_date": None,
        "accelerate": None, "work_rates": [],
        "goalkeeper": gk,
        "groups": _groups(face_of, attr, gk),
        "playstyles": [],
        "has_playstyles": False,  # EasySBC usa codici propri: senza nomi affidabili meglio non mostrarli
        "image_url": d.get("playerUrl"),
        "source": "EasySBC",
        "source_url": None,
        "tradeable": (d.get("priceInfo") or {}).get("source", "market") == "market",
    }


def fetch(ea_id):
    """Scheda normalizzata della carta con quell'ID EA. Solleva RuntimeError se nessuna fonte risponde."""
    errors = []
    try:
        data = _get_json(FUTGG_PLAYER.format(int(ea_id))).get("data")
        if data:
            return from_futgg(data)
        errors.append("fut.gg: carta non trovata")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        errors.append(f"fut.gg: {e}")
    try:
        data = _get_json(EASYSBC_PLAYER.format(int(ea_id)))
        if data.get("resourceId"):
            return from_easysbc(data)
        errors.append("EasySBC: carta non trovata")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        errors.append(f"EasySBC: {e}")
    raise RuntimeError("scheda non disponibile (" + "; ".join(errors) + ")")


if __name__ == "__main__":
    import sys
    print(json.dumps(fetch(sys.argv[1] if len(sys.argv) > 1 else 50563395), indent=1, ensure_ascii=False))
