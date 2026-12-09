import base64
import html
import io
import json
import re
import tempfile
import tomllib
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import build_site

SITE = tomllib.loads((Path(__file__).parent / "config.toml").read_text())["site"]
TODAY = date.today()


def revealed(page):
    """La page telle qu'un visiteur la voit une fois les liens partenaires dévoilés."""
    return re.sub(r'href="#" data-go="([^"]+)"',
                  lambda m: f'href="{html.escape(base64.b64decode(m.group(1)).decode())}"', page)


def offer(code, city, region, price, ahead, history=None):
    depart = TODAY + timedelta(days=ahead)
    return {"city": city, "code": code, "region": region, "price": price, "usual": None,
            "depart": str(depart), "back": str(depart + timedelta(days=5)), "stops": 0,
            "link": "https://tp.media/r?u=x&y=1", "history": history or [[str(TODAY), price]]}


class BuildTests(unittest.TestCase):
    def test_deals_page_lets_visitors_pick_a_departure_city(self):
        from types import SimpleNamespace
        page = SimpleNamespace(lang="fr", t=lambda key, **k: key, city=lambda code, name: {"PAR": "Paris", "NBO": "Nairobi"}[code])
        html = build_site.deals_picker(page, [{"code": "NBO"}, {"code": "PAR"}])
        self.assertIn('id="deals-origin"', html)
        self.assertIn('<option value="PAR" selected>Paris</option>', html)
        self.assertIn('<option value="NBO">Nairobi</option>', html)
        self.assertEqual(build_site.deals_picker(page, []), "")

    def test_city_without_photo_uses_one_from_its_country(self):
        from types import SimpleNamespace
        page = SimpleNamespace(countries={"cities": {"AAA": "FR", "BBB": "FR", "CCC": "JP"}})
        with mock.patch.object(build_site, "photo_exists", lambda code: code == "BBB"):
            self.assertEqual(build_site.cover_code(page, "BBB"), "BBB")
            self.assertEqual(build_site.cover_code(page, "AAA"), "BBB")
            self.assertEqual(build_site.cover_code(page, "CCC"), "")

    def test_destinations_never_show_the_same_photo_twice(self):
        from types import SimpleNamespace
        page = SimpleNamespace(lang="fr", root="/", base="/", site={"name": "Eunodia"}, countries={"cities": {"AAA": "FR", "BBB": "FR", "DDD": "FR"}},
                               t=lambda key, **k: key, city=lambda code, name: code, euro=lambda v: f"{v} €")
        places = [{"code": c, "slug": c.lower(), "routes": [({}, {"price": 50})]} for c in ("AAA", "BBB", "DDD")]
        with mock.patch.object(build_site, "photo_exists", lambda code: code == "BBB"), \
             mock.patch.object(build_site, "layout", lambda p, title, lead, path, body, **k: body):
            html = build_site.world_places_index(page, places, {c: "EU" for c in ("AAA", "BBB", "DDD")})
        self.assertEqual(html.count("photos/BBB.jpg"), 1)
        self.assertEqual(html.count('class="place"'), 3)

    def test_destination_page_has_unique_facts_and_faq(self):
        from types import SimpleNamespace
        from datetime import datetime, timezone
        names = {"PAR": "Paris", "TYO": "Tokyo", "LIS": "Lisbonne"}
        page = SimpleNamespace(lang="fr", geo={"PAR": [48.86, 2.35, "Europe/Paris"], "TYO": [35.68, 139.65, "Asia/Tokyo"]},
                               city=lambda code, name: names.get(code, name), euro=lambda v: f"{v} €", day=lambda iso, year=True: iso,
                               t=lambda key, **v: build_site.TEXT["fr"][key].format(**v) if v else build_site.TEXT["fr"][key])
        route = {"price": 512, "depart": "2026-12-01", "back": "2026-12-15"}
        place = {"code": "TYO", "routes": [({"code": "PAR"}, route), ({"code": "LIS"}, route)]}
        block, schema = build_site.place_facts(page, place, now=datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.assertIn("Tokyo en bref", block)
        self.assertIn("512 € depuis Paris", block)
        self.assertIn("9 710 km", block)
        self.assertIn("+8 h par rapport à Paris", block)
        self.assertIn("2 villes, dont Paris, Lisbonne", block)
        self.assertIn('"FAQPage"', schema)
        self.assertIn("Combien coûte un vol pour Tokyo ?", schema)

    def test_old_partner_links_move_to_current_project(self):
        old = {"offers": [{"link": "https://tp.media/r?marker=1&trs=595480&p=4114&u=x"}], "other": "https://example.com/?trs=1"}
        new = build_site.retrack(old, "597805")
        self.assertEqual(new["offers"][0]["link"], "https://tp.media/r?marker=1&trs=597805&p=4114&u=x")
        self.assertEqual(new["other"], "https://example.com/?trs=1")

    def test_row_city_is_clickable_without_its_own_page(self):
        from types import SimpleNamespace
        page = SimpleNamespace(lang="fr", root="/", city=lambda code, name: "Pise", day=lambda *a: "19 nov.", t=lambda *a, **k: "Voir", stops=lambda r: "direct", euro=lambda v: f"{v} €")
        origin = {"code": "PAR", "slug": "paris", "pages": []}
        route = {"to": "PSA", "price": 37, "depart": "2026-11-19", "back": "2026-11-21", "link": "https://tp.media/r?x=1"}
        html = build_site.world_row(page, origin, route)
        self.assertIn('<h3><a href="https://tp.media/r?x=1" rel="nofollow sponsored noopener" target="_blank">Pise</a></h3>', html)

    def build(self, offers, root_lang="fr"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        docs = Path(folder.name)
        (docs / "destinations" / "ancienne-ville").mkdir(parents=True)
        data = {"updated": "2026-11-04T14:40+00:00", "offers": offers}
        with mock.patch.object(build_site, "DOCS", docs), mock.patch.object(build_site, "ROOT_LANG", root_lang):
            places = {"PAR": {"name": "Paris", "country": "FR", "airports": ["CDG"]},
                      "BCN": {"name": "Barcelone", "country": "ES", "airports": ["BCN"]},
                      "ZZZ": {"name": "Sans vol", "country": "FR", "airports": []}}
            english = dict(places, BCN={"name": "Barcelona", "country": "ES", "airports": ["BCN"]})
            build_site.build(data, SITE, {"fr": (places, {"FR": "France"}), "en": (english, {"FR": "France"}), "es": (places, {"FR": "Francia"})})
        return docs

    def test_home_detects_browser_language_but_other_languages_do_not(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        home = (docs / "index.html").read_text()
        self.assertIn("navigator.languages", home)  # détection de la langue du navigateur sur la racine
        self.assertIn("location.replace", home)
        self.assertNotIn("navigator.languages", (docs / "en" / "index.html").read_text())  # pas de redirection depuis les autres langues

    def test_home_pages_offer_hotel_search_in_every_language(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        fr = (docs / "index.html").read_text()
        self.assertIn('id="hotel-search"', fr)
        self.assertIn(">Hôtels</button>", fr)
        self.assertEqual(fr.count('id="hotel-search"'), 1)
        self.assertIn(">فنادق</button>", (docs / "ar" / "index.html").read_text())
        self.assertNotIn("noindex", fr)

    def test_footer_links_social_accounts(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        page = (docs / "index.html").read_text()
        self.assertIn('href="https://www.instagram.com/eunodia_travel/"', page)
        self.assertIn('href="https://www.tiktok.com/@eunodia_travel"', page)
        self.assertIn('"sameAs": ["https://www.instagram.com/eunodia_travel/"', page)

    def test_who_page_is_hidden_for_now(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        self.assertFalse((docs / "qui-suis-je").exists())
        self.assertNotIn("qui-suis-je", (docs / "index.html").read_text())
        self.assertNotIn("qui-suis-je", (docs / "sitemap.xml").read_text())

    def test_builds_all_pages_and_removes_old_destinations(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30), offer("LON", "Londres", "Europe", 59, 200)])
        for page in ("index.html", "vols/index.html", "destinations/index.html", "a-propos/index.html",
                     "destinations/barcelone/index.html", "destinations/londres/index.html", "sitemap.xml", "robots.txt"):
            self.assertTrue((docs / page).exists(), page)
        self.assertFalse((docs / "destinations" / "ancienne-ville").exists())

    def test_legal_page_exists_without_identity(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        for page in ("mentions-legales/index.html", "en/mentions-legales/index.html", "es/mentions-legales/index.html"):
            text = (docs / page).read_text()
            self.assertIn("contact@eunodia.com", text)
            self.assertIn("GitHub", text)
            for forbidden in ("Cardozo", "Pintos", "132 546", "132546", "MESSAGERIES"):
                self.assertNotIn(forbidden, text)
        self.assertIn("mentions-legales/", (docs / "index.html").read_text())
        self.assertIn('class="page-hero"', (docs / "mentions-legales/index.html").read_text())

    def test_sections_split_soon_and_ahead(self):
        home = (self.build([offer("BCN", "Barcelone", "Europe", 43, 30), offer("LON", "Londres", "Europe", 59, 200)]) / "index.html").read_text()
        self.assertLess(home.index("Partir bientôt"), home.index("Réserver à l"))
        self.assertIn("Londres", home[home.index("Réserver à l"):])

    def test_escapes_city_and_links(self):
        docs = self.build([offer("BAD", "<script>x", "Europe", 40, 30)])
        self.assertNotIn("<script>x<", (docs / "index.html").read_text())
        self.assertIn("&amp;y=1", revealed(next((docs / "destinations").glob("*/index.html")).read_text()))

    def test_home_links_stay_on_site(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        home = (docs / "index.html").read_text()
        self.assertNotIn("tp.media", home.split('id="preparer"')[0])
        month = str(TODAY + timedelta(days=30))[:7]
        self.assertIn(f"destinations/barcelone/?mois={month}", home)
        self.assertIn(f'id="m-{month}"', (docs / "destinations/barcelone/index.html").read_text())

    def test_same_city_name_gets_unique_page(self):
        docs = self.build([offer("AAA", "Santiago", "Asie", 40, 30), offer("BBB", "Santiago", "Europe", 50, 30)])
        self.assertTrue((docs / "destinations" / "santiago-bbb" / "index.html").exists())

    def test_chart_needs_three_days(self):
        history = [[str(TODAY - timedelta(days=i)), 40 + i] for i in range(3)]
        docs = self.build([offer("BCN", "Barcelone", "Europe", 40, 30, history), offer("LON", "Londres", "Europe", 59, 30)])
        self.assertIn("data-history", (docs / "destinations/barcelone/index.html").read_text())
        self.assertNotIn("data-history", (docs / "destinations/londres/index.html").read_text())

    def test_city_list_keeps_only_cities_with_airports(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        self.assertEqual(json.loads((docs / "assets" / "cities-fr.json").read_text())[-1], ["PAR", "Paris", "France"])

    def test_booking_page_is_hidden_from_search(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        page = (docs / "test-reservation" / "index.html").read_text()
        self.assertIn('content="noindex, nofollow"', page)
        self.assertIn("Aucun vrai vol", page)
        self.assertNotIn("test-reservation", (docs / "sitemap.xml").read_text())

    def test_languages_stay_on_site(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        english = (docs / "en" / "index.html").read_text()
        self.assertIn('<html lang="en">', english)
        self.assertIn("Your next trip starts here.", english)
        self.assertIn("Barcelona", english)
        self.assertIn("€43", english)
        self.assertIn('hreflang="es"', english)
        self.assertIn("Vuelos París – Barcelone", (docs / "es/destinations/barcelone/index.html").read_text())
        self.assertIn("/en/vols/", (docs / "sitemap.xml").read_text())
        self.assertEqual(json.loads((docs / "en/prices.json").read_text())["offers"][0]["city"], "Barcelona")

    def test_destination_links_to_hotels_and_activities(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        page = (docs / "en/destinations/barcelone/index.html").read_text()
        page = revealed(page)
        self.assertNotIn("booking.com", page)
        self.assertIn("klook.com%2Fen-US%2Fhotels%2Fsearchresult%2F%3Fcity_id%3D108", page)
        self.assertIn("tp.media/r?", page)
        self.assertIn("campaign_id=89", page)
        self.assertIn("tiqets.com%2Fen%2Fsearch%3Fq%3DBarcelona", page)
        self.assertIn("campaign_id=120", page)
        self.assertIn("airhelp.com%2Fen%2F", page)
        self.assertIn("campaign_id=541", page)
        self.assertIn("kiwitaxi.com%2Fen", page)

    def test_partner_program_wraps_stay_links(self):
        site = dict(SITE, root="/", version="1", hotels_program="111", hotels_campaign="222", url="https://x.test/")
        html = build_site.stay_links(build_site.Page(site, "fr"), "São Paulo")
        self.assertIn("tp.media/r?", html)
        self.assertIn("p=111", html)
        self.assertIn("campaign_id=222", html)

    def test_photo_credits_live_on_their_own_page(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        self.assertTrue((docs / "credits" / "index.html").exists())
        self.assertIn("/credits/", (docs / "index.html").read_text())
        self.assertNotIn("figcaption", (docs / "destinations/barcelone/index.html").read_text())

    def test_newsletter_appears_once_configured(self):
        p = build_site.Page(dict(SITE, root="/", version="1", newsletter_url="", newsletter_urls={}), "fr")
        self.assertEqual(build_site.newsletter_block(p), "")
        p = build_site.Page(dict(SITE, root="/", version="1", newsletter_url="https://form.test/x", newsletter_urls={}), "es")
        block = build_site.newsletter_block(p)
        self.assertIn('action="https://form.test/x"', block)
        self.assertIn("required", block)
        self.assertIn("darme de baja", block)

    def test_newsletter_form_follows_the_visitor_language(self):
        site = dict(SITE, root="/", version="1", newsletter_url="https://form.test/fr", newsletter_urls={"en": "https://form.test/en", "es": "https://form.test/es"})
        urls = {lang: build_site.newsletter_url(build_site.Page(site, lang)) for lang in ("fr", "en", "es", "de", "zh")}
        self.assertEqual(urls, {"fr": "https://form.test/fr", "en": "https://form.test/en", "es": "https://form.test/es",
                                "de": "https://form.test/en", "zh": "https://form.test/en"})
        only_default = dict(site, newsletter_urls={})
        self.assertEqual(build_site.newsletter_url(build_site.Page(only_default, "de")), "https://form.test/fr")

    def test_results_page_speaks_the_visitor_language(self):
        for lang, word in (("es", "Encuentra tu vuelo"), ("de", "Finde deinen Flug"), ("fr", "Trouve ton vol"), ("ko", "항공편 찾기"), ("ru", "Найдите свой рейс")):
            html = build_site.results_page(build_site.Page(dict(SITE, root="/", version="1"), lang))
            self.assertIn(word, html)
            self.assertNotIn("Find your flight", html)

    def test_russian_site_is_built(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        page = (docs / "ru/index.html").read_text()
        self.assertIn('<html lang="ru"', page)
        self.assertIn("Ваше следующее путешествие", page)
        self.assertIn(">Русский<", (docs / "index.html").read_text())
        self.assertEqual(build_site.DATE_MONTHS["ru"][10], "ноября")
        self.assertEqual(build_site.DATE_MONTHS["fr"], build_site.MONTHS["fr"])

    def test_russian_titles_decline_city_names(self):
        p = build_site.Page(dict(SITE, root="/", version="1"), "ru")
        p.cases = {"MOW": {"su": "Москва", "ro": "Москвы", "vi": "в Москву"}}
        self.assertEqual(p.t("hub_title", city="Москва", from_city=p.from_city("MOW", "Москва")), "Дешёвые авиабилеты из Москвы")
        self.assertEqual(p.t("to_title", city="Москва", to_city=p.to_city("MOW", "Москва")), "Авиабилеты в Москву")
        self.assertEqual(p.from_city("XXX", "Тест"), "из города Тест")
        self.assertEqual(p.from_city("MOW", "Moscow"), "из города Moscow")  # nom affiché différent : pas de forme déclinée
        self.assertEqual(p.to_city("XXX", "Тест"), "— Тест")

    def test_japanese_dates_and_prices_read_naturally(self):
        p = build_site.Page(dict(SITE, root="/", version="1"), "ja")
        with mock.patch.object(build_site, "RATES", dict(build_site.RATES, JPY=170.0)):
            self.assertEqual((p.day("2026-12-03"), p.day("2026-12-03", False), p.month("2027-01"), p.euro(1234)),
                             ("2026年12月3日", "12月3日", "2027年1月", "¥209,800"))  # les pages japonaises affichent des yens
        self.assertEqual(build_site.Page(dict(SITE, root="/", version="1"), "ko").day("2026-12-03", False), "12월 3일")
        self.assertEqual(build_site.Page(dict(SITE, root="/", version="1"), "fr").day("2026-12-03"), "3 déc. 2026")
        self.assertIn("フライトを探す", build_site.results_page(p))

    def test_chinese_pages_speak_to_baidu(self):
        zh = build_site.results_page(build_site.Page(dict(SITE, root="/", version="1"), "zh"))
        self.assertIn('content="no-transform"', zh)
        self.assertIn("特价机票", zh)
        self.assertNotIn("no-transform", build_site.results_page(build_site.Page(dict(SITE, root="/", version="1"), "fr")))

    def test_budapest_keeps_its_name_in_each_script(self):
        names = build_site.clean_names({"fr": {"BUD": "Buda"}, "ru": {"BUD": "Будапешт"}, "zh": {"BUD": "布达佩斯"}})
        self.assertEqual((names["fr"]["BUD"], names["ru"]["BUD"], names["zh"]["BUD"]), ("Budapest", "Будапешт", "布达佩斯"))

    def test_404_language_links_go_to_each_home(self):
        html = build_site.missing_page(build_site.Page(dict(SITE, root="/", version="1"), "fr"))
        self.assertNotIn("/en/404.html", html)
        self.assertIn('href="/en/" lang="en"', html)
        self.assertNotIn('hreflang="en" href="https://', html)

    def test_guide_uses_measured_prices(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30), offer("BCN", "Barcelone", "Europe", 90, 90)])
        page = (docs / "destinations/barcelone/index.html").read_text()
        page = revealed(page)
        self.assertIn("Quand partir à Barcelone", page)
        self.assertIn("43 €", page)
        self.assertIn("90 €", page)
        self.assertIn("campaign_id=87", page)

    def test_logo_is_in_header_and_footer(self):
        docs = self.build([offer("BCN", "Barcelone", "Europe", 43, 30)])
        self.assertEqual((docs / "index.html").read_text().count('class="mark"'), 2)

    def deals(self):
        return [offer("BCN", "Barcelone", "Europe", 43, 30), offer("LIS", "Lisbonne", "Europe", 60, 30),
                offer("ROM", "Rome", "Europe", 80, 30), offer("TYO", "Tokyo", "Asie", 480, 30)]

    def test_collections_need_three_cities(self):
        groups = build_site.collections(self.deals())
        slugs = {g["slug"] for g in groups}
        self.assertIn("europe", slugs)
        self.assertIn("moins-de-100-euros", slugs)
        self.assertNotIn("asie", slugs)

    def test_collection_page_is_in_every_language_and_sitemap(self):
        docs = self.build(self.deals())
        page = (docs / "vols-pas-chers" / "europe" / "index.html").read_text()
        self.assertIn("Vols pas chers depuis Paris : Europe", page)
        self.assertIn("Le moins cher : Barcelone", page)
        self.assertIn("Cheap flights from Paris: Europe", (docs / "en" / "vols-pas-chers" / "europe" / "index.html").read_text())
        self.assertIn("vols-pas-chers/moins-de-100-euros/", (docs / "sitemap.xml").read_text())

    def test_titles_carry_cheap_and_the_price_in_fr_en_es(self):
        docs = self.build(self.deals())
        self.assertIn("<title>Eunodia — vols pas chers depuis Paris, prix du jour</title>", (docs / "index.html").read_text())
        self.assertIn("<title>Eunodia — cheap flights from Paris, today&#x27;s prices</title>", (docs / "en" / "index.html").read_text())
        self.assertRegex((docs / "vols-pas-chers" / "europe" / "index.html").read_text(),
                         r"<title>Vols pas chers depuis Paris : Europe, dès 43 € \| Eunodia</title>")
        self.assertRegex((docs / "vols-pas-chers" / "moins-de-100-euros" / "index.html").read_text(),
                         r"<title>Vols à moins de 100 € depuis Paris : 3 destinations \| Eunodia</title>")
        self.assertIn("Vol Paris Barcelone pas cher : dès 43 €", (docs / "destinations" / "barcelone" / "index.html").read_text())
        self.assertIn("Vuelos baratos París Barcelone: desde 43 €", (docs / "es" / "destinations" / "barcelone" / "index.html").read_text())

    def test_month_selection_names_the_year(self):
        docs = self.build(self.deals())
        month = date.fromisoformat(self.deals()[0]["depart"])
        slug = build_site.slug(build_site.MONTHS["fr"][month.month - 1])
        page = (docs / "vols-pas-chers" / slug / "index.html").read_text()
        self.assertIn(f"{build_site.MONTHS['fr'][month.month - 1]} {month.year}", page)

    def test_direct_flights_selection_exists_in_every_language(self):
        docs = self.build(self.deals())
        page = (docs / "vols-pas-chers" / "vols-directs" / "index.html").read_text()
        self.assertIn("Vols directs pas chers depuis Paris, dès 43 €", page)
        self.assertIn("vols-pas-chers/vols-directs/", (docs / "vols-pas-chers" / "index.html").read_text())
        self.assertTrue((docs / "es" / "vols-pas-chers" / "vols-directs" / "index.html").exists())
        sitemap = (docs / "sitemap.xml").read_text()
        self.assertIn("/es/vols-pas-chers/vols-directs/", sitemap)
        for lang in build_site.LANGS:
            self.assertTrue((docs / lang / "vols-pas-chers" / "vols-directs" / "index.html").exists() or lang == "fr", lang)
            self.assertIn(f"{'' if lang == 'fr' else '/' + lang}/vols-pas-chers/vols-directs/", sitemap, lang)

    def test_search_titles_are_translated_in_every_language(self):
        keys = ("home_seo", "hub_seo", "to_seo", "dest_seo", "coll_seo", "coll_seo_budget", "coll_weekend", "coll_nonstop",
                "coll_meta_weekend", "coll_meta_nonstop", "deals_trips")
        english = build_site.TEXT["en"]
        for path in sorted((Path(__file__).parent / "locales").glob("*.json")):
            text = json.loads(path.read_text())["text"]
            for key in keys:
                self.assertIn(key, text, f"{path.stem}: {key}")
                self.assertNotEqual(text[key], english[key], f"{path.stem}: {key}")

    def test_other_languages_get_cheap_titles_with_price(self):
        docs = self.build(self.deals())
        self.assertIn("<title>Eunodia — günstige Flüge ab Paris, Preise des Tages</title>", (docs / "de" / "index.html").read_text())
        self.assertRegex((docs / "de" / "destinations" / "barcelone" / "index.html").read_text(), r"<title>Günstige Flüge Paris nach Barcelona: ab 43 € \| Eunodia</title>")
        self.assertRegex((docs / "ja" / "vols-pas-chers" / "vols-directs" / "index.html").read_text(), r"<title>パリ発の格安直行便、¥[\d,]+〜 \| Eunodia</title>")

    def test_weekend_selection_keeps_two_to_four_nights(self):
        def trip(code, nights):
            o = offer(code, code, "Europe", 50, 30)
            return {**o, "back": str(date.fromisoformat(o["depart"]) + timedelta(days=nights))}
        offers = [trip("BCN", 3), trip("LIS", 2), trip("ROM", 4), trip("TYO", 6), trip("LON", 1)]
        week = next(g for g in build_site.collections(offers) if g["slug"] == "week-end")
        self.assertEqual({o["code"] for o in week["best"]}, {"BCN", "LIS", "ROM"})

    def test_old_collections_are_removed(self):
        docs = self.build(self.deals())
        self.assertFalse((docs / "vols-pas-chers" / "asie").exists())

    def test_analytics_beacon_follows_config(self):
        docs = self.build(self.deals())
        token = tomllib.loads(Path("config.toml").read_text())["site"]["analytics_token"]
        self.assertEqual("cloudflareinsights" in (docs / "index.html").read_text(), bool(token))

    def test_world_pages_only_for_popular_routes(self):
        names = {"LON": "Londres", "PAR": "Paris", "TYO": "Tokyo", "LIS": "Lisbonne"}
        rows = [{"from": o, "to": t, "price": 100, "depart": "2027-01-01", "back": "2027-01-05", "stops": 0, "link": "https://tp.media/r"}
                for o, t in (("LON", "TYO"), ("PAR", "TYO"), ("LON", "LIS"))]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(build_site, "DOCS", Path(folder)), mock.patch.object(build_site, "POPULAR_ORIGINS", 2):
            (Path(folder) / "world.json").write_text(json.dumps({"updated": "x", "routes": rows}))
            origins = build_site.load_world(names)
        london = next(o for o in origins if o["code"] == "LON")
        self.assertEqual(len(london["routes"]), 2)
        self.assertEqual([r["to"] for r in london["pages"]], ["TYO"])

    def test_clean_names_fixes_source_errors(self):
        names = build_site.clean_names({"fr": {"ZZZ": "ZZZ", "MAD": "Ville de Madrid", "BUD": "Buda", "LCA": "Citium"},
                                        "en": {"ZZZ": "Zedville", "MAD": "Madrid", "BUD": "Budapest", "LCA": "Larnaca"}})
        self.assertEqual(names["fr"], {"ZZZ": "Zedville", "MAD": "Madrid", "BUD": "Budapest", "LCA": "Larnaca"})

    def test_custom_trip_page_is_french_only(self):
        docs = self.build(self.deals())
        page = (docs / "voyage-sur-mesure" / "index.html").read_text()
        self.assertIn('id="custom-form"', page)
        self.assertIn("Tu réserves", page)
        self.assertIn("voyage-sur-mesure/", (docs / "index.html").read_text())
        self.assertFalse((docs / "en" / "voyage-sur-mesure").exists())
        self.assertNotIn("voyage-sur-mesure", (docs / "en" / "index.html").read_text())

    def test_test_booking_is_hidden_from_public_pages(self):
        docs = self.build(self.deals())
        self.assertNotIn("test-reservation", (docs / "index.html").read_text())
        self.assertTrue((docs / "test-reservation" / "index.html").exists())

    def test_continent_from_city_data(self):
        self.assertEqual(build_site.continent({"time_zone": "America/Lima", "country_code": "PE"}), "SA")
        self.assertEqual(build_site.continent({"time_zone": "America/New_York", "country_code": "US"}), "NA")
        self.assertEqual(build_site.continent({"time_zone": "Atlantic/Canary", "country_code": "ES"}), "EU")

    def test_world_destinations_group_routes(self):
        page = {"to": "TYO", "to_slug": "tokyo", "price": 500}
        cheaper = {"to": "TYO", "to_slug": "tokyo", "price": 400}
        origin = {"code": "LON", "slug": "londres", "pages": [page], "routes": [page]}
        other = {"code": "PAR", "slug": "paris", "pages": [], "routes": [cheaper]}
        places = build_site.world_destinations([origin, other])
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["routes"][0][0]["code"], "PAR")

    def test_home_presents_site_features(self):
        page = (self.build(self.deals()) / "index.html").read_text()
        self.assertIn("Tout ce que tu peux faire sur Eunodia", page)
        self.assertIn('id="preparer"', page)

    def test_ticker_shows_best_price_per_country(self):
        names = {"LON": "Londres", "TYO": "Tokyo"}
        route = {"to": "TYO", "to_slug": "tokyo", "from": "LON", "price": 400, "link": "x"}
        origin = {"code": "LON", "slug": "londres", "routes": [route], "pages": [route]}
        page = build_site.Page({"root": "/"}, "fr", names)
        page.countries = {"cities": {"TYO": "JP"}, "names": {"fr": {"JP": "Japon"}}}
        html = build_site.ticker_block(page, [origin])
        self.assertIn("Japon", html)
        self.assertIn("400", html)
        self.assertIn("/vers/tokyo/", html)

    def test_one_day_is_singular(self):
        self.assertEqual(build_site.Page({"root": "/"}, "fr").t("days", count=1), "1 jour")

    def test_newsletter_confirmation_page_is_hidden_from_search(self):
        page = (self.build(self.deals()) / "newsletter-confirmee" / "index.html").read_text()
        self.assertIn("bienvenue", page)
        self.assertIn('content="noindex, nofollow"', page)

    def test_footer_shows_contact_email(self):
        self.assertIn("mailto:contact@eunodia.com", (self.build(self.deals()) / "index.html").read_text())

    def test_distance_and_time_difference(self):
        paris, tokyo = [48.85, 2.35, "Europe/Paris"], [35.68, 139.69, "Asia/Tokyo"]
        self.assertAlmostEqual(build_site.distance_km(paris, tokyo), 9700, delta=100)
        self.assertEqual(build_site.time_difference(paris, tokyo, "2027-01-15"), 8)
        self.assertIsNone(build_site.time_difference(paris, [0, 0, None], "2027-01-15"))

    def test_home_declares_site_schema(self):
        page = (self.build(self.deals()) / "index.html").read_text()
        self.assertIn('"@type": "Organization"', page)
        self.assertIn('application/ld+json', page)

    def test_about_page_has_photo_header(self):
        html = '<section class="page wrap narrow"><h1>Infos</h1><p class="lead">Texte</p></section>'
        site = {"root": "/", "url": "https://eunodia.com/", "name": "Eunodia"}
        out = build_site.page_hero(build_site.Page(site, "fr"), "a-propos/", html, "")
        self.assertIn('class="page-hero"', out)
        self.assertIn('class="page wrap narrow"', out)

    def test_slug_removes_accents(self):
        self.assertEqual(build_site.slug("Montréal – Dorval"), "montreal-dorval")

    def test_slug_keeps_letters_without_accent_form(self):
        self.assertEqual(build_site.slug("Łódź"), "lodz")
        self.assertEqual(build_site.slug("Đà Nẵng"), "da-nang")
        self.assertEqual(build_site.slug("Tromsø"), "tromso")
        self.assertEqual(build_site.slug("Łódź", legacy=True), "odz")

    def test_busiest_city_keeps_plain_slug_and_slug_is_remembered(self):
        pairs = [("ROM", "Rome"), ("RMA", "Rome")]
        self.assertEqual(build_site.unique_slugs(pairs), {"ROM": "rome", "RMA": "rome-rma"})
        self.assertEqual(build_site.unique_slugs(pairs, kept={"RMA": "rome"}), {"RMA": "rome", "ROM": "rome-rom"})
        self.assertEqual(build_site.unique_slugs(pairs, kept={"ROM": "roma"}), {"ROM": "rome", "RMA": "rome-rma"})

    def test_destination_slug_follows_displayed_name(self):
        cities = build_site.destinations([offer("BUD", "Buda", "Europe", 60, 30), offer("ACE", "ACE", "Europe", 70, 30)],
                                         {"BUD": "Budapest", "ACE": "Lanzarote"})
        self.assertEqual({c["code"]: c["slug"] for c in cities}, {"BUD": "budapest", "ACE": "lanzarote"})
        self.assertEqual(build_site.DEST_RENAMES, {"buda": "budapest", "ace": "lanzarote"})

    def test_renamed_city_redirects_to_its_new_page(self):
        with tempfile.TemporaryDirectory() as folder:
            docs, state = Path(folder) / "docs", Path(folder) / "pages.json"
            for page in ("", "vers/lodz/", "de/depuis/rome/naples/", "de/depuis/rome/", "destinations/budapest/"):
                build_site.write(docs / page / "index.html", "<html>page</html>")
            state.write_text(json.dumps(["vers/odz/", "de/depuis/rome-rom/naples-nap/", "de/depuis/rome-rom/oslo/", "destinations/buda/"]))
            with mock.patch.object(build_site, "DOCS", docs), mock.patch.object(build_site, "GONE_PAGES", []), \
                    mock.patch.dict(build_site.WORLD_RENAMES, {"odz": "lodz", "rome-rom": "rome", "naples-nap": "naples"}, clear=True), \
                    mock.patch.dict(build_site.DEST_RENAMES, {"buda": "budapest"}, clear=True):
                build_site.keep_moved_pages(state, "https://eunodia.com/")
            self.assertIn('url=https://eunodia.com/vers/lodz/"', (docs / "vers/odz/index.html").read_text())
            self.assertIn('url=https://eunodia.com/de/depuis/rome/naples/"', (docs / "de/depuis/rome-rom/naples-nap/index.html").read_text())
            self.assertIn('url=https://eunodia.com/de/depuis/rome/"', (docs / "de/depuis/rome-rom/oslo/index.html").read_text())
            self.assertIn('url=https://eunodia.com/destinations/budapest/"', (docs / "destinations/buda/index.html").read_text())


    def test_vanished_pages_redirect_to_closest_page(self):
        with tempfile.TemporaryDirectory() as folder:
            docs, state = Path(folder) / "docs", Path(folder) / "pages.json"
            for page in ("", "de/", "de/depuis/miami/", "de/destinations/"):
                build_site.write(docs / page / "index.html", "<html>page</html>")
            state.write_text(json.dumps(["de/depuis/miami/", "de/depuis/miami/oslo/"]))
            with mock.patch.object(build_site, "DOCS", docs), mock.patch.object(build_site, "GONE_PAGES", ["it/vers/rome/"]):
                moved = build_site.keep_moved_pages(state, "https://eunodia.com/")
                self.assertEqual(moved, ["de/depuis/miami/oslo/", "it/vers/rome/"])
                stub = (docs / "de/depuis/miami/oslo/index.html").read_text()
                self.assertIn('url=https://eunodia.com/de/depuis/miami/"', stub)
                self.assertNotIn("noindex", stub)  # une redirection, pas une page exclue
                self.assertIn('rel="canonical" href="https://eunodia.com/de/depuis/miami/"', stub)
                self.assertIn('url=https://eunodia.com/"', (docs / "it/vers/rome/index.html").read_text())
                build_site.write(docs / "de/depuis/miami/oslo/index.html", "<html>retour</html>")
                self.assertEqual(build_site.keep_moved_pages(state, "https://eunodia.com/"), ["it/vers/rome/"])
            self.assertIn("de/depuis/miami/oslo/", json.loads(state.read_text()))


class HiddenPartnerLinkTests(unittest.TestCase):
    def test_partner_address_is_absent_from_the_code_until_a_visitor_targets_it(self):
        page = '<head></head><a href="https://tp.media/r?p=1&amp;u=https%3A%2F%2Fx.com" target="_blank">a</a><a href="/vols/">b</a>'
        hidden = build_site.hide_partner_links(page)
        self.assertNotIn("tp.media", hidden)
        self.assertIn('href="/vols/"', hidden)
        self.assertIn("e.isTrusted", hidden)
        self.assertIn('href="https://tp.media/r?p=1&amp;u=https%3A%2F%2Fx.com"', revealed(hidden))

    def test_page_without_partner_link_is_unchanged(self):
        page = '<head></head><a href="/vols/">b</a>'
        self.assertEqual(build_site.hide_partner_links(page), page)


class CurrencyTests(unittest.TestCase):
    def page(self, lang):
        return build_site.Page(dict(SITE, root="/", version="1"), lang)

    def test_each_currency_is_rounded_and_written_the_local_way(self):
        rates = {"INR": 100.8933, "JPY": 174.37, "CNY": 7.2691, "KRW": 1447.85, "TRY": 55.4438, "RUB": 90.4654}
        shown = {code: build_site.money(66, code, rate) for code, rate in rates.items()}
        self.assertEqual(shown, {"INR": "₹6,700", "JPY": "¥11,500", "CNY": "¥480", "KRW": "₩96,000", "TRY": "₺3.660", "RUB": "6\u00a0000\u00a0₽"})

    def test_rate_is_written_with_its_currency(self):
        self.assertEqual([build_site.rate_text("KRW", 1447.85, "ko"), build_site.rate_text("CNY", 7.2691, "zh"),
                          build_site.rate_text("TRY", 55.4438, "tr"), build_site.rate_text("RUB", 90.4654, "ru"),
                          build_site.rate_text("INR", 100.8933, "hi")],
                         ["₩1,448", "¥7.27", "₺55,4", "90,5\u00a0₽", "₹101"])

    def test_indian_digit_groups(self):
        self.assertEqual(build_site.money(1234, "INR", 100), "₹1,23,400")
        self.assertEqual(build_site.money(12345, "INR", 100), "₹12,34,500")
        self.assertEqual(build_site.money(5, "INR", 100), "₹500")

    def test_pages_show_their_own_currency_and_the_rest_keeps_euros(self):
        with mock.patch.object(build_site, "RATES", {"INR": 100.0, "JPY": 170.0, "CNY": 7.0, "KRW": 1400.0, "TRY": 50.0, "RUB": 90.0}):
            shown = {lang: self.page(lang).euro(66) for lang in ("hi", "ja", "zh", "ko", "tr", "ru", "en", "fr", "es", "de")}
        self.assertEqual(shown, {"hi": "₹6,600", "ja": "¥11,200", "zh": "¥460", "ko": "₩92,000", "tr": "₺3,300".replace(",", "."),
                                 "ru": "5\u00a0900\u00a0₽", "en": "€66", "fr": "66 €", "es": "66 €", "de": "66 €"})

    def test_english_pages_from_india_show_rupees_only_there(self):
        en = self.page("en")
        self.assertEqual(en.priced("DEL").currency, "INR")
        self.assertEqual(en.priced("LON").euro(66), "€66")
        self.assertEqual(en.euro(66), "€66")  # la page d'origine n'est pas modifiée
        self.assertEqual(self.page("fr").priced("DEL").euro(66), "66 €")

    def test_converted_pages_say_so_and_the_others_do_not(self):
        india = build_site.missing_page(self.page("en").priced("DEL"))
        self.assertIn("converted from euros", india)
        self.assertIn('"cur":"INR"', india)
        self.assertNotIn("converted from euros", build_site.missing_page(self.page("en")))
        for lang, word in (("ja", "換算"), ("zh", "折算"), ("ko", "환산"), ("tr", "çevrilmiştir"), ("ru", "пересчитаны"), ("hi", "बदली")):
            self.assertIn(word, build_site.missing_page(self.page(lang)))
        for lang in ("fr", "es", "de", "it", "pt", "nl", "ar"):
            self.assertEqual(build_site.price_note(self.page(lang)), "")

    def test_search_currency_only_changes_for_rupee_pages(self):
        self.assertEqual(build_site.search_form(self.page("en").priced("BOM")).count('data-currency="INR"'), 1)
        self.assertIn('data-currency="USD"', build_site.search_form(self.page("en")))
        self.assertIn('data-currency="JPY"', build_site.search_form(self.page("ja")))
        self.assertIn('data-currency="USD"', build_site.search_form(self.page("ko")))

    def test_rates_use_each_source_and_fall_back_when_one_is_down(self):
        fallback = {"INR": 100.0, "JPY": 170.0, "CNY": 7.2, "KRW": 1450.0, "TRY": 55.0, "RUB": 90.0}

        def answer(url, timeout=0):
            if "frankfurter" in url:
                return io.BytesIO(json.dumps({"rates": {"INR": 101.5, "JPY": 174.0, "CNY": 7.3, "KRW": 1448.0, "TRY": 5000.0}}).encode())
            return io.BytesIO(json.dumps({"Valute": {"EUR": {"Value": 90.5}}}).encode())

        with mock.patch.object(build_site.urllib.request, "urlopen", side_effect=answer):
            rates = build_site.load_rates(fallback)
        self.assertEqual((rates["INR"], rates["RUB"], rates["TRY"]), (101.5, 90.5, 55.0))  # TRY absurde : le repli reste
        with mock.patch.object(build_site.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertEqual(build_site.load_rates(fallback), fallback)


class ThemeTests(unittest.TestCase):
    def test_every_page_picks_its_theme_from_the_visitors_hour_before_painting(self):
        page = build_site.missing_page(build_site.Page(dict(SITE, root="/", version="1"), "fr"))
        self.assertIn('setAttribute("data-theme",h>=19||h<7?"dark":"light")', page)
        self.assertLess(page.index('data-theme'), page.index('assets/style.css'))  # posé avant la feuille de style : pas de flash

    def test_stylesheet_has_a_dark_theme_and_keeps_the_light_one(self):
        css = (Path(__file__).parent / "docs" / "assets" / "style.css").read_text()
        self.assertIn('html[data-theme="dark"] {', css)
        self.assertIn("--bg: #fff; --fg: #0b0b0b;", css)  # le clair reste le thème par défaut
        self.assertIn("color-scheme: dark", css)


if __name__ == "__main__":
    unittest.main()
