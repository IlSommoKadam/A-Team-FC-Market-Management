"""Avvisa su Telegram (tramite il server remoto, che ha il bot collegato) che è uscita una nuova versione.

Chiamato a fine pubblicazione da publish_share.py (server) e dalla build dell'APK (app).
Indirizzo e token del server remoto stanno fuori dal progetto, in %APPDATA%/ATeamFCMarket/notify_remote.json:
    {"url": "https://host:porta", "token": "<X-Token>"}

Uso:  py notify_release.py server|app VERSIONE
Un errore qui non fa fallire la pubblicazione: scrive solo un avviso.
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

CONFIG = Path(os.environ.get("APPDATA", Path.home())) / "ATeamFCMarket" / "notify_remote.json"


def notify(what: str, version: str) -> bool:
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        req = urllib.request.Request(
            cfg["url"].rstrip("/") + "/api/telegram/release",
            data=json.dumps({"what": what, "version": version}).encode(),
            headers={"Content-Type": "application/json", "X-Token": cfg["token"]}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            ok = json.loads(r.read() or b"{}").get("ok")
        if not ok:
            raise RuntimeError("il server non ha inviato il messaggio")
        print(f"Avviso Telegram inviato: {what} {version}")
        return True
    except Exception as exc:
        print(f"ATTENZIONE: avviso Telegram non inviato ({exc})")
        return False


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("server", "app"):
        sys.exit(__doc__)
    notify(sys.argv[1], sys.argv[2])
