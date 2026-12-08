# -*- coding: utf-8 -*-
import json
from datetime import datetime
from pathlib import Path

base = Path(r"C:\Users\cad\AppData\Local\Temp\fc27-remote")
state = json.loads((base / "state.json").read_text(encoding="utf-8"))
log = json.loads((base / "log-recent.json").read_text(encoding="utf-8"))

def ts(t):
    return datetime.fromtimestamp(t).strftime("%m-%d %H:%M") if t else "?"

pnl = state.get("pnl") or {}
print("VERSION", state.get("version"), "UPDATE", (state.get("update") or {}).get("local_version"))
print("SUMMARY", json.dumps(state.get("summary"), ensure_ascii=False))
print("PNL periods:")
for k in ("week", "month", "d30", "all"):
    if k in pnl:
        print(" ", k, pnl[k])
print("OPEN", pnl.get("open"))
print("--- CARDS ---")
for c in pnl.get("cards") or []:
    print(f"  {ts(c.get('buy_ts'))}->{ts(c.get('sold_ts')) if c.get('status')=='sold' else c.get('status')} "
          f"pid={c.get('player_id')} {c.get('name')} buy={c.get('buy_price')} sell={c.get('sell_price')} "
          f"status={c.get('status')} profit={c.get('profit')}")

st = state.get("settings") or {}
keys = [k for k in st if any(x in k for x in (
    "stop", "profit", "trade", "buy", "sell", "dip", "cycle", "scan", "fresh", "drift", "hold", "wl", "trading"))]
print("--- SETTINGS ---")
for k in sorted(keys):
    print(f"  {k}={st[k]}")

print("--- LOG recent count", len(log) if isinstance(log, list) else type(log))
rows = log if isinstance(log, list) else log.get("rows") or log.get("log") or []
print("rows", len(rows), "keys", list(rows[0].keys()) if rows else None)
# filter trade-ish
needles = ("Comprat", "Vendut", "vendita", "Stop", "stop", "Messo in vendita", "Simulazione",
           "perd", "profit", "Blocc", "non compro", "compro", "listat", "scad")
print("--- TRADE LINES ---")
for r in rows:
    msg = r.get("msg") or ""
    if any(n.lower() in msg.lower() for n in ("comprat", "vendut", "stop loss", "messo in vendita",
                                              "in vendita a", "profitto", "bloccata", "non compro",
                                              "simulazione")):
        print(ts(r.get("ts")), r.get("level"), msg[:240])
