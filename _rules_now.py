# -*- coding: utf-8 -*-
import json
from pathlib import Path
state = json.loads(Path(r"C:\Users\cad\AppData\Local\Temp\fc27-remote\state.json").read_text(encoding="utf-8"))
print("players", len(state.get("players") or []))
for p in state.get("players") or []:
    r = p.get("rule") or {}
    if not r.get("enabled") and not r.get("dip"):
        continue
    print(f"{p.get('id')} {p.get('name')} en={r.get('enabled')} dip={r.get('dip')} "
          f"max_buy={r.get('max_buy')} sell={r.get('sell_price')} min_p={r.get('min_profit')} "
          f"hold={r.get('max_holding')} keep={r.get('keep')} sim={r.get('simulate')}")
