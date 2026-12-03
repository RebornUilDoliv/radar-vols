"""Relève les meilleurs prix depuis de grandes villes du monde entier."""
import json
import os
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import radar

ROOT = Path(__file__).parent
OUTPUT = ROOT / "docs" / "world.json"
MIN_HOURS = 0.75
MARKETS = ("fr", "us", "ae")      # certaines villes n'ont des prix que sur un autre marché
ORIGIN_MARKETS = {"MOW": ("ru",) + MARKETS}  # Moscou : les prix sont surtout sur le marché russe
VERIFY_PER_ORIGIN = 20   # les voyages les moins chers de chaque ville sont contrôlés un par un (ce sont ceux qu'on voit en premier)
VERIFY_THREADS = 4       # Travelpayouts refuse (HTTP 429) quand on lui demande trop vite
VERIFY_RETRIES = 5
VERIFY_BUDGET = 15 * 60  # secondes ; au-delà, on arrête de contrôler et on garde seulement les billets récents
MAX_CHECKABLE_STAY = 30  # Travelpayouts répond HTTP 400 aux séjours de plus de 30 jours : impossible de les contrôler
UNCHECKABLE_MAX_AGE = timedelta(hours=48)  # ces prix-là ne sont montrés que s'ils sont très récents


def is_recent(path, now):
    if not path.exists():
        return False
    updated = json.loads(path.read_text()).get("updated")
    return bool(updated) and now - datetime.fromisoformat(updated) < timedelta(hours=MIN_HOURS)


def cheapest_per_destination(origin, offers, places, today):
    """Le voyage le moins cher de chaque destination connue, du moins cher au plus cher."""
    best = {}
    for offer in offers:
        if offer.destination == origin or offer.destination not in places:
            continue
        if offer.depart <= today or offer.back <= offer.depart:
            continue
        if offer.destination not in best or offer.price < best[offer.destination].price:
            best[offer.destination] = offer
    return sorted(best.values(), key=lambda offer: offer.price)


def to_route(origin, offer, site, verified=False):
    row = {"from": origin, "to": offer.destination, "price": round(offer.price), "depart": str(offer.depart), "back": str(offer.back),
           "stops": offer.stops, "link": radar.partner_link(radar.aviasales_link(offer, {"origin_city": origin}), site)}
    if verified:
        row["v"] = 1  # prix confirmé sur les dates exactes du voyage
    return row


def best_routes(origin, offers, places, site, today):
    """Garde le prix le plus bas de chaque destination connue."""
    return [to_route(origin, offer, site) for offer in cheapest_per_destination(origin, offers, places, today)]


def check(client, offer):
    """Redemande à Travelpayouts le prix sur les dates exactes du voyage.
    Renvoie l'offre actuelle la moins chère, None si plus aucun billet n'existe à ces dates, ou "erreur"."""
    rows, failed = client.fetch("/aviasales/v3/prices_for_dates", retries=VERIFY_RETRIES, origin=client.search["origin_city"],
                                destination=offer.destination, departure_at=str(offer.depart), return_at=str(offer.back),
                                one_way="false", sorting="price", unique="false", limit=10)
    if failed:
        return "erreur"
    live = [o for row in rows or [] if (o := radar.to_offer(row, offer.destination)) and (o.depart, o.back) == (offer.depart, offer.back)]
    if not live:
        return None
    best = min(live, key=lambda o: o.price)
    best.link = ""  # le lien ouvre la recherche Aviasales sur ces dates : on y voit tous les prix actuels
    return best


def refine(client, origin, ranked, site, now, deadline=None):
    """Contrôle les moins chers ; les autres ne sont gardés que si leur relevé est récent."""
    head = [offer for offer in ranked if (offer.back - offer.depart).days <= MAX_CHECKABLE_STAY][:VERIFY_PER_ORIGIN]
    if deadline is not None and time.monotonic() > deadline:
        head = []
    taken = {id(offer) for offer in head}
    tail = [offer for offer in ranked if id(offer) not in taken]
    with ThreadPoolExecutor(VERIFY_THREADS) as pool:
        results = list(pool.map(lambda offer: check(client, offer), head))
    routes, stats = [], {"controlled": len(head), "corrected": 0, "removed": 0, "errors": 0, "examples": []}
    for offer, live in zip(head, results):
        if live == "erreur":
            stats["errors"] += 1
            if radar.is_fresh(offer, now):
                routes.append(to_route(origin, offer, site))
            continue
        if live is None:
            stats["removed"] += 1
            stats["examples"].append(f"{origin}>{offer.destination} {round(offer.price)} € retiré")
            continue
        if round(live.price) != round(offer.price):
            stats["corrected"] += 1
            if abs(live.price - offer.price) >= max(10, offer.price * .3):
                stats["examples"].append(f"{origin}>{offer.destination} {round(offer.price)} -> {round(live.price)} €")
        routes.append(to_route(origin, live, site, verified=True))
    for offer in tail:
        age = radar.MAX_FARE_AGE if (offer.back - offer.depart).days <= MAX_CHECKABLE_STAY else UNCHECKABLE_MAX_AGE
        if radar.is_fresh(offer, now, age):
            routes.append(to_route(origin, offer, site))
    return sorted(routes, key=lambda route: route["price"]), stats


def main():
    config = tomllib.loads((ROOT / "config.toml").read_text())
    token = os.environ.get("TRAVELPAYOUTS_TOKEN")
    if not token:
        print("TRAVELPAYOUTS_TOKEN manquant.", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    if is_recent(OUTPUT, now):
        print("Relevé mondial récent : rien à faire.")
        return 0
    places = radar.load_places()
    routes, totals = [], {"controlled": 0, "corrected": 0, "removed": 0, "errors": 0}
    deadline = time.monotonic() + VERIFY_BUDGET
    for origin in config["world"]["origins"]:
        found = []
        for market in ORIGIN_MARKETS.get(origin, MARKETS):
            client = radar.Travelpayouts(token, {**config["search"], "origin_city": origin, "market": market})
            ranked = cheapest_per_destination(origin, client.discovery(fresh_only=False), places, date.today())
            if ranked:
                found, stats = refine(client, origin, ranked, config["site"], now, deadline)
                for key in totals:
                    totals[key] += stats[key]
                for line in stats["examples"][:3]:
                    print("  contrôle :", line)
                break
        print(f"{origin} : {len(found)} routes")
        routes += found
    print(f"Contrôle des prix : {totals['controlled']} vérifiés, {totals['corrected']} corrigés, {totals['removed']} retirés, {totals['errors']} erreurs.")
    if not routes:
        print("Aucun prix mondial : fichier conservé.", file=sys.stderr)
        return 1
    OUTPUT.write_text(json.dumps({"updated": now.isoformat(timespec="minutes"), "routes": routes},
                                 ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{len(routes)} routes enregistrées.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
