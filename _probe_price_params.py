import json, urllib.parse, urllib.request
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://www.fut.gg/"}

def get(url, params):
    u = url + "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(u, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

# try price filters on search
for params in (
    {"sorts": "-pageviews", "page": 1, "min_price": 20000, "max_price": 60000},
    {"sorts": "-pageviews", "page": 1, "priceMin": 20000, "priceMax": 60000},
    {"sorts": "-pageviews", "page": 1, "price__gte": 20000, "price__lte": 60000},
    {"sorts": "-pageviews", "page": 1, "has_price": "true"},
):
    d = get("https://www.fut.gg/api/fut/search/players/", params)
    rows = d.get("data") or []
    prices = [r.get("price") or r.get("currentDbPrice") for r in rows[:5]]
    print(params, "n", len(rows), "total", d.get("totalCount"), "prices", prices)

# momentum with price
d = get("https://www.fut.gg/api/fut/players/v2/momentum/24/", {"page": 1, "min_price": 20000, "max_price": 60000})
rows = d.get("data") or []
print("mom filter", len(rows), [(r.get("cardName"), r.get("currentDbPrice")) for r in rows[:5]])
