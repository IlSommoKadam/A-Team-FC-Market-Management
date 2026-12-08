import json, re, urllib.parse, urllib.request
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://www.fut.gg/"}
req = urllib.request.Request("https://assets.fut.gg/ts/assets/index-jbaJxn87.js", headers=UA)
js = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
# find search.forGameYear / search: definition near Bm expanded
i = js.find("search:ap(")
print("search:ap", i, js[i:i+200] if i>=0 else None)
i = js.find("search:np(")
print("search:np", i, js[i:i+200] if i>=0 else None)
for m in re.finditer(r"search:\w+\(\{path:`([^`]+)`", js):
    print("search path", m.group(1))
for m in re.finditer(r"forGameYear:.*?path:`([^`]+)`", js):
    if "search" in m.group(0).lower() or "player" in m.group(1):
        print("fgy", m.group(0)[:120], "->", m.group(1))

# try URLs
def get(url, params=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20)
    return json.loads(r.read())

for url in [
    "https://www.fut.gg/api/fut/global-search/27/players/",
    "https://www.fut.gg/api/fut/27/players/v2/search/",
    "https://www.fut.gg/api/fut/players/v2/search/",
]:
    try:
        d = get(url, {"sorts": "-pageviews", "page": 1})
        rows = d.get("data") if isinstance(d, dict) else d
        n = len(rows) if isinstance(rows, list) else "?"
        print(url.split(".gg")[-1], "ok", n, "keys", list(d)[:8] if isinstance(d, dict) else type(d))
        if isinstance(rows, list) and rows:
            r = rows[0]
            print(" ", {k: r.get(k) for k in ("eaId","cardName","price","currentDbPrice","overall")})
    except Exception as e:
        print(url.split(".gg")[-1], e)
