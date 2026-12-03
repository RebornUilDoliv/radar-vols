"""Diagnostic : affiche les prix bruts que renvoie Travelpayouts pour quelques trajets (jamais la clé)."""
import os, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import radar

token = os.environ["TRAVELPAYOUTS_TOKEN"]
CHECKS = [("SAO", "POA", "2027-05-01", "2027-05-02"), ("PAR", "LIS", None, None)]
FIELDS = ("price", "value", "departure_at", "depart_date", "return_at", "return_date", "transfers", "number_of_changes",
          "airline", "gate", "found_at", "actual", "expires_at", "duration", "distance", "origin", "destination")


def show(title, rows, only=None):
    rows = rows if isinstance(rows, list) else ([rows] if rows else [])
    rows = [r for r in rows if not only or only in (r.get("destination"), r.get("destination_airport"))]
    print(f"  {title} : {len(rows)} ligne(s)")
    for r in rows[:8]:
        print("     ", {k: r[k] for k in FIELDS if k in r})


for market in ("fr", "us", "ae", "br"):
    for origin, dest, d1, d2 in CHECKS:
        client = radar.Travelpayouts(token, {"currency": "eur", "market": market, "origin_city": origin})
        print(f"=== {origin} -> {dest} · marché {market}")
        cd = client.get("/v1/city-directions", origin=origin) or {}
        show("city-directions", cd.get(dest) if isinstance(cd, dict) else None)
        for affil in ("true", "false"):
            lat = client.get("/v2/prices/latest", origin=origin, destination=dest, period_type="year", one_way="false",
                             show_to_affiliates=affil, sorting="price", limit=10)
            show(f"v2/prices/latest (affiliés={affil})", lat)
        if d1:
            exact = client.get("/aviasales/v3/prices_for_dates", origin=origin, destination=dest, departure_at=d1, return_at=d2,
                               one_way="false", sorting="price", unique="false", limit=10)
            show("prices_for_dates dates exactes", exact)
            month = client.get("/aviasales/v3/prices_for_dates", origin=origin, destination=dest, departure_at=d1[:7],
                               one_way="false", sorting="price", unique="false", limit=10)
            show("prices_for_dates mois", month)
        print(f"  appels : {client.calls}, échecs : {client.failures}")
