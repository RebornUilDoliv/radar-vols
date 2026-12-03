import tempfile
import unittest
from unittest import mock
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import radar
import world

TODAY = date(2026, 11, 5)
SITE = {"marker": "1", "project": "2", "program": "3", "campaign": "4"}


def fare(code, price, ahead=30):
    depart = TODAY + timedelta(days=ahead)
    return radar.Offer(destination=code, price=price, depart=depart, back=depart + timedelta(days=5))


class WorldTests(unittest.TestCase):
    def test_keeps_cheapest_price_per_destination(self):
        rows = world.best_routes("LON", [fare("TYO", 700), fare("TYO", 500)], {"TYO": {}}, SITE, TODAY)
        self.assertEqual([(r["from"], r["to"], r["price"]) for r in rows], [("LON", "TYO", 500)])
        self.assertIn("tp.media", rows[0]["link"])

    def test_ignores_origin_unknown_cities_and_past_trips(self):
        rows = world.best_routes("LON", [fare("LON", 10), fare("ZZZ", 10), fare("TYO", 10, -1)], {"LON": {}, "TYO": {}}, SITE, TODAY)
        self.assertEqual(rows, [])

    def test_recent_file_is_not_refreshed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "world.json"
            now = datetime(2026, 11, 5, tzinfo=timezone.utc)
            self.assertFalse(world.is_recent(path, now))
            path.write_text('{"updated":"2026-11-04T23:40+00:00"}')
            self.assertTrue(world.is_recent(path, now))
            self.assertFalse(world.is_recent(path, now + timedelta(days=1)))


NOW = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)


def live_row(code, price, ahead=30, transfers=0):
    depart = TODAY + timedelta(days=ahead)
    return {"price": price, "departure_at": f"{depart}T09:00:00-03:00", "return_at": f"{depart + timedelta(days=5)}T06:30:00-03:00",
            "transfers": transfers, "origin": "SAO", "destination": code}


class FakeClient:
    """Répond comme prices_for_dates : les lignes enregistrées pour la destination demandée."""
    def __init__(self, live=None, error=False):
        self.search = {"origin_city": "SAO"}
        self.failures = 0
        self.live = live or {}
        self.error = error
        self.asked = []

    def fetch(self, path, *, retries=2, **params):
        self.asked.append((path, params["destination"], params["departure_at"], params["return_at"]))
        if self.error:
            self.failures += 1
            return None, True
        return self.live.get(params["destination"], []), False


def stale(code, price, days_old):
    offer = fare(code, price)
    offer.found_at = NOW - timedelta(days=days_old)
    return offer


class VerificationTests(unittest.TestCase):
    def test_an_old_cheap_fare_gets_the_live_price_of_its_exact_dates(self):
        client = FakeClient({"POA": [live_row("POA", 62), live_row("POA", 54)]})
        routes, stats = world.refine(client, "SAO", [stale("POA", 10, 4)], SITE, NOW)
        self.assertEqual([(r["to"], r["price"], r.get("v")) for r in routes], [("POA", 54, 1)])
        self.assertEqual((stats["controlled"], stats["corrected"], stats["removed"]), (1, 1, 0))
        self.assertEqual(client.asked[0][2:], (str(TODAY + timedelta(days=30)), str(TODAY + timedelta(days=35))))
        self.assertIn("aviasales.com%2Fsearch%2FSAO", routes[0]["link"])  # recherche sur les dates, pas un billet précis

    def test_a_fare_with_no_live_ticket_is_removed(self):
        routes, stats = world.refine(FakeClient({}), "SAO", [stale("POA", 10, 4)], SITE, NOW)
        self.assertEqual(routes, [])
        self.assertEqual(stats["removed"], 1)

    def test_a_ticket_on_other_dates_does_not_confirm_the_price(self):
        routes, _ = world.refine(FakeClient({"POA": [live_row("POA", 54, ahead=40)]}), "SAO", [stale("POA", 10, 4)], SITE, NOW)
        self.assertEqual(routes, [])

    def test_on_error_only_a_recent_fare_is_kept_and_it_is_not_marked_checked(self):
        client = FakeClient(error=True)
        routes, stats = world.refine(client, "SAO", [stale("POA", 10, 1), stale("LIS", 20, 6)], SITE, NOW)
        self.assertEqual([(r["to"], r.get("v")) for r in routes], [("POA", None)])
        self.assertEqual(stats["errors"], 2)

    def test_beyond_the_checked_ones_only_recent_fares_are_kept(self):
        offers = [stale("POA", 30, 1), stale("LIS", 40, 2), stale("MAD", 50, 9), fare("ROM", 60)]
        with mock.patch.object(world, "VERIFY_PER_ORIGIN", 1):
            routes, stats = world.refine(FakeClient({"POA": [live_row("POA", 31)]}), "SAO", offers, SITE, NOW)
        self.assertEqual([(r["to"], r["price"], r.get("v")) for r in routes], [("POA", 31, 1), ("LIS", 40, None), ("ROM", 60, None)])
        self.assertEqual(stats["controlled"], 1)

    def test_out_of_budget_means_no_checks_but_still_no_old_fares(self):
        client = FakeClient()
        routes, stats = world.refine(client, "SAO", [stale("POA", 10, 4), stale("LIS", 20, 6)], SITE, NOW, deadline=0)
        self.assertEqual((client.asked, [r["to"] for r in routes], stats["controlled"]), ([], ["POA"], 0))

    def test_long_stays_are_not_sent_to_the_api_and_use_no_checking_slot(self):
        long_stay = stale("LIS", 20, 1)
        long_stay.back = long_stay.depart + timedelta(days=45)
        client = FakeClient({"POA": [live_row("POA", 31)]})
        with mock.patch.object(world, "VERIFY_PER_ORIGIN", 1):
            routes, stats = world.refine(client, "SAO", [long_stay, stale("POA", 30, 1)], SITE, NOW)
        self.assertEqual([call[1] for call in client.asked], ["POA"])
        self.assertEqual([(r["to"], r.get("v")) for r in routes], [("LIS", None), ("POA", 1)])
        self.assertEqual((stats["controlled"], stats["errors"]), (1, 0))

    def test_an_uncheckable_long_stay_must_be_very_recent(self):
        old = stale("LIS", 20, 3)
        old.back = old.depart + timedelta(days=45)
        routes, _ = world.refine(FakeClient(), "SAO", [old], SITE, NOW)
        self.assertEqual(routes, [])


if __name__ == "__main__":
    unittest.main()
