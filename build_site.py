#!/usr/bin/env python3
"""Génère le site statique multilingue d'Eunodia à partir de docs/prices.json."""
import base64
import copy
import hashlib
import html
import json
import math
import re
import shutil
import sys
import tomllib
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime
from statistics import median
from zoneinfo import ZoneInfo
from pathlib import Path

import radar
from site_text import (BAROMETER, BOOKING_LOCALES, CONTINENTS, DATA_LANGS, DATE_MONTHS, DAY_FORMAT, MONTH_FORMAT, YEAR_FORMAT, FULL_LANGS, LANG_NAMES, LANGS, LOCALES, MONTHS, NEAR_TITLES, NEWS_DONE, REGIONS,
                       RTL_LANGS, SCRIPT_TEXT, SHORT_MONTHS, TEXT)

ROOT = Path(__file__).parent
DOCS = ROOT / "docs"
SOON_DAYS = 45
AHEAD_DAYS = 150
BUDGETS = (100, 200, 500)
MIN_COLLECTION_CITIES = 3
COLLECTION_ROWS = 40
ROUTES_PER_ORIGIN = 40           # pages de route créées par ville de départ
POPULAR_ORIGINS = 10             # une destination doit être desservie depuis autant de villes
ALWAYS_LISTED = {"YQB"}          # destinations affichées même desservies depuis moins de villes
MAX_ROUTE_PRICE = 3000           # écarte les prix aberrants
HUB_ROWS = 60
DEFAULT_ORIGIN = {"fr": "PAR", "en": "LON", "es": "MAD", "de": "BER", "it": "ROM", "pt": "LIS", "nl": "AMS", "tr": "IST", "ar": "RUH", "zh": "HKG", "ko": "SEL", "hi": "DEL", "ru": "MOW", "ja": "TYO"}
BACKUP_ORIGIN = {"ar": "DXB", "hi": "BOM", "ru": "IST", "ja": "OSA"}
ROOT_LANG = "fr"  # langue servie à la racine du site ; les autres vivent sous /<langue>/
INDIA_ORIGINS = {"DEL", "BOM", "BLR", "MAA", "CCU", "HYD"}  # villes de départ dont les pages anglaises affichent des roupies
# monnaie d'affichage : (symbole, symbole après le nombre, séparateur de milliers, arrondi). Les relevés restent en euros.
CURRENCIES = {"INR": ("₹", False, ",", 100), "JPY": ("¥", False, ",", 100), "CNY": ("¥", False, ",", 10),
              "KRW": ("₩", False, ",", 1000), "TRY": ("₺", False, ".", 10), "RUB": ("₽", True, "\u00a0", 100)}
LANG_CURRENCY = {"hi": "INR", "ja": "JPY", "zh": "CNY", "ko": "KRW", "tr": "TRY", "ru": "RUB"}
RATES = {"INR": 100.0, "JPY": 170.0, "CNY": 7.2, "KRW": 1450.0, "TRY": 55.0, "RUB": 90.0}  # unités par euro ; repli, main() met les taux du jour
RATE_NOTE = {  # {rate} : le taux déjà écrit avec sa monnaie
    "en": "Prices are converted from euros at about {rate} per €1, so they are approximate. The seller shows the final price.",
    "hi": "कीमतें यूरो से लगभग {rate} प्रति €1 की दर पर बदली गई हैं, इसलिए अनुमानित हैं। अंतिम कीमत विक्रेता की साइट पर दिखती है।",
    "ja": "価格はユーロを1€＝約{rate}で換算した目安です。最終的な価格は販売元のサイトに表示されます。",
    "zh": "价格按约 1 € = {rate} 由欧元折算，仅供参考。最终价格以卖家网站显示为准。",
    "ko": "가격은 유로를 약 1€ = {rate}로 환산한 예상 금액입니다. 최종 가격은 판매처 사이트에 표시됩니다.",
    "tr": "Fiyatlar euro üzerinden yaklaşık 1 € = {rate} kuruyla çevrilmiştir, bu yüzden yaklaşıktır. Kesin fiyatı satıcının sitesi gösterir.",
    "ru": "Цены пересчитаны из евро по курсу примерно 1 € = {rate}, поэтому они приблизительные. Окончательную цену показывает сайт продавца.",
}
# thème selon l'heure du visiteur : sombre de 19 h à 7 h, clair le reste du temps (posé avant l'affichage, sans flash)
DARK_FROM, DARK_UNTIL = 19, 7
THEME_SCRIPT = ('<script>(function(){try{var h=new Date().getHours();document.documentElement.setAttribute("data-theme",'
                f'h>={DARK_FROM}||h<{DARK_UNTIL}?"dark":"light")}}catch(e){{}}}})()</script>')
PARTNER_LANGS = ("fr", "en", "es", "de", "it", "pt")
SOUTH_AMERICA = {"AR", "BO", "BR", "CL", "CO", "EC", "GF", "GY", "PE", "PY", "SR", "UY", "VE"}
LOGO = (
    '<svg class="mark" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="13.8" fill="none" stroke="currentColor" stroke-width="2"/>'
    '<path d="M9.5 17.5a6.5 6.5 0 0 1 13 0z" fill="currentColor"/><rect x="6.2" y="18.8" width="19.6" height="1.6" rx=".8" fill="currentColor"/>'
    '<rect x="9.5" y="22" width="13" height="1.4" rx=".7" fill="currentColor"/></svg>'
)
e = html.escape


# lettres sans décomposition Unicode : sans cette table elles disparaissaient (« Łódź » donnait « odz », « Đà Nẵng » « a-nang »)
PLAIN_LETTERS = str.maketrans({"Đ": "D", "đ": "d", "Ł": "L", "ł": "l", "Ø": "O", "ø": "o", "Ð": "D", "ð": "d", "Þ": "Th", "þ": "th",
                               "ß": "ss", "Æ": "Ae", "æ": "ae", "Œ": "Oe", "œ": "oe", "ı": "i", "Ə": "E", "ə": "e"})
WORLD_RENAMES = {}  # ancienne adresse de ville -> nouvelle (pages /depuis/ et /vers/), pour rediriger les anciennes pages
DEST_RENAMES = {}   # idem pour les pages /destinations/
SLUG_MEMORY = None  # fichier qui garde l'adresse de chaque ville d'un passage à l'autre (défini par main)


def slug(text, legacy=False):
    """legacy=True : l'ancien calcul, gardé seulement pour retrouver les anciennes adresses et les rediriger."""
    if not legacy:
        text = text.translate(PLAIN_LETTERS)
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def unique_slugs(pairs, legacy=False, kept=None):
    """Une adresse unique par code, dans l'ordre donné : le premier servi garde le nom simple.
    kept : adresses déjà attribuées, reprises telles quelles tant qu'elles correspondent encore au nom."""
    bases = {code: slug(name, legacy) or code.lower() for code, name in pairs}
    slugs = {code: value for code, value in (kept or {}).items() if code in bases and value in (bases[code], f"{bases[code]}-{code.lower()}")}
    used = set(slugs.values())
    for code, _ in pairs:
        if code not in slugs:
            slugs[code] = bases[code] if bases[code] not in used else f"{bases[code]}-{code.lower()}"
            used.add(slugs[code])
    return slugs


def money(euros, code, rate):
    """Prix dans la monnaie d'affichage, arrondi (c'est une conversion) : « ₹1,23,400 », « ¥11,500 », « 6 000 ₽ »."""
    symbol, after, separator, step = CURRENCIES[code]
    digits = str(int(round(euros * rate / step)) * step)
    if code == "INR" and len(digits) > 3:  # groupes indiens : 1,23,400
        head, tail, groups = digits[:-3], digits[-3:], []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        digits = separator.join(([head] if head else []) + groups + [tail])
    elif len(digits) > 3:
        digits = f"{int(digits):,}".replace(",", separator)
    return f"{digits}\u00a0{symbol}" if after else f"{symbol}{digits}"


def rate_text(code, rate, lang):
    symbol, after, separator, _ = CURRENCIES[code]
    number = f"{round(rate):,}".replace(",", separator) if rate >= 100 else f"{rate:.1f}" if rate >= 10 else f"{rate:.2f}"
    if lang in ("tr", "ru"):
        number = number.replace(".", ",")
    return f"{number}\u00a0{symbol}" if after else f"{symbol}{number}"


def load_rates(fallback):
    """Taux du jour (unités par euro) : Banque centrale européenne via Frankfurter, et Banque de Russie pour le rouble
    (la BCE ne le publie plus). Le taux de repli reste en place si un service ne répond pas ou donne une valeur absurde."""
    rates = dict(fallback)

    def fetch(url, pick, codes):
        try:
            with urllib.request.urlopen(url, timeout=10) as answer:
                data = json.load(answer)
            for code in codes:
                value = float(pick(data, code))
                if fallback[code] / 2 < value < fallback[code] * 2:
                    rates[code] = value
        except Exception as error:  # le site se construit quand même
            print(f"Taux indisponibles ({url}), repli : {error}", file=sys.stderr)

    fetch("https://api.frankfurter.dev/v1/latest?base=EUR&symbols=INR,JPY,CNY,KRW,TRY", lambda d, c: d["rates"][c], ("INR", "JPY", "CNY", "KRW", "TRY"))
    fetch("https://www.cbr-xml-daily.ru/daily_json.js", lambda d, c: d["Valute"]["EUR"]["Value"], ("RUB",))
    return rates


def price_note(p):
    """Phrase de bas de page des pages converties : les relevés sont en euros, le prix final est celui du vendeur."""
    if p.currency == "EUR" or p.lang not in RATE_NOTE:
        return ""
    return f"<p>{e(RATE_NOTE[p.lang].format(rate=rate_text(p.currency, p.rate, p.lang)))}</p>"


class Page:
    """Contexte d'une langue : textes, adresses et mise en forme."""

    def __init__(self, site, lang, names=None):
        self.site, self.lang, self.names = site, lang, names or {}
        self.cases = {}  # formes déclinées des villes (russe), par code
        self.base = site["root"]
        self.root = self.base if lang == ROOT_LANG else f"{self.base}{lang}/"
        self.folder = DOCS if lang == ROOT_LANG else DOCS / lang
        self.prefix = "" if lang == ROOT_LANG else f"{lang}/"
        self.zones = {}
        self.countries = {}
        self.geo = {}
        self.currency = LANG_CURRENCY.get(lang, "EUR")  # devise d'affichage : les relevés restent en euros

    @property
    def rate(self):
        return RATES.get(self.currency, 1.0)

    def priced(self, origin_code):
        """Pages anglaises au départ d'une ville indienne : prix en roupies. Les autres pages gardent l'euro."""
        if self.lang == "en" and origin_code in INDIA_ORIGINS:
            local = copy.copy(self)
            local.currency = "INR"
            return local
        return self

    def search_currency(self):
        return "INR" if self.currency == "INR" else WHITE_LABEL_CURRENCY.get(self.lang, "eur").upper()

    def t(self, key, **values):
        if key == "days" and values.get("count") == 1:
            key = "day_one"
        return TEXT[self.lang][key].format(**values) if values else TEXT[self.lang][key]

    def euro(self, value):
        if self.currency != "EUR":
            return money(value, self.currency, self.rate)
        number = f"{value:,.0f}"
        if self.lang in ("en", "ja"):
            return f"€{number}"
        return number.replace(",", " ") + " €"

    def day(self, iso, year=True):
        value = date.fromisoformat(iso)
        month = SHORT_MONTHS[self.lang][value.month - 1]
        label = DAY_FORMAT.get(self.lang, "{day} {month}").format(day=value.day, month=month)
        return YEAR_FORMAT.get(self.lang, "{date} {year}").format(date=label, year=value.year) if year else label

    def month(self, key):
        year, month = key.split("-")
        return MONTH_FORMAT.get(self.lang, "{month} {year}").format(month=MONTHS[self.lang][int(month) - 1], year=year)

    def city(self, code, fallback):
        return self.names.get(code, fallback)

    def from_city(self, code, name):
        """« из Москвы » : forme déclinée de la source si elle correspond au nom affiché, sinon une tournure sans déclinaison."""
        forms = self.cases.get(code) or {}
        return f"из {forms['ro']}" if forms.get("ro") and forms.get("su") == name else f"из города {name}"

    def to_city(self, code, name):
        """« в Москву » : même principe que from_city."""
        forms = self.cases.get(code) or {}
        return forms["vi"] if forms.get("vi") and forms.get("su") == name else f"— {name}"

    def region(self, name):
        return REGIONS.get(self.lang, {}).get(name, name)

    def stops(self, offer):
        count = offer.get("stops")
        if count is None:
            return self.t("stops_unknown")
        if count == 0:
            return self.t("direct")
        return self.t("stop" if count == 1 else "stops", count=count)


def nights(offer):
    return (date.fromisoformat(offer["back"]) - date.fromisoformat(offer["depart"])).days


def photo_exists(code):
    return (DOCS / "assets" / "photos" / f"{code}.jpg").exists()


def cover_code(p, code):
    """La photo de la ville, sinon celle d'une autre ville du même pays."""
    if photo_exists(code):
        return code
    cities = p.countries.get("cities", {})
    country = cities.get(code)
    return next((other for other, place in sorted(cities.items()) if place == country and photo_exists(other)), "") if country else ""


def photo_set(p, code, sizes):
    """Sert la version 4K aux grands écrans, et la version légère aux autres."""
    light = f"{p.base}assets/photos/{code}.jpg"
    if not (DOCS / "assets" / "photos" / f"{code}-4k.jpg").exists():
        if (DOCS / "assets" / "photos" / f"{code}-m.jpg").exists():
            return f'src="{light}" srcset="{p.base}assets/photos/{code}-m.jpg 640w, {light} 1600w" sizes="{sizes}" decoding="async"'
        return f'src="{light}"'
    small = f"{p.base}assets/photos/{code}-m.jpg"
    return f'src="{light}" srcset="{small} 828w, {light} 1280w, {p.base}assets/photos/{code}-4k.jpg 3840w" sizes="{sizes}" decoding="async"'


def load_credits():
    path = DOCS / "assets" / "photos" / "credits.json"
    return json.loads(path.read_text()) if path.exists() else {}


def destinations(offers, names=None):
    """Regroupe les vols par ville, chaque ville avec une adresse unique.
    names : noms corrigés des villes ; l'adresse suit le nom affiché (« budapest », plus « buda »)."""
    cities = {}
    for offer in offers:
        cities.setdefault(offer["code"], {"city": offer["city"], "code": offer["code"], "offers": []})
        cities[offer["code"]]["offers"].append(offer)
    old = unique_slugs([(code, city["city"]) for code, city in cities.items()], legacy=True)
    new = unique_slugs([(code, (names or {}).get(code) or city["city"]) for code, city in cities.items()])
    DEST_RENAMES.clear()
    DEST_RENAMES.update({old[code]: new[code] for code in cities if old[code] != new[code]})
    for city in cities.values():
        city["slug"] = new[city["code"]]
        city["offers"].sort(key=lambda o: o["price"])
        city["best"] = city["offers"][0]
        city["region"] = city["best"]["region"]
    return sorted(cities.values(), key=lambda c: c["best"]["price"])


PAGE_TOP = re.compile(
    r'<section class="page wrap(?P<narrow> narrow)?">\s*(?P<crumb><p class="crumb">.*?</p>)?\s*<h1>(?P<title>.*?)</h1>\s*'
    r'(?P<cover><figure class="cover">.*?</figure>)?\s*(?P<lead><p class="lead">.*?</p>)?\s*'
    r'(?P<cta><p><a class="go".*?</a></p>)?', re.S)


WORLD_PHOTO = "DEST"
WORLD_CREDIT = {"city": "Shanghai", "artist": "鱼 鱼 (@lz233)", "license": "Licence Unsplash",
                "license_url": "https://unsplash.com/license",
                "source": "https://unsplash.com/photos/9CFR4gROdcs"}
INFO_PHOTO = "INFO"  # en-tête de la page « Comment ça marche »
INFO_CREDIT = {"city": "Chongqing", "artist": "Shi Sheng (@shisheng)", "license": "Licence Unsplash",
               "license_url": "https://unsplash.com/license",
               "source": "https://unsplash.com/photos/O-CCrjKQ6TA"}


def page_hero(p, path, body, photo=None):
    """Donne aux pages intérieures un en-tête photo : celle de la ville, ou aucune si elle manque."""
    top = PAGE_TOP.search(body)
    photos = sorted(code for code in load_credits() if photo_exists(code))
    if not top:
        return body
    own = re.search(r"assets/photos/([A-Z]{3})\.jpg", top["cover"] or "")
    if photo is None and path == "destinations/" and photo_exists(WORLD_PHOTO):
        photo = WORLD_PHOTO  # vue de Shanghai la nuit, propre à cette page
    if photo is None:
        city_page = path.startswith(("vers/", "destinations/")) and path != "destinations/"
        photo = own[1] if own else "" if city_page else photos[sum(path.encode()) % len(photos)] if photos else ""
    image = f'<img class="hero-img" {photo_set(p, photo, "100vw").replace("async", "sync")} fetchpriority="high" alt="">' if photo else ""
    videos = f' data-videos="{p.base}assets/video/" data-names="{CUSTOM_VIDEOS}"' if path == CUSTOM_PATH else ""
    hero = (f'<section class="page-hero"{videos}>{image}'
            f'<div class="page-hero-in wrap">{top["crumb"] or ""}<h1>{top["title"]}</h1>{top["lead"] or ""}{top["cta"] or ""}</div></section>'
            f'<section class="page wrap{top["narrow"] or ""}">')
    return body[:top.start()] + hero + body[top.end():]


def schema_tag(data):
    return f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False).replace("</", "<\\/")}</script>'


def breadcrumbs(p, items):
    """Fil d'Ariane lisible par Google."""
    base = p.site["url"] + p.prefix
    return schema_tag({
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [{"@type": "ListItem", "position": n, "name": name, "item": base + path}
                            for n, (name, path) in enumerate(items, 1)],
    })


SOCIAL_ICONS = {
    "instagram": '<rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.3" cy="6.7" r=".6" fill="currentColor"/>',
    "tiktok": '<path d="M14 3v11.5a3.5 3.5 0 1 1-3.5-3.5M14 3c.4 2.6 2.2 4.4 5 4.6"/>',
}


def social_profiles(site):
    """Comptes Instagram et TikTok renseignés dans config.toml : (nom, adresse, icône)."""
    rows = []
    if site.get("instagram"):
        rows.append(("Instagram", f"https://www.instagram.com/{site['instagram']}/", "instagram"))
    if site.get("tiktok"):
        rows.append(("TikTok", f"https://www.tiktok.com/@{site['tiktok']}", "tiktok"))
    return rows


def social_links(site):
    links = "".join(
        f'<a href="{e(url)}" rel="me noopener" target="_blank" aria-label="{name}">'
        f'<svg viewBox="0 0 24 24" aria-hidden="true">{SOCIAL_ICONS[icon]}</svg></a>'
        for name, url, icon in social_profiles(site))
    return f'<p class="foot-social">{links}</p>' if links else ""


def site_schema(p):
    url = p.site["url"]
    return schema_tag([
        {"@context": "https://schema.org", "@type": "WebSite", "name": p.site["name"], "url": url, "inLanguage": LOCALES[p.lang]},
        {"@context": "https://schema.org", "@type": "Organization", "name": p.site["name"], "url": url,
         "logo": f"{url}assets/icon-512.png", "email": "contact@eunodia.com", "sameAs": [u for _, u, _ in social_profiles(p.site)]},
    ])


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def time_difference(a, b, day):
    """Écart en heures entre deux villes à une date donnée, ou None si un fuseau manque."""
    moment = datetime.fromisoformat(f"{day}T12:00:00")
    try:
        first = moment.replace(tzinfo=ZoneInfo(a[2])).utcoffset()
        second = moment.replace(tzinfo=ZoneInfo(b[2])).utcoffset()
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return (second - first).total_seconds() / 3600


def page_langs(path):
    """Les pages de route et la réservation test n'existent que dans les langues principales."""
    if path.startswith("voyage-sur-mesure"):
        return ("fr",)
    return FULL_LANGS if path.startswith("test-reservation") or re.fullmatch(r"depuis/[^/]+/[^/]+/", path) else LANGS


# Vérification du site par Impact (programme d'affiliation Omio) : seulement sur la page d'accueil.
IMPACT_SCRIPT = """<script type="text/javascript">(function(i,m,p,a,c,t){c.ire_o=p;c[p]=c[p]||function(){(c[p].a=c[p].a||[]).push(arguments)};t=a.createElement(m);var z=a.getElementsByTagName(m)[0];t.async=1;t.src=i;z.parentNode.insertBefore(t,z)})('https://utt.impactcdn.com/P-A8164987-c216-40f7-a20e-12ac200872c71.js','script','impactStat',document,window);impactStat('transformLinks');impactStat('trackImpression');</script>"""


# Liens partenaires cachés aux robots : l'adresse n'est écrite dans la page qu'au moment où une vraie personne
# vise le lien (survol, doigt, clavier, clic). Un robot qui lit seulement le code ne trouve rien à ouvrir.
PARTNER_HREF = re.compile(r'href="(https://tp\.media/r\?[^"]*)"')
REVEAL_SCRIPT = ("<script>(function(){function r(e){var a=e.isTrusted&&e.target.closest&&e.target.closest('a[data-go]');"
                 "if(a)a.href=atob(a.getAttribute('data-go'))}"
                 "['pointerover','pointerdown','touchstart','focusin','contextmenu','click'].forEach(function(t){"
                 "document.addEventListener(t,r,{capture:true,passive:true})})})();</script>")


def hide_partner_links(page):
    def hidden(match):
        url = urllib.parse.quote(html.unescape(match.group(1)), safe=":/?&=%#+,;@!$'()*-._~")
        return f'href="#" data-go="{base64.b64encode(url.encode()).decode()}"'
    page, count = PARTNER_HREF.subn(hidden, page)
    return page.replace("</head>", REVEAL_SCRIPT + "\n</head>", 1) if count else page


def layout(p, title, description, path, body, noindex=False, extra="", photo=None):
    return hide_partner_links(raw_layout(p, title, description, path, body, noindex, extra, photo))


def raw_layout(p, title, description, path, body, noindex=False, extra="", photo=None):
    site, base, root = p.site, p.base, p.root
    body = page_hero(p, path, body, photo)
    name = e(site["name"])
    missing = path == "404.html"  # la page d'erreur n'existe qu'à la racine : ses liens de langue vont vers les accueils
    links = "" if missing else "".join(
        f'<link rel="alternate" hreflang="{lang}" href="{e(site["url"] + ("" if lang == ROOT_LANG else lang + "/") + path)}">'
        for lang in page_langs(path)
    ) + (f'<link rel="alternate" hreflang="x-default" href="{e(site["url"] + path)}">' if ROOT_LANG in page_langs(path) else "")
    flights_nav = f'<a href="{root}vols/">{p.t("nav_flights")}</a>'
    custom = p.lang == "fr"
    first_nav = f'<a class="nav-cta" href="{root}{CUSTOM_PATH}">Voyage sur mesure</a>' if custom else flights_nav
    late_nav = flights_nav + "\n    " if custom else ""
    switch = "".join(
        f'<a href="{base}{"" if lang == ROOT_LANG else lang + "/"}{"" if missing else path}" lang="{lang}" hreflang="{lang}"'
        f'{" aria-current=\"true\"" if lang == p.lang else ""} title="{LANG_NAMES[lang]}">{LANG_NAMES[lang]}</a>'
        for lang in page_langs(path)
    )
    shared = {key: TEXT[p.lang][key] for key in ("see", "check", "direct", "stop", "stops", "stops_unknown", "days", "day_one")}
    script = json.dumps(
        {"lang": p.lang, "locale": LOCALES[p.lang], "root": root, "base": base, "t": {**SCRIPT_TEXT[p.lang], **shared},
         "from_label": p.t("search_from"), "to_label": p.t("search_to"), "out_label": p.t("search_out"), "search_place": p.t("search_place"),
         "from_name": p.city("PAR", "Paris"), "to_name": p.city("NYC", "New York"), "cur": p.currency, "rate": p.rate,
         "photos": sorted(code for code in load_credits() if photo_exists(code))},
        ensure_ascii=False, separators=(",", ":"),
    ).replace("</", "<\\/")
    detect = ""
    if p.lang == ROOT_LANG and not noindex:  # redirige selon la langue du navigateur, sauf pour les robots et si le visiteur a déjà choisi
        others = [lang for lang in page_langs(path) if lang != ROOT_LANG]
        detect = ("<script>(function(){try{var L=" + json.dumps(others) + ",u=navigator.userAgent||'';"
                  "if(/bot|crawl|spider|slurp|bing|google|facebookexternalhit|preview/i.test(u))return;"
                  "var c=localStorage.getItem('eunodia-lang'),t=null;"
                  "if(c){t=L.indexOf(c)>=0?c:null}else{var n=navigator.languages||[navigator.language||''],f=0;"
                  "for(var i=0;i<n.length&&!t&&!f;i++){var k=String(n[i]).toLowerCase().split('-')[0];"
                  "if(k==='" + ROOT_LANG + "')f=1;else if(L.indexOf(k)>=0)t=k}"
                  "if(!t&&!f&&n.length&&n[0]&&L.indexOf('en')>=0)t='en'}"
                  "if(t)location.replace('" + base + "'+t+'/" + path + "'+location.search+location.hash)}catch(e){}})()</script>")
    version = site["version"]
    analytics = ""
    if site.get("analytics_token"):
        beacon = e(json.dumps({"token": site["analytics_token"]}))
        analytics = f'<script defer src="https://static.cloudflareinsights.com/beacon.min.js" data-cf-beacon="{beacon}"></script>'
    if site.get("visit_api"):  # détection discrète des robots : un signal à l'ouverture, un autre au premier vrai geste ; rien d'affiché
        analytics += ("<script>(function(){try{var A=" + json.dumps(site["visit_api"].rstrip("/") + "/v") + ",n=navigator,t0=Date.now(),h=0,"
                      "id=Math.random().toString(36).slice(2,10)+t0.toString(36),E=['pointermove','pointerdown','touchstart','wheel','keydown'];"
                      "function s(o){o.id=id;try{n.sendBeacon(A,JSON.stringify(o))}catch(e){}}"
                      "var r='';try{r=document.referrer?new URL(document.referrer).hostname:''}catch(e){}"
                      "s({e:'load',p:location.pathname,l:document.documentElement.lang,wd:n.webdriver?1:0,sw:screen.width,sh:screen.height,"
                      "t:('ontouchstart' in window)?1:0,tz:(Intl.DateTimeFormat().resolvedOptions().timeZone||''),r:r});"
                      "function g(v){if(h||!v.isTrusted)return;h=1;s({e:'human',g:v.type,ms:Date.now()-t0});"
                      "E.forEach(function(k){removeEventListener(k,g,true)})}"
                      "E.forEach(function(k){addEventListener(k,g,{capture:true,passive:true})});"
                      "addEventListener('pagehide',function(){s({e:'leave',ms:Date.now()-t0})})}catch(e){}})()</script>")
    return f"""<!doctype html>
<html lang="{p.lang}"{' dir="rtl"' if p.lang in RTL_LANGS else ''}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">{BAIDU_HEAD if p.lang == "zh" else ""}
<link rel="canonical" href="{e(site['url'] + p.prefix + path)}">
{links}
{detect}
{'<meta name="robots" content="noindex, nofollow">' if noindex else ''}
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(description)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="eunodia">
<meta property="og:url" content="{e(site['url'] + p.prefix + path)}">
<meta property="og:image" content="{e(site['url'])}assets/og-eunodia.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="eunodia">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{e(site['url'])}assets/og-eunodia.png">
<meta name="theme-color" content="#0b0b0b">
{THEME_SCRIPT}
<link rel="icon" href="{base}assets/icon.svg?v=3" type="image/svg+xml">
<link rel="apple-touch-icon" href="{base}assets/icon-180.png">
<link rel="manifest" href="{base}manifest.webmanifest">
<link rel="preload" href="{base}assets/clash-600.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="{base}assets/geist.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{base}assets/style.css?v={version}">
<script>window.RF={script}</script>
<script src="{base}assets/app.js?v={version}" defer></script>
{extra}
{analytics}
{IMPACT_SCRIPT if p.lang == 'fr' and path == '' else ''}
</head>
<body>
<header class="nav">
  <a class="logo" href="{root}" aria-label="{name}">{LOGO}{name}</a>
  <nav aria-label="Menu" id="menu">
    {first_nav}
    <a href="{root}depuis/">{p.t('nav_world')}</a>
    <a href="{root}destinations/">{p.t('nav_places')}</a>
    <a href="{root}vols-pas-chers/">{p.t('nav_deals')}</a>
    {late_nav}<a href="{root}a-propos/">{p.t('nav_info')}</a>
  </nav>
  <details class="langs"><summary aria-label="Langue">{p.lang.upper()}</summary><div class="langs-list">{switch}</div></details>
  <button class="menu-btn" id="menu-btn" type="button" aria-expanded="false" aria-controls="menu" aria-label="{p.t('menu')}"><span></span><span></span><span></span></button>
</header>
<main>
{body}
</main>
<footer class="foot">
  <div class="wrap foot-in">
    <div><p class="foot-brand">{LOGO}{name}</p>{social_links(p.site)}</div>
    <div>
      <p>{p.t('foot_1')}</p>
      <p>{p.t('foot_2', name=name)}</p>
      {price_note(p)}
    </div>
    <p class="foot-links"><a href="{root}depuis/">{p.t('nav_world')}</a><a href="{root}vols/">{p.t('nav_flights')}</a><a href="{root}vols-pas-chers/">{p.t('nav_deals')}</a><a href="{root}barometre/">{e(BAROMETER[p.lang][0])}</a><a href="{root}destinations/">{p.t('nav_places')}</a><a href="{root}a-propos/">{p.t('nav_info')}</a><a href="{root}credits/">{p.t('credits')}</a><a href="{root}{LEGAL_PATH}">{e(legal_text(p.lang)["nav"])}</a><a href="mailto:contact@eunodia.com">contact@eunodia.com</a></p>
  </div>
</footer>
</body>
</html>
"""


def flight_row(p, offer, city):
    page = f'{p.root}destinations/{city["slug"]}/'
    name = e(p.city(offer["code"], offer["city"]))
    label = e(p.t("see_flight", city=p.city(offer["code"], offer["city"]), to_city=p.to_city(offer["code"], p.city(offer["code"], offer["city"]))))
    return f"""<li class="row">
  <div class="row-info">
    <h3><a href="{page}">{name}</a></h3>
    <p>{e(p.day(offer['depart'], False))} → {e(p.day(offer['back']))} · {e(p.t('days', count=nights(offer)))} · {e(p.stops(offer))}</p>
  </div>
  <p class="row-price">{p.euro(offer['price'])}</p>
  <a class="go" href="{page}?mois={offer['depart'][:7]}" aria-label="{label}">{p.t('see')}</a>
</li>"""


def photo_credit(p, credit):
    license_name = e(credit["license"])
    if credit.get("license_url"):
        license_url = credit["license_url"].replace("http://creativecommons.org", "https://creativecommons.org")
        license_name = f'<a href="{e(license_url)}" rel="noopener">{license_name}</a>'
    return f'{p.t("photo")} : <a href="{e(credit["source"])}" rel="noopener">{e(credit["artist"])}</a>, {license_name}, {p.t("resized")}'


def photo_card(p, city, big=False):
    name = e(p.city(city["code"], city["city"]))
    return f"""<a class="card{' big' if big else ''}" href="{p.root}destinations/{city['slug']}/">
  <img {photo_set(p, city['code'], '(max-width: 980px) 100vw, 66vw' if big else '(max-width: 980px) 50vw, 33vw')} alt="{name}" loading="lazy">
  <span class="card-label"><strong>{name}</strong><span>{p.t('from_price', price=p.euro(city['best']['price']))}</span></span>
</a>"""


def newsletter_url(p):
    """Formulaire Brevo de la langue du visiteur. Les langues sans formulaire propre vont vers l'anglais, le français garde le formulaire d'origine."""
    urls = p.site.get("newsletter_urls") or {}
    if p.lang in urls:
        return urls[p.lang]
    if p.lang != ROOT_LANG and "en" in urls:
        return urls["en"]
    return p.site.get("newsletter_url")


def newsletter_block(p):
    url = newsletter_url(p)
    if not url:
        return ""
    return f"""<section class="news"><div class="wrap news-in">
  <div><h2>{p.t('news_title')}</h2><p>{p.t('news_lead')}</p></div>
  <form id="newsletter" action="{e(url)}" method="post" target="_blank">
    <label class="sr" for="news-email">{p.t('news_email')}</label>
    <div class="news-row"><input id="news-email" name="EMAIL" type="email" placeholder="{e(p.t('news_email'))}" autocomplete="email" required><button type="submit">{p.t('news_go')}</button></div>
    <label class="news-consent"><input id="news-consent" type="checkbox" required> <span>{p.t('news_consent')}</span></label>
    <input class="sr" name="email_address_check" type="text" tabindex="-1" autocomplete="off" aria-hidden="true">
    <input type="hidden" name="locale" value="{p.lang}">
    <input type="hidden" name="html_type" value="simple">
    <p class="news-done" id="news-done" role="status" hidden></p>
  </form>
</div></section>"""


def search_form(p):
    currency = p.search_currency()
    return f"""<form class="search" id="search" data-target="https://www.aviasales.com/search/" data-results="{p.root}{RESULTS_PATH}" data-currency="{currency}" autocomplete="off">
  <div class="field grow"><label for="from">{p.t('search_from')}</label><input id="from" placeholder="{p.t('search_place')}" required>
    <ul class="suggest" hidden></ul></div>
  <div class="field grow"><label for="to">{p.t('search_to')}</label><input id="to" placeholder="{e(p.t('search_place'))}" required>
    <ul class="suggest" hidden></ul></div>
  <div class="field"><label for="out">{p.t('search_out')}</label><input id="out" type="date" required></div>
  <div class="field"><label for="back">{p.t('search_back')}</label><input id="back" type="date"></div>
  <div class="field small"><label for="pax">{p.t('search_pax')}</label><select id="pax"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>6</option></select></div>
  <button class="search-go" type="submit">{p.t('search_go')}</button>
  <p class="form-error" id="search-error" role="alert" hidden></p>
</form>"""


HOTEL_KEYS = ("flights", "hotels", "city", "place", "in", "out", "guests", "go", "pick", "note")
HOTEL_WORDS = {
    "fr": ("Vols", "Hôtels", "Ville", "Lisbonne, Tokyo, Marrakech…", "Arrivée", "Départ", "Voyageurs", "Chercher",
           "Choisis une ville dans la liste.", "Tu réserves sur Klook, au prix affiché. Plus de villes arrivent bientôt."),
    "en": ("Flights", "Hotels", "City", "Lisbon, Tokyo, Marrakech…", "Check-in", "Check-out", "Guests", "Search",
           "Pick a city from the list.", "You book on Klook, at the price shown. More cities coming soon."),
    "es": ("Vuelos", "Hoteles", "Ciudad", "Lisboa, Tokio, Marrakech…", "Llegada", "Salida", "Viajeros", "Buscar",
           "Elige una ciudad de la lista.", "Reservas en Klook, al precio indicado. Pronto habrá más ciudades."),
    "pt": ("Voos", "Hotéis", "Cidade", "Lisboa, Tóquio, Marraquexe…", "Check-in", "Check-out", "Viajantes", "Pesquisar",
           "Escolhe uma cidade da lista.", "Reservas na Klook, ao preço indicado. Mais cidades em breve."),
    "it": ("Voli", "Hotel", "Città", "Lisbona, Tokyo, Marrakech…", "Arrivo", "Partenza", "Viaggiatori", "Cerca",
           "Scegli una città dall'elenco.", "Prenoti su Klook, al prezzo indicato. Presto altre città."),
    "de": ("Flüge", "Hotels", "Stadt", "Lissabon, Tokio, Marrakesch…", "Anreise", "Abreise", "Reisende", "Suchen",
           "Wähle eine Stadt aus der Liste.", "Du buchst bei Klook zum angezeigten Preis. Weitere Städte folgen bald."),
    "nl": ("Vluchten", "Hotels", "Stad", "Lissabon, Tokio, Marrakesh…", "Inchecken", "Uitchecken", "Reizigers", "Zoeken",
           "Kies een stad uit de lijst.", "Je boekt bij Klook, tegen de getoonde prijs. Binnenkort meer steden."),
    "tr": ("Uçuşlar", "Oteller", "Şehir", "Lizbon, Tokyo, Marakeş…", "Giriş", "Çıkış", "Misafir", "Ara",
           "Listeden bir şehir seç.", "Klook'ta gösterilen fiyattan rezervasyon yaparsın. Yakında daha fazla şehir."),
    "ar": ("رحلات", "فنادق", "المدينة", "لشبونة، طوكيو، مراكش…", "الوصول", "المغادرة", "المسافرون", "بحث",
           "اختر مدينة من القائمة.", "تحجز على Klook بالسعر المعروض. المزيد من المدن قريبًا."),
    "zh": ("机票", "酒店", "城市", "里斯本、东京、马拉喀什…", "入住", "退房", "人数", "搜索",
           "请从列表中选择城市。", "在 Klook 按显示价格预订。更多城市即将上线。"),
    "ko": ("항공권", "호텔", "도시", "리스본, 도쿄, 마라케시…", "체크인", "체크아웃", "인원", "검색",
           "목록에서 도시를 선택하세요.", "Klook에서 표시된 가격으로 예약합니다. 곧 더 많은 도시가 추가됩니다."),
    "hi": ("उड़ानें", "होटल", "शहर", "लिस्बन, टोक्यो, माराकेश…", "चेक-इन", "चेक-आउट", "मेहमान", "खोजें",
           "सूची से कोई शहर चुनें।", "आप Klook पर दिखाई गई कीमत पर बुक करते हैं। जल्द और शहर जुड़ेंगे।"),
    "ru": ("Авиабилеты", "Отели", "Город", "Лиссабон, Токио, Марракеш…", "Заезд", "Выезд", "Гости", "Найти",
           "Выберите город из списка.", "Бронирование на Klook по указанной цене. Скоро добавим больше городов."),
    "ja": ("航空券", "ホテル", "都市", "リスボン、東京、マラケシュ…", "チェックイン", "チェックアウト", "人数", "検索",
           "リストから都市を選んでください。", "Klookで表示価格のまま予約できます。対応都市は順次追加予定です。"),
}
KLOOK_LANG = {"fr": "fr", "en": "en-US", "es": "es", "de": "de", "it": "it", "pt": "pt-BR", "nl": "nl", "ko": "ko", "zh": "zh-CN", "ja": "ja"}


def klook_cities():
    path = ROOT / "klook_cities.json"
    if not path.exists():
        return {}
    return {code: value for code, value in json.loads(path.read_text()).items() if not code.startswith("_")}


def hotel_search(p, cities=()):
    """Onglets Vols / Hôtels et recherche d'hôtels Klook (villes relevées dans klook_cities.json)."""
    fr = p.lang == "fr"
    words = dict(zip(HOTEL_KEYS, HOTEL_WORDS.get(p.lang, HOTEL_WORDS["en"])))
    rows = sorted(([p.city(code, code), str(value), code] for code, value in klook_cities().items()), key=lambda row: row[0])
    data = e(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    guests = "".join(f"<option{' selected' if n == 2 else ''}>{n}</option>" for n in range(1, 7))
    tabs = (f'<div class="search-tabs" role="tablist"><button type="button" class="on" data-show="search">{words["flights"]}</button>'
            f'<button type="button" data-show="hotel-search">{words["hotels"]}</button>'
            + (f'<button type="button" data-show="train-search">{TRAIN_WORDS.get(p.lang, TRAIN_WORDS["en"])[0]}</button>' if omio_data(p.lang) else "")
            + '</div>')
    form = f"""<form class="search hotel-search" id="hotel-search" data-cities="{data}" data-lang="{KLOOK_LANG.get(p.lang, "en-US")}" autocomplete="off" hidden>
  <div class="field grow"><label for="h-city">{words['city']}</label><input id="h-city" placeholder="{e(words['place'])}" required>
    <ul class="suggest" hidden></ul></div>
  <div class="field"><label for="h-in">{words['in']}</label><input id="h-in" type="date"></div>
  <div class="field"><label for="h-out">{words['out']}</label><input id="h-out" type="date"></div>
  <div class="field small"><label for="h-guests">{words['guests']}</label><select id="h-guests">{guests}</select></div>
  <button class="search-go" type="submit">{words['go']}</button>
  <p class="form-error" id="hotel-error" role="alert" hidden>{words['pick']}</p>
  <p class="hotel-note">{words['note']}</p>
</form>"""
    return tabs, form + train_search(p, cities)


# Omio (trains, bus, ferries) : programme d'affiliation direct sur Impact (compte 8164987), accepté le 10/11/2026.
# omio.py récupère chaque jour les catalogues Omio dans docs/omio/<langue>.json ; la recherche se fait sur le site
# et le bouton de réservation mène chez Omio avec le lien de suivi Impact.
OMIO_FALLBACK = "en"
# Lien de redirection officiel Omio (outil d'affiliation, onglet « Redirect link ») : passe par le suivi Impact
# avec le numéro de partenaire et ouvre directement la page de résultats pour le départ, l'arrivée et les dates.
OMIO_REDIRECT = "https://omio.sjv.io/c/8164987/4057579/7385?u="
OMIO_LINKS = "https://www.omio.com/links/626fa8a9-f982-43d0-ace9-9a13f6b14612"
OMIO_LOCALE = {"fr": "fr", "en": "en", "es": "es", "de": "de", "it": "it", "pt": "pt", "nl": "nl", "tr": "tr", "ar": "ar", "zh": "zh", "ko": "ko"}
TRAIN_KEYS = ("tab", "note", "from", "from_place", "to", "to_place", "go", "price_from", "book", "none", "pick", "more", "loading", "rt", "ow")
TRAIN_DATES = {"fr": ("Aller", "Retour"), "en": ("Depart", "Return"), "es": ("Ida", "Vuelta"), "de": ("Hinfahrt", "Rückfahrt"),
               "it": ("Andata", "Ritorno"), "pt": ("Ida", "Volta"), "nl": ("Heen", "Terug"), "tr": ("Gidiş", "Dönüş"),
               "ar": ("الذهاب", "العودة"), "zh": ("去程", "返程"), "ko": ("가는 날", "오는 날"),
               "hi": ("जाने की तारीख़", "वापसी"), "ru": ("Туда", "Обратно"), "ja": ("往路", "復路")}
TRAIN_WORDS = {
    "fr": ("Train & bus", "Prix « dès » indicatifs relevés par Omio : le prix exact selon tes dates s'affiche chez Omio, où tu réserves.", "Départ", "Paris, Lyon, Madrid…", "Arrivée", "Partout", "Rechercher", "dès", "Voir les horaires", "Pas encore de prix pour ce trajet ici : vois directement les horaires chez Omio.", "Choisis une ville de départ dans la liste.", "Chercher sur Omio", "Chargement des trajets…", "aller-retour", "aller simple"),
    "en": ("Trains & buses", "Indicative “from” prices from Omio: the exact price for your dates is shown on Omio, where you book.", "From", "London, Paris, Madrid…", "To", "Anywhere", "Search", "from", "See times", "No price for this route here yet: check times directly on Omio.", "Pick a departure city from the list.", "Search on Omio", "Loading routes…", "return", "one way"),
    "es": ("Tren y bus", "Precios «desde» orientativos de Omio: el precio exacto para tus fechas se muestra en Omio, donde reservas.", "Salida", "Madrid, Barcelona, París…", "Llegada", "Cualquier destino", "Buscar", "desde", "Ver horarios", "Aún no hay precio para este trayecto aquí: consulta los horarios en Omio.", "Elige una ciudad de salida de la lista.", "Buscar en Omio", "Cargando trayectos…", "ida y vuelta", "solo ida"),
    "de": ("Zug & Bus", "Richtwerte („ab“-Preise) von Omio: Den genauen Preis für deine Daten siehst du bei Omio, wo du buchst.", "Abfahrt", "Berlin, München, Paris…", "Ziel", "Überallhin", "Suchen", "ab", "Verbindungen ansehen", "Für diese Strecke gibt es hier noch keinen Preis: sieh dir die Verbindungen direkt bei Omio an.", "Wähle eine Abfahrtsstadt aus der Liste.", "Bei Omio suchen", "Strecken werden geladen…", "hin und zurück", "einfach"),
    "it": ("Treno e bus", "Prezzi «da» indicativi di Omio: il prezzo esatto per le tue date è su Omio, dove prenoti.", "Partenza", "Roma, Milano, Parigi…", "Arrivo", "Ovunque", "Cerca", "da", "Vedi gli orari", "Nessun prezzo per questa tratta qui: guarda gli orari direttamente su Omio.", "Scegli una città di partenza dall'elenco.", "Cerca su Omio", "Caricamento tratte…", "andata e ritorno", "solo andata"),
    "pt": ("Trem e ônibus", "Preços «a partir de» indicativos da Omio: o preço exato para suas datas aparece na Omio, onde você reserva.", "Partida", "Lisboa, Porto, Madri…", "Chegada", "Qualquer lugar", "Buscar", "a partir de", "Ver horários", "Ainda não há preço para este trajeto aqui: veja os horários diretamente na Omio.", "Escolha uma cidade de partida na lista.", "Buscar na Omio", "Carregando trajetos…", "ida e volta", "só ida"),
    "nl": ("Trein & bus", "Indicatieve vanafprijzen van Omio: de exacte prijs voor jouw data zie je bij Omio, waar je boekt.", "Vertrek", "Amsterdam, Brussel, Parijs…", "Bestemming", "Overal", "Zoeken", "vanaf", "Bekijk tijden", "Nog geen prijs voor deze route hier: bekijk de tijden direct bij Omio.", "Kies een vertrekstad uit de lijst.", "Zoeken bij Omio", "Routes laden…", "retour", "enkel"),
    "tr": ("Tren ve otobüs", "Omio'dan gösterge niteliğinde başlangıç fiyatları: tarihlerine göre kesin fiyat, rezervasyon yaptığın Omio'da görünür.", "Kalkış", "Londra, Paris, Roma…", "Varış", "Her yer", "Ara", "başlangıç", "Saatleri gör", "Bu güzergah için burada henüz fiyat yok: saatlere doğrudan Omio'dan bak.", "Listeden bir kalkış şehri seç.", "Omio'da ara", "Güzergahlar yükleniyor…", "gidiş-dönüş", "tek yön"),
    "ar": ("قطار وحافلة", "أسعار إرشادية «ابتداءً من» من Omio: يظهر السعر الدقيق لتواريخك على Omio حيث تحجز.", "المغادرة", "لندن، باريس، روما…", "الوصول", "أي مكان", "بحث", "ابتداءً من", "عرض المواعيد", "لا يوجد سعر لهذا المسار هنا بعد: اطّلع على المواعيد مباشرة في Omio.", "اختر مدينة المغادرة من القائمة.", "البحث في Omio", "جارٍ تحميل المسارات…", "ذهاب وعودة", "ذهاب فقط"),
    "zh": ("火车和巴士", "Omio 提供的参考起价：所选日期的确切价格以 Omio 页面为准，并在 Omio 预订。", "出发", "巴黎、伦敦、罗马…", "到达", "任意目的地", "搜索", "起", "查看时刻", "这里暂时没有该线路的价格：请直接在 Omio 查看时刻。", "请从列表中选择出发城市。", "在 Omio 搜索", "正在加载线路…", "往返", "单程"),
    "ko": ("기차·버스", "Omio의 참고용 최저가입니다. 선택한 날짜의 정확한 가격은 예약하는 Omio에서 확인하세요.", "출발", "런던, 파리, 로마…", "도착", "어디든", "검색", "부터", "시간표 보기", "이 노선의 가격은 아직 없습니다. Omio에서 시간표를 확인하세요.", "목록에서 출발 도시를 선택하세요.", "Omio에서 검색", "노선 불러오는 중…", "왕복", "편도"),
    "hi": ("ट्रेन और बस", "Omio की सांकेतिक “से” कीमतें: आपकी तारीख़ों की सटीक कीमत Omio पर दिखती है, जहाँ आप बुक करते हैं।", "कहाँ से", "लंदन, पेरिस, मैड्रिड…", "कहाँ तक", "कहीं भी", "खोजें", "से", "समय देखें", "इस रूट की कीमत अभी यहाँ नहीं है: सीधे Omio पर समय देखें।", "सूची से प्रस्थान का शहर चुनें।", "Omio पर खोजें", "रूट लोड हो रहे हैं…", "आना-जाना", "एकतरफ़ा"),
    "ru": ("Поезда и автобусы", "Ориентировочные цены «от» из Omio: точная цена на ваши даты показывается на Omio, где вы бронируете.", "Откуда", "Лондон, Париж, Мадрид…", "Куда", "Куда угодно", "Найти", "от", "Расписание", "Цены на этот маршрут пока нет: посмотрите расписание прямо на Omio.", "Выберите город отправления из списка.", "Искать на Omio", "Загружаем маршруты…", "туда и обратно", "в одну сторону"),
    "ja": ("電車・バス", "Omioの目安となる最安価格です。ご希望日の正確な料金は、予約するOmioのページで表示されます。", "出発地", "ロンドン、パリ、マドリード…", "目的地", "どこでも", "検索", "最安", "時刻表を見る", "この区間の価格はまだありません。Omioで直接時刻表をご確認ください。", "リストから出発都市を選んでください。", "Omioで検索", "ルートを読み込み中…", "往復", "片道"),
}


def omio_data(lang):
    """Fichier de trajets Omio utilisé pour cette langue (ou None s'il n'a pas encore été récupéré)."""
    for code in (lang, OMIO_FALLBACK):
        if (DOCS / "omio" / f"{code}.json").exists():
            return code
    return None


def train_search(p, cities=()):
    """Recherche trains / bus de l'accueil : les trajets Omio sont chargés au clic sur l'onglet et les offres
    s'affichent sous le formulaire après la recherche."""
    data = omio_data(p.lang)
    if not data:
        return ""
    w = dict(zip(TRAIN_KEYS, TRAIN_WORDS.get(p.lang, TRAIN_WORDS["en"])))
    dates = TRAIN_DATES.get(p.lang, TRAIN_DATES["en"])
    texts = e(json.dumps({k: w[k] for k in ("price_from", "book", "none", "pick", "more", "loading", "rt", "ow")}, ensure_ascii=False))
    # photos du site pour les villes qu'Omio ne fournit pas (nom de la ville dans la langue -> code de la photo)
    photos = {}
    known = {c["code"]: c.get("city", c["code"]) for c in cities}
    known.update({code: name for code, name in p.names.items() if isinstance(name, str)})
    for code in sorted(known):
        if photo_exists(code):
            photos.setdefault(p.city(code, known[code]).lower(), code)
    photos = e(json.dumps(photos, ensure_ascii=False, separators=(",", ":")))
    return f"""<form class="search train-search" id="train-search" data-src="/omio/{data}.json" data-lang="{p.lang}" data-words="{texts}"
  data-photos="{photos}" data-photo-root="{p.base}assets/photos/" data-redirect="{e(OMIO_REDIRECT)}" data-omio-links="{e(OMIO_LINKS)}"
  data-omio-locale="{OMIO_LOCALE.get(p.lang, 'en')}" autocomplete="off" hidden>
  <div class="field grow"><label for="t-from">{w['from']}</label><input id="t-from" placeholder="{e(w['from_place'])}" required>
    <ul class="suggest" hidden></ul></div>
  <div class="field grow"><label for="t-to">{w['to']}</label><input id="t-to" placeholder="{e(w['to_place'])}">
    <ul class="suggest" hidden></ul></div>
  <div class="field"><label for="t-out">{dates[0]}</label><input id="t-out" type="date"></div>
  <div class="field"><label for="t-back">{dates[1]}</label><input id="t-back" type="date"></div>
  <button class="search-go" type="submit">{w['go']}</button>
  <p class="form-error" id="train-error" role="alert" hidden>{w['pick']}</p>
  <div class="train-results" id="train-results" aria-live="polite"></div>
  <p class="hotel-note">{w['note']}</p>
</form>"""


# L'accueil montre d'emblée la première image de la vidéo qui va tourner (tirée au sort) : aucune autre photo ne passe avant.
HOME_POSTER = ('<img class="hero-img" alt="" decoding="sync" fetchpriority="high">'
               '<script>(function(){var h=document.currentScript.parentNode,n=h.dataset.names.split(","),'
               'v=n[Math.floor(Math.random()*n.length)];h.dataset.pick=v;'
               'h.querySelector(".hero-img").src=h.dataset.videos+v+".jpg"})()</script>')


def home(p, cities, offers, updated, origins=()):
    today = date.today()
    by_code = {c["code"]: c for c in cities}
    credits = load_credits()
    pictured = [c for c in cities if c["code"] in credits and photo_exists(c["code"])]
    best = cities[0]["best"]
    choices = sorted(code for code in credits if photo_exists(code))
    hero_code = choices[(today - date(1970, 1, 1)).days % len(choices)] if choices else ""
    mosaic = ""
    if pictured:
        first, *others = pictured[:5]
        mosaic = f"""<div class="mosaic">{photo_card(p, first, big=True)}<div class="mosaic-side">{''.join(photo_card(p, c) for c in others)}</div></div>"""
    deals = "".join(flight_row(p, c["best"], c) for c in cities[:8])

    def unique(items):
        seen, out = set(), []
        for item in items:
            if item["code"] not in seen:
                seen.add(item["code"])
                out.append(item)
        return out[:4]

    soon_list = sorted((o for o in offers if (date.fromisoformat(o["depart"]) - today).days <= SOON_DAYS), key=lambda o: o["price"])
    ahead_list = sorted((o for o in offers if (date.fromisoformat(o["depart"]) - today).days >= AHEAD_DAYS), key=lambda o: o["price"])
    soon = "".join(flight_row(p, o, by_code[o["code"]]) for o in unique(soon_list))
    ahead = "".join(flight_row(p, o, by_code[o["code"]]) for o in unique(ahead_list))
    regions = {}
    for offer in offers:
        regions[offer["region"]] = min(offer["price"], regions.get(offer["region"], 10**9))
    region_pages = {g["slug"] for g in collections(offers)}
    region_links = "".join(
        f'<a class="pill" href="{p.root}vols-pas-chers/{slug(name)}/">{e(p.region(name))}<span>{p.t("from_price", price=p.euro(price))}</span></a>'
        for name, price in sorted(regions.items(), key=lambda kv: kv[1]) if slug(name) in region_pages
    )
    budgets = "".join(
        f'<a class="budget" href="{p.root}vols/?origin=PAR&amp;budget={value}"><strong>{p.t("under", price=p.euro(value))}</strong><span>{p.t("places_count", count=sum(1 for c in cities if c["best"]["price"] <= value))}</span></a>'
        for value in (100, 300, 600, 1000)
    )
    nothing = f'<li class="empty">{p.t("nothing")}</li>'
    near_titles = NEAR_TITLES[p.lang]
    near_code, near_city = "PAR", p.city("PAR", "Paris")
    near_script = ""
    local = default_origin(p, origins)
    if local:
        near_code, near_city = local["code"], p.city(local["code"], local["code"])

        def pick(rule):
            seen, kept = set(), []
            for route in local["routes"]:
                gap = (date.fromisoformat(route["depart"]) - today).days
                if rule(gap) and route["to"] not in seen:
                    seen.add(route["to"])
                    kept.append(route)
            return kept[:4]

        soon = "".join(world_row(p, local, r) for r in pick(lambda gap: gap <= SOON_DAYS))
        ahead = "".join(world_row(p, local, r) for r in pick(lambda gap: gap >= AHEAD_DAYS))
        near_data = {"soon": SOON_DAYS, "ahead": AHEAD_DAYS, "default": local["code"], "titles": near_titles,
                     "origins": [[o["code"], p.city(o["code"], o["code"]), (p.geo.get(o["code"]) or [0, 0, ""])[2]]
                                 + ([p.from_city(o["code"], p.city(o["code"], o["code"]))] if "{from_city}" in near_titles[0] else [])
                                 # les villes les plus desservies d'abord : c'est elle que le script retient pour un fuseau horaire
                                 for o in sorted(origins, key=lambda o: -len(o["routes"]))]}
        near_script = f'<script>window.RFNEAR={json.dumps(near_data, ensure_ascii=False).replace("</", "<\\/")}</script>'
    world = ""
    start = p.city("PAR", "Paris")
    hero_route = None
    if origins:
        cheapest = sorted(((o, r) for o in origins for r in o["pages"]), key=lambda pair: pair[1]["price"])
        hero_route = next((pair for pair in cheapest if pair[1].get("v")), cheapest[0])  # un prix confirmé sur ses dates exactes
        seen, picks = set(), []
        for origin, route in cheapest:
            if route["to"] not in seen:
                seen.add(route["to"])
                picks.append((origin, route))
        deals = "".join(world_deal(p, origin, route) for origin, route in picks[:8])
        start = p.city(hero_route[0]["code"], hero_route[0]["code"])
        world = f'''<section class="band wrap"><h2>{p.t("world_home")}</h2><p class="sub">{p.t("world_home_sub", count=len(origins))}</p><ul class="links cities">{origin_links(p, origins)}</ul><p class="all-cities"><a href="{p.root}depuis/">{p.t("world_all")}</a></p></section>'''
    body = f"""<section class="hero" data-videos="{p.base}assets/video/" data-names="rome-steps,rome-castle,rome-basilica,paris,new-york">
  {HOME_POSTER}
  <div class="hero-in">
    <h1>{p.t('hero')}</h1>
    <p>{e(p.t('hero_sub', start=start, city=p.city(hero_route[1]['to'], hero_route[1]['to']) if hero_route else p.city(best['code'], best['city']), price=p.euro(hero_route[1]['price'] if hero_route else best['price'])))}</p>
  </div>
</section>
<div class="wrap search-wrap" id="recherche">{search_form(p)}</div>
<ul class="perks wrap">
  <li><strong>{p.t('perk_1')}</strong><span>{p.t('perk_1b')}</span></li>
  <li><strong>{p.t('perk_2')}</strong><span>{p.t('perk_2b')}</span></li>
  <li><strong>{p.t('perk_3')}</strong><span>{p.t('perk_3b')}</span></li>
</ul>
{custom_block(p)}
{tools_block(p)}
<section class="trip" id="preparer">
  <img class="hero-img" {photo_set(p, "BKK" if photo_exists("BKK") else hero_code, "100vw")} alt="" loading="lazy">
  <div class="trip-in wrap">
    <h2>{p.t('trip_title')}</h2>
    <p>{p.t('trip_lead')}</p>
    <div class="stays">{stay_links(p, "")}</div>
  </div>
</section>
<section class="band wrap">
  <h2>{p.t('offers')}</h2>
  <p class="sub">{e(p.t('offers_sub', date=updated))}</p>
  {mosaic}
</section>
{world}
<section class="dark"><div class="wrap">
  <div class="head"><h2>{p.t('cheapest')}</h2><a href="{p.root}vols/">{p.t('see_all')}</a></div>
  <ul class="rows">{deals}</ul>
</div></section>
{newsletter_block(p)}
<section class="band wrap">
  <h2>{p.t('budget')}</h2>
  <div class="budgets">{budgets}</div>
</section>
<section class="band wrap two">
  <div><h2 id="soon-title">{e(near_titles[0].format(city=near_city, from_city=p.from_city(near_code, near_city)))}</h2><p class="sub">{p.t('soon_sub', days=SOON_DAYS)}</p><ul class="rows" id="soon-list">{soon or nothing}</ul></div>
  <div><h2 id="ahead-title">{e(near_titles[1].format(city=near_city, from_city=p.from_city(near_code, near_city)))}</h2><p class="sub">{p.t('ahead_sub')}</p><ul class="rows" id="ahead-list">{ahead or nothing}</ul></div>
</section>
{ticker_block(p, origins)}
<section class="band wrap"{' hidden' if origins else ''}>
  <h2>{p.t('regions')}</h2>
  <div class="pills">{region_links}</div>
</section>
<section class="band wrap">
</section>"""
    return layout(p, f"{p.site['name']} — {p.t('home_seo')}", p.t("meta_home"), "", body, extra=site_schema(p) + near_script)


def ticker_block(p, origins):
    """Bandeau continu : le meilleur prix relevé pour chaque pays."""
    cities = p.countries.get("cities", {})
    names = p.countries.get("names", {}).get(p.lang, {})
    published = {route["to"] for origin in origins for route in origin["pages"]}
    best = {}
    for origin in origins:
        for route in origin["routes"]:
            country = cities.get(route["to"])
            if country in names and (country not in best or route["price"] < best[country][1]["price"]):
                best[country] = (origin, route)
    if not best:
        return ""
    items = ""
    for country in sorted(best, key=lambda code: names[code]):
        origin, route = best[country]
        city = p.city(route["to"], route["to"])
        href = (f"{p.root}vers/{route['to_slug']}/" if route["to"] in published
                else f"{p.root}vols/?origin={origin['code']}&amp;q={urllib.parse.quote(city)}")
        items += f'<li><a href="{href}">{e(names[country])}<span>{p.t("from_price", price=p.euro(route["price"]))}</span></a></li>'
    copy = items.replace("<a ", '<a tabindex="-1" ')
    return f"""<section class="ticker-box"><h2 class="wrap">{p.t('ticker')}</h2>
<div class="ticker" style="--time:{len(best) * 3}s"><div class="ticker-track"><ul>{items}</ul><ul aria-hidden="true">{copy}</ul></div></div></section>"""


def tools_block(p):
    """Présente les fonctions du site dès l'accueil."""
    items = [("vols/", "tools_budget"), ("destinations/", "tools_places"), ("vols-pas-chers/", "tools_deals"), ("#newsletter", "tools_alert")]
    cards = "".join(
        f'<a class="stay" href="{p.root}{target}"><strong>{p.t(key)}</strong><span>{p.t(key + "_b")}</span></a>'
        for target, key in items
    )
    return f'<section class="band wrap"><h2>{p.t("tools_title")}</h2><div class="stays tools">{cards}</div></section>'


def default_origin(p, origins):
    """La ville de la langue, ou la plus proche disponible, puis Paris."""
    wanted = (DEFAULT_ORIGIN[p.lang], BACKUP_ORIGIN.get(p.lang), "PAR")
    return next((o for code in wanted for o in origins if o["code"] == code), None)


def flights_page(p, origins=()):
    chosen = default_origin(p, origins)
    default = chosen["code"] if chosen else ""
    choices = "".join(
        f'<option value="{o["code"]}"{" selected" if o["code"] == default else ""}>{e(p.city(o["code"], o["code"]))}</option>'
        for o in sorted(origins, key=lambda o: p.city(o["code"], o["code"]))
    )
    origin = f'<label>{p.t("f_from")}<select id="origin">{choices}</select></label>' if origins else ""
    options = "".join(f'<option value="{v}">{p.euro(v)}</option>' for v in (50, 100, 200, 300, 400, 600, 1000))
    body = f"""<section class="page wrap">
  <h1>{p.t('flights_title')}</h1>
  <p class="lead">{p.t('flights_lead')}</p>
  <form class="filters" id="filters">
    {origin}
    <label class="adv">{p.t('f_search')}<input id="q" type="search" placeholder="{p.t('f_city')}"></label>
    <label class="adv">{p.t('f_region')}<select id="region"><option value="">{p.t('f_all_f')}</option></select></label>
    <label>{p.t('f_month')}<select id="month"><option value="">{p.t('f_all_m')}</option></select></label>
    <label>{p.t('f_budget')}<select id="budget"><option value="">{p.t('f_nolimit')}</option>{options}</select></label>
    <label class="adv">{p.t('f_length')}<select id="length"><option value="">{p.t('f_all_f')}</option><option value="0-7">{p.t('f_week')}</option><option value="8-21">{p.t('f_weeks')}</option><option value="22-999">{p.t('f_long')}</option></select></label>
    <label class="adv">{p.t('f_sort')}<select id="sort"><option value="price">{p.t('f_price')}</option><option value="depart">{p.t('f_date')}</option></select></label>
    <button class="more-filters" id="more-filters" type="button">{p.t('f_more')}</button>
  </form>
  <p class="count" id="count" role="status"></p>
  <ul class="rows" id="offers"></ul>
  <button class="more" id="more" type="button" hidden></button>
</section>"""
    return layout(p, f"{p.t('flights_title')} | {p.site['name']}", p.t("flights_lead"), "vols/", body)


def world_destinations(origins):
    """Regroupe les routes publiées par destination."""
    published = {route["to"] for origin in origins for route in origin["pages"]}
    places = {}
    for origin in origins:
        for route in origin["routes"]:
            if route["to"] in published:
                place = places.setdefault(route["to"], {"code": route["to"], "slug": route["to_slug"], "routes": []})
                place["routes"].append((origin, route))
    for place in places.values():
        place["routes"].sort(key=lambda pair: pair[1]["price"])
    return sorted(places.values(), key=lambda place: place["slug"])


def world_places_index(p, places, zones):
    groups = {}
    for place in places:
        groups.setdefault(zones.get(place["code"], "XX"), []).append(place)
    blocks = ""
    # Une photo ne sert qu'une fois sur la page : une ville sans photo à elle
    # garde un fond uni plutôt que de répéter celle d'une voisine.
    used = {place["code"] for place in places if photo_exists(place["code"])}
    for zone in sorted(groups, key=lambda z: (z == "XX", CONTINENTS[p.lang][z])):
        ordered = sorted(groups[zone], key=lambda place: p.city(place["code"], place["code"]))
        covers = {}
        for place in ordered:
            cover = cover_code(p, place["code"])
            if cover != place["code"]:
                cover = "" if cover in used else cover
                used.add(cover)
            covers[place["code"]] = cover
        cards = "".join(
            f'<li><a class="place" href="{p.root}vers/{place["slug"]}/">'
            + (f'<img {photo_set(p, covers[place["code"]], "(max-width: 640px) 50vw, 25vw")} alt="" loading="lazy">' if covers[place["code"]] else "")
            + f'<span class="place-name">{e(p.city(place["code"], place["code"]))}</span>'
            f'<span class="place-price">{p.t("from_price", price=p.euro(place["routes"][0][1]["price"]))}</span></a></li>'
            for place in ordered
        )
        blocks += f'<section class="dest-group"><h2>{e(CONTINENTS[p.lang][zone])}</h2><ul class="places">{cards}</ul></section>'
    lead = p.t("places_lead", count=len(places))
    body = f'<section class="page wrap"><h1>{p.t("places_title")}</h1><p class="lead">{lead}</p>{blocks}</section>'
    return layout(p, f"{p.t('places_title')} | {p.site['name']}", lead, "destinations/", body)


def duration_label(p, hours):
    """3.5 → « 3 h 30 » (« 3h 30m » en anglais), arrondi à la demi-heure."""
    total = max(30, round(hours * 2) * 30)
    h, m = divmod(total, 60)
    if p.lang == "en":
        return f"{h}h {m:02d}m" if m else f"{h}h"
    return f"{h} h {m:02d}" if m else f"{h} h"


def place_facts(p, place, now=None):
    """Bloc « en bref » et questions fréquentes d'une destination, calculés à partir des prix et de la géographie."""
    origin, route = place["routes"][0]
    city = p.city(place["code"], place["code"])
    start = p.city(origin["code"], origin["code"])
    values = {"city": city, "origin": start, "price": p.euro(route["price"]),
              "depart": p.day(route["depart"]), "back": p.day(route["back"])}
    others = []
    for other, _ in place["routes"]:
        name = p.city(other["code"], other["code"])
        if name not in others:
            others.append(name)
    facts = [(p.t("fact_price"), p.t("fact_price_v", **values))]
    faq = [(p.t("q_price", **values), p.t("a_price", **values))]
    here, there = p.geo.get(origin["code"]), p.geo.get(place["code"])
    if here and there:
        lat1, lon1, lat2, lon2 = map(math.radians, (here[0], here[1], there[0], there[1]))
        km = 6371 * 2 * math.asin(math.sqrt(math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2))
        if km >= 150:
            label = f"{round(km, -1):,.0f}"
            label = label if p.lang == "en" else label.replace(",", " ")
            time = duration_label(p, km / 800 + 0.5)
            facts.append((p.t("fact_flight"), p.t("fact_flight_v", time=time, km=label, **values)))
            faq.append((p.t("q_time", **values), p.t("a_time", time=time, **values)))
        try:
            moment = now or datetime.now(ZoneInfo("UTC"))
            gap = (moment.astimezone(ZoneInfo(there[2])).utcoffset() - moment.astimezone(ZoneInfo(here[2])).utcoffset()).total_seconds() / 3600
        except Exception:
            gap = None
        if gap is not None:
            if gap:
                sign = "+" if gap > 0 else "−"
                diff = sign + duration_label(p, abs(gap)).replace("h 00", "h")
                facts.append((p.t("fact_tz"), p.t("fact_tz_v", diff=diff, **values)))
                faq.append((p.t("q_tz", **values), p.t("a_tz", diff=diff, **values)))
            else:
                facts.append((p.t("fact_tz"), p.t("fact_tz_none", **values)))
                faq.append((p.t("q_tz", **values), p.t("a_tz_none", **values)))
    if len(others) > 1:
        shown = ", ".join(others[:4])
        facts.append((p.t("fact_from"), p.t("fact_from_v", count=len(others), list=shown)))
        faq.append((p.t("q_from", **values), p.t("a_from", count=len(others), list=shown, **values)))
    rows = "".join(f"<div><dt>{e(label)}</dt><dd>{e(value)}</dd></div>" for label, value in facts)
    questions = "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in faq)
    block = (f'<section class="panel"><h2>{e(p.t("facts_title", city=city))}</h2><dl class="facts">{rows}</dl></section>'
             f'<section class="panel"><h2>{p.t("place_faq")}</h2><div class="faq">{questions}</div></section>')
    schema = schema_tag({"@context": "https://schema.org", "@type": "FAQPage",
                         "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]})
    return block, schema


def world_place_page(p, place):
    city = p.city(place["code"], place["code"])
    values = {"count": len(place["routes"]), "price": p.euro(place["routes"][0][1]["price"]), "to_city": p.to_city(place["code"], city)}
    rows = "".join(world_row(p, origin, route, p.city(origin["code"], origin["code"])) for origin, route in place["routes"])
    cover = ""
    if place["code"] in load_credits() and photo_exists(place["code"]):
        cover = f'<figure class="cover"><img {photo_set(p, place["code"], "(max-width: 1200px) 100vw, 1200px")} alt="{e(city)}"></figure>'
    facts, faq_schema = place_facts(p, place)
    body = f"""<section class="page wrap">
  <p class="crumb"><a href="{p.root}destinations/">{p.t('nav_places')}</a></p>
  <h1>{e(p.t('to_title', city=city, to_city=values['to_city']))}</h1>
  {cover}
  <p class="lead">{p.t('to_lead', **values)}</p>
  <p><a class="go" href="{e(place['routes'][0][1]['link'])}" rel="nofollow sponsored noopener" target="_blank">{p.t('check')}</a></p>
  {musts_block(p, place['code'], city)}
  <h2>{p.t('to_list')}</h2>
  <ul class="rows">{rows}</ul>
  {facts}
  <section class="panel"><h2>{e(p.t('stay_title', city=city))}</h2><p class="sub">{p.t('stay_lead')}</p><div class="stays">{stay_links(p, city, place['code'])}</div></section>
</section>"""
    return layout(p, f"{p.t('to_seo', city=city, to_city=values['to_city'], price=values['price'])} | {p.site['name']}", p.t("to_meta", city=city, **values), f"vers/{place['slug']}/", body,
                  extra=breadcrumbs(p, [(p.t("nav_places"), "destinations/"), (city, f"vers/{place['slug']}/")]) + faq_schema)


def route_rows(p, origin):
    """Données de l'outil « où partir » pour une ville de départ."""
    rows = []
    for route in origin["routes"]:
        internal = has_page(p, origin, route)
        rows.append({
            "city": p.city(route["to"], route["to"]),
            "region": CONTINENTS[p.lang][p.zones.get(route["to"], "XX")],
            "price": route["price"], "depart": route["depart"], "back": route["back"], "stops": route["stops"],
            "href": f"{p.root}{route_path(origin, route)}" if internal else route["link"], "external": not internal,
            "buy": route["link"],
        })
    return rows


def destinations_index(p, cities):
    groups = {}
    for city in cities:
        groups.setdefault(city["region"], []).append(city)
    blocks = ""
    for region in sorted(groups, key=lambda r: groups[r][0]["best"]["price"]):
        ordered = sorted(groups[region], key=lambda c: p.city(c["code"], c["city"]))
        links = "".join(
            f'<li><a href="{p.root}destinations/{c["slug"]}/"><span>{e(p.city(c["code"], c["city"]))}</span><span>{p.t("from_price", price=p.euro(c["best"]["price"]))}</span></a></li>'
            for c in ordered
        )
        blocks += f'<section class="dest-group"><h2>{e(p.region(region))}</h2><ul class="links">{links}</ul></section>'
    lead = p.t("places_lead", count=len(cities))
    body = f'<section class="page wrap"><h1>{p.t("places_title")}</h1><p class="lead">{lead}</p>{blocks}</section>'
    return layout(p, f"{p.t('places_title')} | {p.site['name']}", lead, "destinations/", body)


def collections(offers):
    """Sélections par mois, région et budget, gardées si elles couvrent assez de villes."""
    groups = []
    for key in sorted({o["depart"][:7] for o in offers}):
        month = int(key[5:])
        groups.append({"kind": "month", "slug": slug(MONTHS["fr"][month - 1]), "value": key,
                       "offers": [o for o in offers if o["depart"][:7] == key]})
    for region in sorted({o["region"] for o in offers}):
        groups.append({"kind": "region", "slug": slug(region), "value": region,
                       "offers": [o for o in offers if o["region"] == region]})
    for budget in BUDGETS:
        groups.append({"kind": "budget", "slug": f"moins-de-{budget}-euros", "value": budget,
                       "offers": [o for o in offers if o["price"] < budget]})
    for slug_, key, picked in (
        ("week-end", "weekend", [o for o in offers if 2 <= nights(o) <= 4]),
        ("vols-directs", "nonstop", [o for o in offers if o.get("stops") == 0]),
    ):
        groups.append({"kind": "trip", "slug": slug_, "title_key": f"coll_{key}", "meta_key": f"coll_meta_{key}", "value": None, "offers": picked})
    kept, used = [], set()
    for group in groups:
        best = {}
        for offer in sorted(group["offers"], key=lambda o: o["price"]):
            best.setdefault(offer["code"], offer)
        if len(best) >= MIN_COLLECTION_CITIES and group["slug"] not in used:
            used.add(group["slug"])
            kept.append({**group, "best": list(best.values())})
    return kept


def collection_name(p, group):
    if group["kind"] == "trip":
        return ""
    if group["kind"] == "month":
        return p.month(group["value"])
    if group["kind"] == "region":
        return p.region(group["value"])
    return p.euro(group["value"])


def collection_title(p, group):
    return p.t(group.get("title_key") or f"coll_{group['kind']}", name=collection_name(p, group))


def collection_links(p, groups):
    return "".join(
        f'<li><a href="{p.root}vols-pas-chers/{g["slug"]}/"><span>{e(collection_title(p, g))}</span>'
        f'<span>{p.t("from_price", price=p.euro(g["best"][0]["price"]))}</span></a></li>'
        for g in groups
    )


def collection_facts(p, group):
    cheapest = group["best"][0]
    facts = [p.t("coll_cheapest", city=e(p.city(cheapest["code"], cheapest["city"])), price=p.euro(cheapest["price"]),
                 start=e(p.day(cheapest["depart"], False)), end=e(p.day(cheapest["back"])))]
    direct = next((o for o in group["best"] if o.get("stops") == 0), None)
    if direct:
        facts.append(p.t("coll_direct", city=e(p.city(direct["code"], direct["city"])), price=p.euro(direct["price"])))
    if group["kind"] != "month":
        first = min(group["offers"], key=lambda o: o["price"])
        facts.append(p.t("coll_best_month", month=e(p.month(first["depart"][:7])), price=p.euro(first["price"])))
    if group["kind"] != "region":
        first = min(group["offers"], key=lambda o: o["price"])
        facts.append(p.t("coll_best_region", region=e(p.region(first["region"])), price=p.euro(first["price"])))
    return "".join(f"<li>{fact}</li>" for fact in facts)


def collection_page(p, group, groups, by_code, updated):
    title = collection_title(p, group)
    prices = [o["price"] for o in group["best"]]
    values = {"count": len(prices), "price": p.euro(prices[0]), "median": p.euro(median(prices))}
    rows = "".join(flight_row(p, o, by_code[o["code"]]) for o in group["best"][:COLLECTION_ROWS])
    others = [g for g in groups if g["kind"] == group["kind"] and g["slug"] != group["slug"]]
    more = f'<section class="panel"><h2>{p.t("coll_more")}</h2><ul class="links">{collection_links(p, others)}</ul></section>' if others else ""
    body = f"""<section class="page wrap">
  <p class="crumb"><a href="{p.root}vols-pas-chers/">{p.t('nav_deals')}</a></p>
  <h1>{e(title)}</h1>
  <p class="lead">{p.t('coll_lead', **values)}</p>
  <section class="panel"><h2>{p.t('coll_key')}</h2><ul class="guide">{collection_facts(p, group)}</ul></section>
  <ul class="rows">{rows}</ul>
  <p class="sub">{p.t('coll_note', updated=e(updated))}</p>
  {more}
</section>"""
    seo = p.t("coll_seo_budget" if group["kind"] == "budget" else "coll_seo", title=title, **values)
    return layout(p, f"{seo} | {p.site['name']}", p.t(group.get("meta_key", "coll_meta"), **values), f"vols-pas-chers/{group['slug']}/", body)


def deals_picker(p, origins):
    """Choix de la ville de départ des bons plans ; les autres villes sont affichées par app.js."""
    if not origins:
        return ""
    chosen = default_origin(p, origins)
    declined = "{from_city}" in p.t("hub_title")  # russe : « из Москвы » fourni au script pour chaque ville
    from_attr = lambda o: f' data-from="{e(p.from_city(o["code"], p.city(o["code"], o["code"])))}"' if declined else ""
    options = "".join(
        f'<option value="{o["code"]}"{from_attr(o)}{" selected" if chosen and o["code"] == chosen["code"] else ""}>{e(p.city(o["code"], o["code"]))}</option>'
        for o in sorted(origins, key=lambda o: p.city(o["code"], o["code"]))
    )
    text = {"title": p.t("hub_title"), "months": p.t("deals_months"), "regions": p.t("deals_regions"), "budgets": p.t("deals_budgets"),
            "under": p.t("under"), "from": p.t("from_price"), "count": p.t("places_count")}
    return (f'<form class="filters deals-pick"><label>{p.t("f_from")}<select id="deals-origin" data-text="{e(json.dumps(text, ensure_ascii=False))}">'
            f'{options}</select></label></form>')


def collections_index(p, groups, origins=()):
    blocks = ""
    for kind, label in (("month", "deals_months"), ("region", "deals_regions"), ("budget", "deals_budgets")):
        links = collection_links(p, [g for g in groups if g["kind"] == kind])
        if links:
            blocks += f'<section class="dest-group"><h2>{p.t(label)}</h2><ul class="links">{links}</ul></section>'
    trips = collection_links(p, [g for g in groups if g["kind"] == "trip"])
    trips_block = f'<section class="dest-group"><h2>{p.t("deals_trips")}</h2><ul class="links">{trips}</ul></section>' if trips else ""
    body = (f'<section class="page wrap"><h1>{p.t("deals_title")}</h1><p class="lead">{p.t("deals_lead")}</p>'
            f'{deals_picker(p, origins)}<div id="deals-list">{blocks}</div>{trips_block}</section>')
    return layout(p, f"{p.t('deals_title')} | {p.site['name']}", p.t("deals_lead"), "vols-pas-chers/", body)


LATIN_LANGS = ("fr", "en", "es", "de", "it", "pt", "nl", "tr")
SHARED_NAME_FIXES = {
    "AYQ": "Uluru", "BOB": "Bora-Bora", "CAE": "Columbia", "DPS": "Bali", "EAS": "San Sebastián", "EIS": "Tortola", "FAE": "Vágar",
    "GNY": "Şanlıurfa", "IGD": "Iğdır", "JER": "Jersey", "LOP": "Lombok", "OST": "Ostende", "POS": "Port of Spain", "TAB": "Tobago",
}
NAME_FIXES = {
    "en": {"AER": "Sochi", "LAX": "Los Angeles", "OST": "Ostend"},
    "de": {"LAX": "Los Angeles"}, "it": {"LAX": "Los Angeles", "OST": "Ostenda"}, "pt": {"LAX": "Los Angeles"},
    "fr": {
        "AAR": "Aarhus", "ACE": "Lanzarote", "ACH": "Saint-Gall", "AER": "Sotchi", "AES": "Ålesund", "AGH": "Ängelholm", "AJI": "Ağrı",
        "AUA": "Aruba", "AZS": "Samaná", "BDS": "Brindisi", "BJM": "Bujumbura", "BJX": "León (Mexique)", "BLA": "Barcelona (Venezuela)",
        "BNI": "Benin City", "BOC": "Bocas del Toro", "BON": "Bonaire", "BRN": "Berne", "BXU": "Butuan", "BZE": "Belize City",
        "CGY": "Cagayan de Oro", "CIY": "Comiso", "CJM": "Chumphon", "CJU": "Jeju", "CPC": "San Martín de los Andes", "CUR": "Curaçao",
        "DLU": "Dali", "DOM": "Dominique", "DYG": "Zhangjiajie", "DZA": "Mayotte", "EBL": "Erbil", "ECP": "Panama City (Floride)",
        "EDI": "Édimbourg", "EYP": "El Yopal", "FDF": "Fort-de-France", "FEN": "Fernando de Noronha", "FEZ": "Fès", "FNC": "Madère",
        "FUO": "Foshan", "GCI": "Guernesey", "GND": "La Grenade", "GPS": "Îles Galápagos", "GRO": "Gérone", "GRV": "Grozny", "GRX": "Grenade",
        "HAS": "Haïl", "IAS": "Iași", "IOM": "Île de Man", "IWA": "Ivanovo", "JDF": "Juiz de Fora", "JDO": "Juazeiro do Norte",
        "JSI": "Skiathos", "JTR": "Santorin", "KGS": "Cos", "KKC": "Khon Kaen", "KOP": "Nakhon Phanom", "LAX": "Los Angeles", "LCA": "Larnaca",
        "LDY": "Derry", "LEN": "León (Espagne)", "LJG": "Lijiang", "LPA": "Las Palmas de Gran Canaria", "LZY": "Nyingchi", "NOJ": "Noïabrsk",
        "NSK": "Norilsk", "NTG": "Nantong", "OSA": "Osaka", "PAP": "Port-au-Prince", "PAS": "Paros", "POS": "Port-d'Espagne", "PTY": "Panama",
        "PUS": "Busan", "RJL": "Logroño", "RRG": "Rodrigues", "RUN": "La Réunion", "SAP": "San Pedro Sula", "SBH": "Saint-Barthélemy",
        "SCQ": "Saint-Jacques-de-Compostelle", "SDQ": "Saint-Domingue", "SEZ": "Mahé (Seychelles)", "SFG": "Saint-Martin (Grand-Case)",
        "SJP": "São José do Rio Preto", "SMS": "Île Sainte-Marie", "SRQ": "Sarasota", "STL": "Saint-Louis", "SVD": "Saint-Vincent",
        "TAC": "Tacloban", "TCI": "Tenerife", "TIF": "Taïf", "TRR": "Trincomalee", "TUC": "Tucumán", "VXE": "São Vicente", "ZTH": "Zante",
        "ZVK": "Savannakhet", "EAS": "Saint-Sébastien",
    },
}


def clean_names(names):
    """Corrige les noms de ville manquants ou erronés de la source."""
    english = names.get("en", {})
    cleaned = {}
    for lang, rows in names.items():
        cleaned[lang] = {
            code: english.get(code, name) if name == code or name.startswith("Ville de ") or name.endswith("机场") else name
            for code, name in rows.items()
        }
        if cleaned[lang].get("BUD") == "Buda":  # la source appelle Budapest « Buda » en français, allemand...
            cleaned[lang]["BUD"] = "Budapest"
        # le hindi reprend les noms anglais (la source n'a pas de noms en hindi) : mêmes corrections que l'anglais
        source = "en" if DATA_LANGS.get(lang) == "en" else lang
        fixes = {**(SHARED_NAME_FIXES if source in LATIN_LANGS else {}), **NAME_FIXES.get(source, {})}
        cleaned[lang].update({code: name for code, name in fixes.items() if code in cleaned[lang]})
    return cleaned


def retrack(value, project):
    """Rattache les liens Travelpayouts déjà enregistrés au projet actuel."""
    if not project:
        return value
    if isinstance(value, dict):
        return {key: retrack(item, project) for key, item in value.items()}
    if isinstance(value, list):
        return [retrack(item, project) for item in value]
    if isinstance(value, str) and value.startswith("https://tp.media/r?"):
        return re.sub(r"([?&]trs=)[^&]*", lambda m: m.group(1) + str(project), value)
    return value


def load_world(names, project=None):
    """Regroupe les prix mondiaux par ville de départ, si le relevé existe."""
    path = DOCS / "world.json"
    if not path.exists():
        return []
    routes = [r for r in retrack(json.loads(path.read_text()), project)["routes"] if r["price"] <= MAX_ROUTE_PRICE and r["from"] in names and r["to"] in names]
    served = {}
    for route in routes:
        served.setdefault(route["to"], set()).add(route["from"])
    busy = {}
    for route in routes:
        busy[route["from"]] = busy.get(route["from"], 0) + 1
        busy[route["to"]] = busy.get(route["to"], 0) + 1
    codes = sorted(busy)
    kept = json.loads(SLUG_MEMORY.read_text()) if SLUG_MEMORY and SLUG_MEMORY.exists() else {}
    # entre deux villes du même nom, la plus desservie garde le nom simple (« rome », plus « rome-rom ») ;
    # une adresse attribuée ne change plus ensuite
    slugs = unique_slugs([(code, names[code]) for code in sorted(codes, key=lambda c: (-busy[c], c))], kept=kept)
    old = unique_slugs([(code, names[code]) for code in codes], legacy=True)
    WORLD_RENAMES.clear()
    WORLD_RENAMES.update({old[code]: slugs[code] for code in codes if old[code] != slugs[code]})
    if SLUG_MEMORY:
        write(SLUG_MEMORY, json.dumps({**kept, **slugs}, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    origins = {}
    for route in sorted(routes, key=lambda r: r["price"]):
        origin = origins.setdefault(route["from"], {"code": route["from"], "slug": slugs[route["from"]], "routes": [], "pages": []})
        row = {**route, "to_slug": slugs[route["to"]]}
        origin["routes"].append(row)
        if route["to"] in ALWAYS_LISTED or (len(served[route["to"]]) >= POPULAR_ORIGINS and len(origin["pages"]) < ROUTES_PER_ORIGIN):
            origin["pages"].append(row)
    return sorted(origins.values(), key=lambda o: slugs[o["code"]])


def origin_links(p, origins):
    return "".join(
        f'<li><a href="{p.root}depuis/{o["slug"]}/"><span>{e(p.city(o["code"], o["code"]))}</span>'
        f'<span>{p.t("from_price", price=p.euro(o["routes"][0]["price"]))}</span></a></li>'
        for o in origins
    )


def route_path(origin, route):
    return f"depuis/{origin['slug']}/{route['to_slug']}/"


def has_page(p, origin, route):
    return p.lang in FULL_LANGS and any(row["to"] == route["to"] for row in origin["pages"])


def world_row(p, origin, route, label=None):
    name = e(label or p.city(route["to"], route["to"]))
    detail = f'{e(p.day(route["depart"], False))} → {e(p.day(route["back"]))} · {e(p.t("days", count=nights(route)))} · {e(p.stops(route))}'
    outside = f'href="{e(route["link"])}" rel="nofollow sponsored noopener" target="_blank"'
    title = f'<a href="{p.root}{route_path(origin, route)}">{name}</a>' if has_page(p, origin, route) else f'<a {outside}>{name}</a>'
    action = f'<a class="go buy" {outside}>{p.t("check")}</a>'
    return f"""<li class="row"><div class="row-info"><h3>{title}</h3><p>{detail}</p></div><p class="row-price">{p.euro(route['price'])}</p>{action}</li>"""


def barometer_rows(p, pairs):
    return "".join(world_deal(p, origin, route) for origin, route in pairs)


def barometer_page(p, origins, updated):
    title, lead, far, near, zones_title, note, median_label = BAROMETER[p.lang]
    pairs = sorted(((o, r) for o in origins for r in o["routes"]), key=lambda pair: pair[1]["price"])

    def unique(items, limit):
        seen, kept = set(), []
        for origin, route in items:
            if route["to"] not in seen:
                seen.add(route["to"])
                kept.append((origin, route))
            if len(kept) == limit:
                break
        return kept

    def long_haul(pair):
        a, b = p.geo.get(pair[0]["code"]), p.geo.get(pair[1]["to"])
        return bool(a and b and distance_km(a, b) >= 5000)

    by_zone = {}
    for origin, route in pairs:
        by_zone.setdefault(p.zones.get(route["to"], "XX"), []).append(route["price"])
    zone_rows = "".join(
        f'<li><span class="stat">{e(CONTINENTS[p.lang][z])}</span><span>{e(median_label.format(price=p.euro(median(v))))}</span></li>'
        for z, v in sorted(by_zone.items(), key=lambda item: median(item[1])) if z != "XX"
    )
    body = f"""<section class="page wrap">
  <h1>{e(title)}</h1>
  <p class="lead">{e(lead)}</p>
  <h2>{e(far)}</h2>
  <ul class="rows">{barometer_rows(p, unique(filter(long_haul, pairs), 10))}</ul>
  <h2>{e(near)}</h2>
  <ul class="rows">{barometer_rows(p, unique(pairs, 10))}</ul>
  <h2>{e(zones_title)}</h2>
  <ul class="links zones">{zone_rows}</ul>
  <p class="sub">{e(note.format(updated=updated))}</p>
</section>"""
    return layout(p, f"{title} | {p.site['name']}", lead, "barometre/", body, extra=breadcrumbs(p, [(title, "barometre/")]))


def world_deal(p, origin, route):
    name = f'{p.city(origin["code"], origin["code"])} → {p.city(route["to"], route["to"])}'
    detail = f'{e(p.day(route["depart"], False))} → {e(p.day(route["back"]))} · {e(p.t("days", count=nights(route)))} · {e(p.stops(route))}'
    internal = p.lang in FULL_LANGS
    internal = internal and has_page(p, origin, route)
    page = f'{p.root}{route_path(origin, route)}' if internal else e(route["link"])
    extra = "" if internal else ' rel="nofollow sponsored noopener" target="_blank"'
    return f"""<li class="row"><div class="row-info"><h3><a href="{page}"{extra}>{e(name)}</a></h3><p>{detail}</p></div><p class="row-price">{p.euro(route['price'])}</p><a class="go" href="{page}"{extra}>{p.t('see')}</a></li>"""


def world_index(p, origins):
    body = f'<section class="page wrap"><h1>{p.t("world_title")}</h1><p class="lead">{p.t("world_lead")}</p><ul class="links">{origin_links(p, origins)}</ul></section>'
    return layout(p, f"{p.t('world_title')} | {p.site['name']}", p.t("world_lead"), "depuis/", body)


def origin_page(p, origin):
    p = p.priced(origin["code"])
    city = p.city(origin["code"], origin["code"])
    values = {"count": len(origin["routes"]), "price": p.euro(origin["routes"][0]["price"]), "from_city": p.from_city(origin["code"], city)}
    rows = "".join(world_row(p, origin, r) for r in origin["routes"][:HUB_ROWS])
    body = f"""<section class="page wrap">
  <p class="crumb"><a href="{p.root}depuis/">{p.t('nav_world')}</a></p>
  <h1>{e(p.t('hub_title', city=city, from_city=values['from_city']))}</h1>
  <p class="lead">{p.t('hub_lead', **values)}</p>
  <p><a class="go" href="{e(origin['routes'][0]['link'])}" rel="nofollow sponsored noopener" target="_blank">{p.t('check')}</a></p>
  <h2>{p.t('hub_all')}</h2>
  <ul class="rows">{rows}</ul>
</section>"""
    return layout(p, f"{p.t('hub_seo', city=city, from_city=values['from_city'], price=values['price'])} | {p.site['name']}", p.t("hub_meta", city=city, **values), f"depuis/{origin['slug']}/", body,
                  extra=breadcrumbs(p, [(p.t("nav_world"), "depuis/"), (city, f"depuis/{origin['slug']}/")]),
                  photo=origin["code"] if photo_exists(origin["code"]) else "")


def route_page(p, origin, route, origins, updated):
    p = p.priced(origin["code"])
    start, end =p.city(origin["code"], origin["code"]), p.city(route["to"], route["to"])
    title = p.t("route_title", start=start, end=end)
    price = p.euro(route["price"])
    facts = [p.t("route_trip", days=e(p.t("days", count=nights(route))), stops=e(p.stops(route)))]
    here, there = p.geo.get(origin["code"]), p.geo.get(route["to"])
    if here and there:
        km = distance_km(here, there)
        if km >= 150:
            facts.append(p.t("route_dist", km=f"{round(km, -1):,.0f}".replace(",", " "), hours=max(1, round(km / 800 + 0.5))))
        diff = time_difference(here, there, route["depart"])
        if diff:
            facts.append(p.t("route_tz", start=e(start), diff=f"{diff:+g}"))
    reverse = next((o for o in origins if o["code"] == route["to"]), None)
    back = next((r for r in reverse["pages"] if r["to"] == origin["code"]), None) if reverse else None
    if back:
        facts.append(f'<a href="{p.root}{route_path(reverse, back)}">{p.t("route_back", end=e(end), start=e(start), price=p.euro(back["price"]))}</a>')
    facts.append(f'<a href="{p.root}vers/{route["to_slug"]}/">{e(p.t("route_to", end=end))}</a>')
    items = "".join(f"<li>{fact}</li>" for fact in facts)
    others = sorted(
        ((o, r) for o in origins if o["code"] != origin["code"] for r in o["pages"] if r["to"] == route["to"]),
        key=lambda pair: pair[1]["price"],
    )[:6]
    from_others = "".join(
        f'<li><a href="{p.root}{route_path(o, r)}"><span>{e(p.city(o["code"], o["code"]))}</span><span>{p.t("from_price", price=p.euro(r["price"]))}</span></a></li>'
        for o, r in others
    )
    siblings = [r for r in origin["pages"] if r["to"] != route["to"]][:6]
    more = "".join(
        f'<li><a href="{p.root}{route_path(origin, r)}"><span>{e(p.city(r["to"], r["to"]))}</span><span>{p.t("from_price", price=p.euro(r["price"]))}</span></a></li>'
        for r in siblings
    )
    others_block = f'<section class="panel"><h2>{e(p.t("route_others", city=end))}</h2><ul class="links">{from_others}</ul></section>' if others else ""
    more_block = f'<section class="panel"><h2>{e(p.t("route_more", city=start))}</h2><ul class="links">{more}</ul></section>' if siblings else ""
    body = f"""<section class="page wrap">
  <p class="crumb"><a href="{p.root}depuis/">{p.t('nav_world')}</a> › <a href="{p.root}depuis/{origin['slug']}/">{e(start)}</a></p>
  <h1>{e(title)}</h1>
  <p class="lead">{p.t('route_lead', price=price, out=e(p.day(route['depart'], False)), back=e(p.day(route['back'])))}</p>
  <p><a class="go" href="{e(route['link'])}" rel="nofollow sponsored noopener" target="_blank">{p.t('check')}</a></p>
  <section class="panel"><h2>{p.t('route_key')}</h2><ul class="guide">{items}</ul><p class="sub">{p.t('route_note', updated=e(updated))}</p></section>
  <section class="panel"><h2>{e(p.t('stay_title', city=end))}</h2><p class="sub">{p.t('stay_lead')}</p><div class="stays">{stay_links(p, end, route['to'])}</div></section>
  {others_block}
  {more_block}
</section>"""
    return layout(p, f"{p.t('route_seo', start=start, end=end, price=price)} | {p.site['name']}",
                  p.t("route_seo_meta", start=start, end=end, price=price, out=p.day(route["depart"], False), back=p.day(route["back"]),
                      stops=p.stops(route).lower()),
                  route_path(origin, route), body,
                  extra=breadcrumbs(p, [(p.t("nav_world"), "depuis/"), (start, f"depuis/{origin['slug']}/"), (title, route_path(origin, route))]),
                  photo=next((code for code in (route["to"], origin["code"]) if photo_exists(code)), ""))



STAY_ICONS = {
    "hotel": '<path d="M3 18V6m0 8h18v4m0-4v-1a3 3 0 0 0-3-3h-7v4M7.5 11.5h.01"/>',
    "tour": '<path d="M4 8h16v3a2 2 0 0 0 0 3v3H4v-3a2 2 0 0 0 0-3zM14 8v9"/>',
    "car": '<path d="M4 16v-3l2-5h12l2 5v3zM4 13h16M7 16v2M17 16v2"/>',
    "esim": '<path d="M7 3h7l4 4v14H7zM10 12h5v5h-5z"/>',
    "transfer": '<path d="M4 17V7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10zM4 12h16M8 17v2M16 17v2"/>',
    "claim": '<path d="M12 4 3 20h18zM12 10v4M12 17h.01"/>',
}


def klook_hotels_url(p, code=""):
    """Hôtels Klook de la ville si on connaît son numéro Klook, sinon la page hôtels de Klook."""
    lang = KLOOK_LANG.get(p.lang, "en-US")
    value = str(klook_cities().get(code, ""))
    if not value:
        return f"https://www.klook.com/{lang}/hotels/"
    if value[0] in "pd":
        params = {"city_id": "", "stype": "province" if value[0] == "p" else "district", "svalue": value[1:]}
    else:
        params = {"city_id": value, "stype": "city", "svalue": value}
    params.update(adult_num=2, child_num=0, room_num=1)
    return f"https://www.klook.com/{lang}/hotels/searchresult/?{urllib.parse.urlencode(params)}"


def stay_items(p, name, code=""):
    """Liens partenaires, suivis dès que le programme est renseigné dans config.toml."""
    query = urllib.parse.quote(name)
    hotel = klook_hotels_url(p, code)
    code = p.lang if p.lang in PARTNER_LANGS else "en"
    tour = f"https://www.tiqets.com/{code}/search?q={query}"

    def tracked(url, kind):
        program = p.site.get(f"{kind}_program")
        if not program:
            return url
        return radar.partner_link(url, {**p.site, "program": program, "campaign": p.site[f"{kind}_campaign"]})

    claim = f"https://www.airhelp.com/{code}/"
    esim = "https://www.airalo.com/" + ("" if code == "en" else code)
    transfer = f"https://kiwitaxi.com/{code}"
    car = f"https://localrent.com/{code}/"
    return [(tracked(hotel, "hotels"), p.t("stay_hotel"), p.t("stay_hotel_b"), "hotel"),
            (tracked(tour, "tours"), p.t("stay_tour"), p.t("stay_tour_b"), "tour"),
            (tracked(car, "cars"), p.t("stay_car"), p.t("stay_car_b"), "car"),
            (tracked(esim, "esim"), p.t("stay_esim"), p.t("stay_esim_b"), "esim"),
            (tracked(transfer, "transfers"), p.t("stay_transfer"), p.t("stay_transfer_b"), "transfer"),
            (tracked(claim, "claims"), p.t("stay_claim"), p.t("stay_claim_b"), "claim")]


def stay_links(p, name, code=""):
    return "".join(
        f'<a class="stay" href="{e(url)}" rel="nofollow sponsored noopener" target="_blank">'
        f'<svg class="stay-icon" viewBox="0 0 24 24" aria-hidden="true">{STAY_ICONS[icon]}</svg><strong>{title}</strong><span>{text}</span></a>'
        for url, title, text, icon in stay_items(p, name, code)
    )


# « Les incontournables » : barre dépliable sur les pages destinations (activités Klook, chargées au clic),
# avec une photo différente de celle du haut de la page (jamais deux fois la même photo sur une page).
MUSTS_WORDS = {
    "fr": ("À faire sur place", "Les incontournables à {city}", "Visites, musées, spectacles : les activités préférées des voyageurs",
           "Découvrir", "Masquer", "Toutes les activités à {city}", "Billets musées et monuments"),
    "en": ("Things to do", "Top things to do in {city}", "Tours, museums, shows: travellers' favourite activities",
           "Discover", "Hide", "All activities in {city}", "Museum and landmark tickets"),
    "es": ("Qué hacer", "Imprescindibles en {city}", "Visitas, museos, espectáculos: las actividades favoritas de los viajeros",
           "Descubrir", "Ocultar", "Todas las actividades en {city}", "Entradas a museos y monumentos"),
    "de": ("Vor Ort erleben", "Highlights in {city}", "Touren, Museen, Shows: die Lieblingsaktivitäten der Reisenden",
           "Entdecken", "Ausblenden", "Alle Aktivitäten in {city}", "Tickets für Museen und Sehenswürdigkeiten"),
    "it": ("Cosa fare", "Da non perdere a {city}", "Visite, musei, spettacoli: le attività preferite dai viaggiatori",
           "Scopri", "Nascondi", "Tutte le attività a {city}", "Biglietti per musei e monumenti"),
    "pt": ("O que fazer", "Imperdíveis em {city}", "Passeios, museus, shows: as atividades favoritas dos viajantes",
           "Descobrir", "Ocultar", "Todas as atividades em {city}", "Ingressos para museus e monumentos"),
    "nl": ("Te doen", "Must-sees in {city}", "Tours, musea, shows: de favoriete activiteiten van reizigers",
           "Ontdekken", "Verbergen", "Alle activiteiten in {city}", "Tickets voor musea en monumenten"),
    "tr": ("Yapılacaklar", "{city} şehrinde mutlaka yapılacaklar", "Turlar, müzeler, gösteriler: gezginlerin favori aktiviteleri",
           "Keşfet", "Gizle", "{city} şehrindeki tüm aktiviteler", "Müze ve anıt biletleri"),
    "ar": ("ماذا تفعل هناك", "أبرز ما في {city}", "جولات ومتاحف وعروض: الأنشطة المفضلة لدى المسافرين",
           "اكتشف", "إخفاء", "كل الأنشطة في {city}", "تذاكر المتاحف والمعالم"),
    "zh": ("当地玩乐", "{city}必玩", "游览、博物馆、演出：旅行者最爱的活动", "查看", "收起", "{city}全部活动", "博物馆和景点门票"),
    "ko": ("현지 즐길 거리", "{city} 필수 코스", "투어, 박물관, 공연: 여행자들이 사랑하는 액티비티", "보기", "접기", "{city}의 모든 액티비티", "박물관·명소 입장권"),
    "hi": ("घूमने-फिरने की चीज़ें", "{city} में ज़रूर करने लायक़", "टूर, संग्रहालय, शो: यात्रियों की पसंदीदा गतिविधियाँ",
           "देखें", "छिपाएँ", "{city} की सभी गतिविधियाँ", "संग्रहालय और स्मारकों के टिकट"),
    "ru": ("Чем заняться", "{city}: что обязательно посмотреть", "Экскурсии, музеи, шоу: любимые развлечения путешественников",
           "Смотреть", "Скрыть", "Все развлечения: {city}", "Билеты в музеи и к достопримечательностям"),
    "ja": ("現地で楽しむ", "{city}の定番スポット", "ツアー、美術館、ショー：旅行者に人気のアクティビティ",
           "見る", "閉じる", "{city}のすべてのアクティビティ", "美術館・観光名所のチケット"),
}
# Photos choisies à la main quand celle d'Omio montre le même monument que la photo du haut
MUSTS_PHOTOS = {"PAR": "assets/photos/extra/PAR-arc.jpg"}
_MUSTS_OMIO = None


def musts_omio_photos():
    """Photos des destinations fournies par Omio (catalogue du jour), par nom de ville en minuscules."""
    global _MUSTS_OMIO
    if _MUSTS_OMIO is None:
        _MUSTS_OMIO = {}
        for lang in ("fr", "en"):
            path = DOCS / "omio" / f"{lang}.json"
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text())
            except ValueError:
                continue
            for city in data.get("cities", []):
                if len(city) > 2 and city[2]:
                    _MUSTS_OMIO.setdefault(city[1].lower(), data.get("images", "") + city[2])
    return _MUSTS_OMIO


def musts_credits():
    """Crédits des 2es photos (Wikimedia Commons), dans docs/assets/photos/extra/credits.json."""
    path = DOCS / "assets" / "photos" / "extra" / "credits.json"
    return json.loads(path.read_text()) if path.exists() else {}


def musts_photo(p, code, name):
    if code in MUSTS_PHOTOS and (DOCS / MUSTS_PHOTOS[code]).exists():
        return p.base + MUSTS_PHOTOS[code]
    if (DOCS / "assets" / "photos" / "extra" / f"{code}-must.jpg").exists():
        return f"{p.base}assets/photos/extra/{code}-must.jpg"
    photos = musts_omio_photos()
    for label in (name, FR_NAMES.get(code, "")):
        if label and label.lower() in photos:
            return photos[label.lower()]
    return ""


FR_NAMES = {}


TIQETS_LANGS = {"fr", "en", "es", "de", "it", "pt", "nl"}
KLOOK_ATTRACTIONS = {"SGN", "DEL", "BOM", "CNX", "DAD"}  # villes Klook dont la catégorie « attractions » est remplie
KLOOK_SKIP = {"YQB"}  # Klook n'a que des activités de Montréal pour ce numéro de ville
# Affiché derrière le widget : visible seulement si un bloqueur de pub l'empêche de s'afficher
MUSTS_EMPTY = {
    "fr": "Les activités ne s'affichent pas ? Ton bloqueur de pub les masque peut-être : utilise les boutons ci-dessous.",
    "en": "Activities not showing? Your ad blocker may be hiding them: use the buttons below.",
    "es": "¿No ves las actividades? Puede que tu bloqueador de anuncios las oculte: usa los botones de abajo.",
    "de": "Keine Aktivitäten zu sehen? Vielleicht blendet dein Werbeblocker sie aus: nutze die Buttons unten.",
    "it": "Non vedi le attività? Forse il tuo blocco pubblicità le nasconde: usa i pulsanti qui sotto.",
    "pt": "Não vê as atividades? Talvez o seu bloqueador de anúncios as esconda: use os botões abaixo.",
    "nl": "Zie je geen activiteiten? Misschien verbergt je adblocker ze: gebruik de knoppen hieronder.",
    "tr": "Etkinlikler görünmüyor mu? Reklam engelleyicin gizliyor olabilir: aşağıdaki düğmeleri kullan.",
    "ar": "لا تظهر الأنشطة؟ ربما يخفيها مانع الإعلانات: استخدم الأزرار أدناه.",
    "zh": "看不到活动？可能被广告拦截器隐藏了：请使用下方按钮。",
    "ko": "액티비티가 보이지 않나요? 광고 차단기가 숨겼을 수 있어요. 아래 버튼을 이용하세요.",
    "hi": "गतिविधियाँ नहीं दिख रहीं? हो सकता है आपका ऐड ब्लॉकर उन्हें छिपा रहा हो: नीचे दिए बटन इस्तेमाल करें।",
    "ru": "Не видите развлечения? Возможно, их скрывает блокировщик рекламы: воспользуйтесь кнопками ниже.",
    "ja": "アクティビティが表示されませんか？広告ブロッカーが非表示にしている可能性があります。下のボタンをご利用ください。",
}
_TIQETS = None


def tiqets_cities():
    """Numéros de ville Tiqets (fichier officiel relié aux codes du site), voir tiqets_cities.json."""
    global _TIQETS
    if _TIQETS is None:
        path = ROOT / "tiqets_cities.json"
        _TIQETS = {c: v for c, v in json.loads(path.read_text()).items() if not c.startswith("_")} if path.exists() else {}
    return _TIQETS


def musts_block(p, code, name):
    """Barre « Les incontournables » (fermée par défaut) : activités Tiqets dans la langue du site quand la ville
    est chez Tiqets, sinon activités Klook ; rien si aucun des deux ne connaît la ville."""
    klook = "" if code in KLOOK_SKIP else str(klook_cities().get(code, ""))
    tiqets = tiqets_cities().get(code)
    if not tiqets and not klook.isdigit():
        return ""
    w = MUSTS_WORDS.get(p.lang, MUSTS_WORDS["en"])
    if tiqets:
        language = p.lang if p.lang in TIQETS_LANGS else "en"
        widget = (f"https://tpembd.com/content?currency=EUR&trs=597805&shmarker=800338&language={language}&locale={tiqets}"
                  f"&layout=horizontal&cards=4&powered_by=false&campaign_id=89&promo_id=3947")
        kind = "tiqets"
    else:
        # Klook : catégorie 1 (attractions) vide pour la plupart des villes, catégorie 2 (visites) sinon (testé le 10/11/2026)
        category = 1 if code in KLOOK_ATTRACTIONS else 2
        widget = (f"https://tpembd.com/content?currency=EUR&trs=597805&shmarker=800338&locale=en&city_id={klook}"
                  f"&category={category}&amount=3&powered_by=false&campaign_id=137&promo_id=4497")
        kind = "klook"
    lang = KLOOK_LANG.get(p.lang, "en-US")
    all_url = radar.partner_link(f"https://www.klook.com/{lang}/search/result/?query={urllib.parse.quote(name)}",
                                 {**p.site, "program": p.site.get("hotels_program"), "campaign": p.site.get("hotels_campaign")}) \
        if p.site.get("hotels_program") else f"https://www.klook.com/{lang}/search/result/?query={urllib.parse.quote(name)}"
    tiqets_url = stay_items(p, name, code)[1][0]
    photo = musts_photo(p, code, name)
    image = f'<img class="musts-bg" src="{e(photo)}" alt="" loading="lazy">' if photo else ""
    chev = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>')
    return f"""<details class="musts-fold{'' if photo else ' no-photo'}">
    <summary>{image}
      <span><span class="musts-eyebrow">★ {e(w[0])}</span>
        <span class="musts-title">{e(w[1].format(city=name))}</span>
        <span class="musts-sub">{e(w[2])}</span></span>
      <span class="musts-cta"><span class="when-closed">{e(w[3])}</span><span class="when-open">{e(w[4])}</span>{chev}</span></summary>
    <div class="musts-body"><div class="musts-widget {kind}" data-src="{e(widget)}" data-empty="{e(MUSTS_EMPTY.get(p.lang, MUSTS_EMPTY['en']))}"></div>
      <p class="musts-links"><a class="musts-all" href="{e(all_url)}" target="_blank" rel="nofollow sponsored noopener">{e(w[5].format(city=name))} ↗</a>
      <a class="musts-alt" href="{e(tiqets_url)}" target="_blank" rel="nofollow sponsored noopener">{e(w[6])} ↗</a></p></div>
  </details>"""


def guide_block(p, city, months):
    """Repères calculés à partir des prix relevés, sans texte inventé."""
    if len(months) < 2:
        return ""
    ordered = sorted(months.items(), key=lambda item: item[1]["price"])
    low_key, low = ordered[0]
    high_key, high = ordered[-1]
    direct = sum(1 for offer in months.values() if offer.get("stops") == 0)
    name = p.city(city["code"], city["city"])
    points = [
        p.t("guide_best", month=p.month(low_key), price=p.euro(low["price"])),
        p.t("guide_high", month=p.month(high_key), price=p.euro(high["price"])),
    ]
    if direct:
        points.append(p.t("guide_direct", count=direct, total=len(months)))
    items = "".join(f"<li>{e(point)}</li>" for point in points)
    return f'<section class="panel"><h2>{e(p.t("guide_title", city=name))}</h2><ul class="guide">{items}</ul><p class="sub">{p.t("guide_note")}</p></section>'


def merged_history(city):
    days = {}
    for offer in city["offers"]:
        for when, price in offer.get("history", []):
            days[when] = min(price, days.get(when, price))
    return [[when, days[when]] for when in sorted(days)]


def destination_page(p, city, cities):
    best = city["best"]
    months = {}
    for offer in city["offers"]:
        key = offer["depart"][:7]
        if key not in months or offer["price"] < months[key]["price"]:
            months[key] = offer
    rows = "".join(
        f'<tr id="m-{key}"><th scope="row">{e(p.month(key).capitalize())}</th><td>{e(p.day(o["depart"]))} → {e(p.day(o["back"]))}</td>'
        f'<td>{e(p.stops(o))}</td><td class="num">{p.euro(o["price"])}</td>'
        f'<td><a class="go" href="{e(o["link"])}" rel="nofollow sponsored noopener" target="_blank">{p.t("check")}</a></td></tr>'
        for key, o in sorted(months.items())
    )
    history = merged_history(city)
    chart = ""
    if len(history) >= 3:
        data = e(json.dumps(history, separators=(",", ":")))
        chart = f'<section class="panel"><h2>{p.t("history")}</h2><div class="chart" data-history="{data}"></div></section>'
    others = [c for c in cities if c["region"] == city["region"] and c["code"] != city["code"]][:6]
    related = "".join(
        f'<li><a href="{p.root}destinations/{c["slug"]}/"><span>{e(p.city(c["code"], c["city"]))}</span><span>{p.t("from_price", price=p.euro(c["best"]["price"]))}</span></a></li>'
        for c in others
    )
    related_block = f'<section class="panel"><h2>{e(p.t("others", region=p.region(city["region"])))}</h2><ul class="links">{related}</ul></section>' if others else ""
    name = e(p.city(city["code"], city["city"]))
    credits = load_credits()
    cover = ""
    if city["code"] in credits and photo_exists(city["code"]):
        cover = f'<figure class="cover"><img {photo_set(p, city["code"], "(max-width: 1200px) 100vw, 1200px")} alt="{name}"></figure>'
    body = f"""<section class="page wrap">
  <p class="crumb"><a href="{p.root}destinations/">{p.t('nav_places')}</a> › {e(p.region(city['region']))}</p>
  <h1>{e(p.t('dest_title', city=p.city(city['code'], city['city'])))}</h1>
  {cover}
  <p class="lead">{p.t('dest_lead', price=p.euro(best['price']), month=e(p.month(best['depart'][:7])))}</p>
  <aside class="notice"><strong>{p.t('dest_why')}</strong> {p.t('dest_why_b')}</aside>
  {musts_block(p, city['code'], p.city(city['code'], city['city']))}
  <section class="panel"><h2>{p.t('best_month')}</h2>
    <div class="scroll"><table><thead><tr><th scope="col">{p.t('t_month')}</th><th scope="col">{p.t('t_dates')}</th><th scope="col">{p.t('t_stops')}</th><th scope="col" class="num">{p.t('t_price')}</th><th scope="col"><span class="sr">{p.t('t_link')}</span></th></tr></thead><tbody>{rows}</tbody></table></div>
  </section>
  {guide_block(p, city, months)}
  <section class="panel"><h2>{e(p.t('stay_title', city=p.city(city['code'], city['city'])))}</h2><p class="sub">{p.t('stay_lead')}</p><div class="stays">{stay_links(p, p.city(city['code'], city['city']), city['code'])}</div></section>
  {chart}
  {related_block}
</section>"""
    title = f"{p.t('dest_seo', city=p.city(city['code'], city['city']), price=p.euro(best['price']))} | {p.site['name']}"
    return layout(p, title, p.t("dest_meta", city=p.city(city["code"], city["city"])), f"destinations/{city['slug']}/", body)


CUSTOM_PATH = "voyage-sur-mesure/"
CUSTOM_VIDEOS = "sm-lagon,sm-route,sm-dunes,sm-mer"
CUSTOM_STEPS = [
    ("Ton envie", "Destination, dates, budget et ce que tu aimes, en 3 minutes."),
    ("Ton prix", "Une réponse sous 48 h, avec le prix et le contenu de ton plan."),
    ("Ton plan", "Programme jour par jour, vols, quartiers, activités et budget, livré en 3 jours."),
    ("Ta réservation", "Tu réserves toi-même, au prix affiché par les sites. Une retouche est incluse."),
]
CUSTOM_GIVES = [
    "Un programme jour par jour, du matin au soir",
    "Le meilleur moment pour partir, d'après les prix relevés par Eunodia",
    "Les vols à surveiller, avec le lien pour réserver",
    "Le quartier où dormir et des hôtels adaptés à ton budget",
    "Les activités à réserver, et celles à éviter",
    "Comment te déplacer sur place, et quelle eSIM prendre",
    "Un budget total estimé, poste par poste",
    "Une retouche incluse si tu veux changer quelque chose",
]
CUSTOM_PRICES = [("Jusqu'à 7 jours", "30 €"), ("8 à 14 jours", "40 €"), ("Plus long ou plusieurs pays", "Sur devis")]
CUSTOM_TASTES = ["Plage", "Culture", "Nature", "Gastronomie", "Fête", "Aventure", "Détente", "Petit budget"]


def custom_block(p):
    """Encart de l'accueil pour le voyage sur mesure, en français seulement."""
    if p.lang != "fr":
        return ""
    photo = "LIS" if photo_exists("LIS") else ""
    image = f'<img class="hero-img" {photo_set(p, photo, "100vw")} alt="" loading="lazy">' if photo else ""
    steps = "".join(f'<div class="stay"><strong>{e(t)}</strong><span>{e(d)}</span></div>' for t, d in CUSTOM_STEPS)
    return f"""<section class="trip custom" id="sur-mesure" data-videos="{p.base}assets/video/" data-names="{CUSTOM_VIDEOS}">
  {image}
  <div class="trip-in wrap">
    <p class="kicker">Nouveau · voyage sur mesure</p>
    <h2>Je prépare ton voyage pour toi.</h2>
    <p>Tu me dis ce que tu aimes, je te livre un plan complet, jour par jour. Dès 30 €.</p>
    <div class="stays custom-steps">{steps}</div>
    <p><a class="go big" href="{p.root}{CUSTOM_PATH}">Demander mon voyage</a></p>
  </div>
</section>"""


def custom_page(p):
    """Page du service de préparation de voyage (conseil seulement : le client réserve lui-même)."""
    steps = "".join(f'<li><strong>{e(t)}</strong><span>{e(d)}</span></li>' for t, d in CUSTOM_STEPS)
    gives = "".join(f"<li>{e(g)}</li>" for g in CUSTOM_GIVES)
    prices = "".join(f'<li><span>{e(a)}</span><strong>{e(b)}</strong></li>' for a, b in CUSTOM_PRICES)
    tastes = "".join(f'<label class="chip"><input type="checkbox" name="envies" value="{e(t)}"> {e(t)}</label>' for t in CUSTOM_TASTES)
    body = f"""<section class="page wrap">
  <h1>Ton voyage sur mesure</h1>
  <p class="lead">Tu dis ce que tu aimes, tu reçois un plan complet, jour par jour. Tu réserves ensuite toi-même, au prix affiché par les sites.</p>
  <a class="go" href="#demande">Demander mon voyage</a>
  <section class="panel"><h2>Comment ça marche</h2><ol class="custom-flow">{steps}</ol></section>
  <section class="panel custom-two">
    <div><h2>Ce que tu reçois</h2><ul class="custom-gives">{gives}</ul></div>
    <div><h2>Prix</h2><ul class="custom-prices">{prices}</ul>
      <p class="sub">Tu paies seulement après avoir validé le prix, par carte bancaire. Tes vols, hôtels et activités, tu les paies directement aux sites, sans frais en plus.</p></div>
  </section>
  <section class="panel" id="demande"><h2>Ta demande</h2>
    <form class="custom-form" id="custom-form" data-to="contact@eunodia.com" data-endpoint="https://formsubmit.co/ajax/contact@eunodia.com">
      <input class="hp" type="text" name="_honey" tabindex="-1" autocomplete="off" aria-hidden="true">
      <div class="custom-grid">
        <label>Prénom<input id="c-name" name="prenom" autocomplete="given-name" required></label>
        <label>E-mail<input id="c-email" name="email" type="email" autocomplete="email" required></label>
        <label>Où veux-tu aller ?<input id="c-where" name="destination" placeholder="Japon, Mexique… ou « je ne sais pas »" required></label>
        <label>Ville de départ<input id="c-from" name="depart" placeholder="Paris"></label>
        <label>Quand ?<input id="c-when" name="dates" placeholder="Avril 2027, 10 jours" required></label>
        <label>Combien de voyageurs ?<select id="c-pax" name="voyageurs"><option>1</option><option selected>2</option><option>3</option><option>4</option><option>5 ou plus</option></select></label>
        <label>Budget total, vols compris<select id="c-budget" name="budget"><option>Moins de 1 000 €</option><option selected>1 000 à 2 000 €</option><option>2 000 à 4 000 €</option><option>Plus de 4 000 €</option></select></label>
      </div>
      <fieldset class="chips"><legend>Ce que tu aimes</legend>{tastes}</fieldset>
      <label>Ton voyage idéal<textarea id="c-more" name="message" rows="4" placeholder="Rythme, envies, ce que tu veux éviter…"></textarea></label>
      <button class="go big" type="submit">Envoyer ma demande</button>
      <p class="custom-done" id="custom-done" role="status" hidden>Merci, ta demande est bien envoyée ! Je te réponds par e-mail sous 48 h.</p>
      <p class="custom-done" id="custom-fail" role="alert" hidden>L'envoi n'a pas marché. <a href="mailto:contact@eunodia.com">Envoie ta demande par e-mail</a> ou écris à <strong>contact@eunodia.com</strong>.</p>
    </form>
  </section>
  <p class="sub custom-legal">Eunodia propose un service de conseil et de préparation de voyage. Les réservations et paiements des vols, hébergements et activités sont faits par le voyageur, directement auprès des prestataires. Certains liens sont partenaires : Eunodia peut toucher une commission, sans frais pour toi.</p>
</section>"""
    return layout(p, f"Voyage sur mesure | {p.site['name']}",
                  "Un voyage préparé selon tes envies : programme jour par jour, vols, quartiers, activités et budget. Dès 30 €.",
                  CUSTOM_PATH, body, photo="LIS" if photo_exists("LIS") else None)


WHO_PATH = "qui-suis-je/"
WHO = {
    "fr": {"nav": "Qui suis-je ?", "title": "Qui suis-je ?",
           "lead": "Bonjour, moi c'est José, Parisien et fondateur d'Eunodia.",
           "meta": "José, Parisien, diplômé en tourisme et hôtellerie, fondateur d'Eunodia : pourquoi j'ai créé le site.",
           "alt": "José, fondateur d'Eunodia", "job": "Fondateur d'Eunodia",
           "paras": [
               "Le voyage, c'est ma passion. J'ai fait mes études dans le tourisme, jusqu'au master en gestion des activités touristiques et hôtelières à l'IREST, Sorbonne Paris 1. Je parle français, anglais et espagnol, et j'ai des notions d'italien.",
               "Durant mes études en alternance, j'ai découvert les coulisses du voyage : réserver des hébergements pour de grands événements internationaux, organiser des séjours de groupe, reloger des voyageurs à la dernière minute, échanger chaque jour avec des hôtels et des agences de voyage du monde entier. J'y ai appris comment se construisent les prix… et où se cachent les bonnes affaires.",
               "**Pourquoi Eunodia ?** Au départ, je voulais simplement créer un petit outil qui affiche les meilleurs prix de vols. Puis je me suis dit que ce serait vraiment fou de construire un vrai site, pour partager avec tout le monde les bons plans du moment : vols, hôtels, activités. Eunodia est né comme ça.",
               "Ce qui me passionne le plus, c'est de **préparer des voyages sur mesure** : imaginer l'itinéraire, trouver le bon vol et le bon hôtel au bon prix… et voir quelqu'un partir heureux. Parce qu'un voyage réussi, c'est du bonheur, et c'est pour ça que je fais ce métier.",
               "Eunodia est un projet indépendant : **je suis auto-entrepreneur** et je m'occupe du site moi-même. Il est gratuit pour toi : il se rémunère grâce à de petites commissions versées par nos partenaires quand tu réserves, sans aucun frais en plus pour toi.",
           ],
           "contact": "Une question, une envie de voyage ? Écris-moi à {mail} ou retrouve-moi sur Instagram et TikTok {handle}.",
           "go": "Préparer ton voyage avec moi"},
    "en": {"nav": "About me", "title": "About me",
           "lead": "Hi, I'm José, a Parisian and the founder of Eunodia.",
           "meta": "José, from Paris, graduate in tourism and hospitality, founder of Eunodia: why I created the site.",
           "alt": "José, founder of Eunodia", "job": "Founder of Eunodia",
           "paras": [
               "Travel is my passion. I studied tourism up to a master's degree in tourism and hotel management at IREST, Sorbonne Paris 1. I speak French, English and Spanish, plus some Italian.",
               "During my work-study years, I discovered what happens behind the scenes of travel: booking accommodation for major international events, organising group trips, rehousing travellers at the last minute, and working every day with hotels and online travel agencies around the world. That's where I learned how prices are built… and where the real deals hide.",
               "**Why Eunodia?** At first, I just wanted to build a small tool showing the best flight prices. Then I thought it would be amazing to build a real website and share the best deals of the moment with everyone: flights, hotels, activities. That's how Eunodia was born.",
               "What I love most is **planning tailor-made trips**: designing the itinerary, finding the right flight and hotel at the right price… and seeing someone leave happy. A great trip brings happiness, and that's why I do this.",
               "Eunodia is an independent project: **I'm self-employed** and I run the site myself. It's free for you: it earns small commissions from our partners when you book, at no extra cost to you.",
           ],
           "contact": "A question, a trip in mind? Write to me at {mail} or find me on Instagram and TikTok {handle}.",
           "go": "Plan my trip with José"},
    "es": {"nav": "Quién soy", "title": "¿Quién soy?",
           "lead": "Hola, soy José, parisino y fundador de Eunodia.",
           "meta": "José, de París, titulado en turismo y hostelería, fundador de Eunodia: por qué creé el sitio.",
           "alt": "José, fundador de Eunodia", "job": "Fundador de Eunodia",
           "paras": [
               "Viajar es mi pasión. Estudié turismo hasta el máster en gestión de actividades turísticas y hoteleras en el IREST, Sorbona París 1. Hablo francés, inglés y español, y tengo nociones de italiano.",
               "Durante mis estudios en alternancia, descubrí los entresijos del mundo del viaje: reservando alojamientos para grandes eventos internacionales, organizando viajes de grupo, recolocando viajeros a última hora y trabajando a diario con hoteles y agencias de viajes en línea de todo el mundo. Ahí aprendí cómo se forman los precios… y dónde se esconden las gangas.",
               "**¿Por qué Eunodia?** Al principio solo quería crear una pequeña herramienta con los mejores precios de vuelos. Luego pensé que sería increíble construir un sitio de verdad para compartir con todo el mundo las mejores ofertas del momento: vuelos, hoteles, actividades. Así nació Eunodia.",
               "Lo que más me apasiona es **preparar viajes a medida**: imaginar el itinerario, encontrar el vuelo y el hotel adecuados al mejor precio… y ver a alguien irse feliz. Un buen viaje da felicidad, y por eso hago este trabajo.",
               "Eunodia es un proyecto independiente: **soy autónomo** y gestiono el sitio yo mismo. Es gratis para ti: se financia con pequeñas comisiones de nuestros socios cuando reservas, sin ningún coste extra para ti.",
           ],
           "contact": "¿Una pregunta o un viaje en mente? Escríbeme a {mail} o encuéntrame en Instagram y TikTok {handle}.",
           "go": "Preparar mi viaje con José"},
}

WHO.update({
    "de": {"nav": "Über mich", "title": "Über mich",
           "lead": "Hallo, ich bin José, Pariser und Gründer von Eunodia.",
           "meta": "José aus Paris, Tourismus-Absolvent und Gründer von Eunodia: warum ich die Seite gegründet habe.",
           "alt": "José, Gründer von Eunodia", "job": "Gründer von Eunodia",
           "paras": [
               "Reisen ist meine Leidenschaft. Ich habe Tourismus studiert, bis zum Master in Tourismus- und Hotelmanagement am IREST der Sorbonne Paris 1. Ich spreche Französisch, Englisch und Spanisch und habe Grundkenntnisse in Italienisch.",
               "Während meines dualen Studiums habe ich hinter die Kulissen des Reisens geblickt: Unterkünfte für große internationale Events buchen, Gruppenreisen organisieren, Reisende in letzter Minute umbuchen und täglich mit Hotels und Online-Reisebüros auf der ganzen Welt zusammenarbeiten. Dort habe ich gelernt, wie Preise entstehen … und wo sich die echten Schnäppchen verstecken.",
               "**Warum Eunodia?** Anfangs wollte ich nur ein kleines Tool bauen, das die besten Flugpreise anzeigt. Dann dachte ich mir, es wäre großartig, eine richtige Website zu bauen und die besten Angebote des Moments mit allen zu teilen: Flüge, Hotels, Aktivitäten. So ist Eunodia entstanden.",
               "Am meisten begeistert es mich, **maßgeschneiderte Reisen zu planen**: die Route entwerfen, den richtigen Flug und das richtige Hotel zum richtigen Preis finden … und jemanden glücklich abreisen sehen. Eine gelungene Reise macht glücklich, und genau deshalb mache ich diese Arbeit.",
               "Eunodia ist ein unabhängiges Projekt: **Ich bin selbstständig** und betreibe die Website selbst. Für dich ist sie kostenlos: Sie finanziert sich über kleine Provisionen unserer Partner, wenn du buchst, ohne Mehrkosten für dich.",
           ],
           "contact": "Eine Frage oder eine Reiseidee? Schreib mir an {mail} oder finde mich auf Instagram und TikTok {handle}.",
           "go": "Meine Reise mit José planen"},
    "it": {"nav": "Chi sono", "title": "Chi sono",
           "lead": "Ciao, sono José, parigino e fondatore di Eunodia.",
           "meta": "José, di Parigi, laureato in turismo e fondatore di Eunodia: perché ho creato il sito.",
           "alt": "José, fondatore di Eunodia", "job": "Fondatore di Eunodia",
           "paras": [
               "Viaggiare è la mia passione. Ho studiato turismo fino al master in gestione delle attività turistiche e alberghiere all'IREST, Sorbona Parigi 1. Parlo francese, inglese e spagnolo, e ho qualche nozione di italiano.",
               "Durante i miei studi in alternanza scuola-lavoro ho scoperto il dietro le quinte dei viaggi: prenotare alloggi per grandi eventi internazionali, organizzare viaggi di gruppo, ricollocare viaggiatori all'ultimo minuto e lavorare ogni giorno con hotel e agenzie di viaggio online di tutto il mondo. Lì ho imparato come si formano i prezzi… e dove si nascondono i veri affari.",
               "**Perché Eunodia?** All'inizio volevo solo creare un piccolo strumento che mostrasse i migliori prezzi dei voli. Poi ho pensato che sarebbe stato fantastico costruire un vero sito per condividere con tutti le migliori offerte del momento: voli, hotel, attività. Così è nata Eunodia.",
               "Ciò che mi appassiona di più è **organizzare viaggi su misura**: immaginare l'itinerario, trovare il volo e l'hotel giusti al prezzo giusto… e vedere qualcuno partire felice. Un viaggio riuscito regala felicità, ed è per questo che faccio questo lavoro.",
               "Eunodia è un progetto indipendente: **sono un lavoratore autonomo** e gestisco il sito da solo. Per te è gratuito: si sostiene con piccole commissioni dei nostri partner quando prenoti, senza alcun costo aggiuntivo per te.",
           ],
           "contact": "Una domanda, un viaggio in mente? Scrivimi a {mail} o trovami su Instagram e TikTok {handle}.",
           "go": "Organizza il mio viaggio con José"},
    "pt": {"nav": "Quem sou eu", "title": "Quem sou eu?",
           "lead": "Olá, eu sou José, parisiense e fundador da Eunodia.",
           "meta": "José, de Paris, formado em turismo e fundador da Eunodia: por que criei o site.",
           "alt": "José, fundador da Eunodia", "job": "Fundador da Eunodia",
           "paras": [
               "Viajar é a minha paixão. Estudei turismo até o mestrado em gestão de atividades turísticas e hoteleiras no IREST, Sorbonne Paris 1. Falo francês, inglês e espanhol, e tenho noções de italiano.",
               "Durante meus estudos em regime de alternância, descobri os bastidores das viagens: reservar hospedagens para grandes eventos internacionais, organizar viagens em grupo, realocar viajantes de última hora e trabalhar todos os dias com hotéis e agências de viagem online do mundo inteiro. Foi ali que aprendi como os preços são formados… e onde se escondem as boas ofertas.",
               "**Por que a Eunodia?** No começo, eu só queria criar uma pequena ferramenta que mostrasse os melhores preços de voos. Depois pensei que seria incrível construir um site de verdade para compartilhar com todo mundo as melhores ofertas do momento: voos, hotéis, atividades. Foi assim que a Eunodia nasceu.",
               "O que mais me apaixona é **preparar viagens sob medida**: imaginar o roteiro, encontrar o voo e o hotel certos pelo preço certo… e ver alguém partir feliz. Uma viagem bem-sucedida traz felicidade, e é por isso que faço este trabalho.",
               "A Eunodia é um projeto independente: **sou trabalhador autônomo** e cuido do site sozinho. Para você, é gratuito: o site é remunerado por pequenas comissões dos nossos parceiros quando você reserva, sem nenhum custo extra para você.",
           ],
           "contact": "Uma pergunta, uma vontade de viajar? Escreva para {mail} ou me encontre no Instagram e no TikTok {handle}.",
           "go": "Preparar minha viagem com José"},
    "nl": {"nav": "Over mij", "title": "Over mij",
           "lead": "Hoi, ik ben José, Parijzenaar en oprichter van Eunodia.",
           "meta": "José uit Parijs, afgestudeerd in toerisme en oprichter van Eunodia: waarom ik de site heb gemaakt.",
           "alt": "José, oprichter van Eunodia", "job": "Oprichter van Eunodia",
           "paras": [
               "Reizen is mijn passie. Ik heb toerisme gestudeerd, tot en met een master in het beheer van toeristische en hotelactiviteiten aan het IREST, Sorbonne Paris 1. Ik spreek Frans, Engels en Spaans, en een beetje Italiaans.",
               "Tijdens mijn duale studie ontdekte ik wat er achter de schermen van reizen gebeurt: accommodaties boeken voor grote internationale evenementen, groepsreizen organiseren, reizigers op het laatste moment herplaatsen en elke dag samenwerken met hotels en online reisbureaus over de hele wereld. Daar leerde ik hoe prijzen tot stand komen… en waar de echte koopjes zich verstoppen.",
               "**Waarom Eunodia?** In het begin wilde ik alleen een kleine tool maken die de beste vliegprijzen toont. Toen dacht ik dat het geweldig zou zijn om een echte website te bouwen en de beste deals van het moment met iedereen te delen: vluchten, hotels, activiteiten. Zo is Eunodia ontstaan.",
               "Waar ik het meest van hou, is **reizen op maat plannen**: de route bedenken, de juiste vlucht en het juiste hotel tegen de juiste prijs vinden… en iemand blij zien vertrekken. Een geslaagde reis maakt mensen gelukkig, en daarom doe ik dit werk.",
               "Eunodia is een onafhankelijk project: **ik ben zelfstandig ondernemer** en beheer de site zelf. Voor jou is hij gratis: hij verdient kleine commissies van onze partners als je boekt, zonder extra kosten voor jou.",
           ],
           "contact": "Een vraag of een reisidee? Mail me op {mail} of vind me op Instagram en TikTok {handle}.",
           "go": "Mijn reis plannen met José"},
    "tr": {"nav": "Hakkımda", "title": "Hakkımda",
           "lead": "Merhaba, ben José; Parisliyim ve Eunodia'nın kurucusuyum.",
           "meta": "Parisli, turizm mezunu ve Eunodia'nın kurucusu José: siteyi neden kurdum.",
           "alt": "Eunodia'nın kurucusu José", "job": "Eunodia'nın kurucusu",
           "paras": [
               "Seyahat benim tutkum. Turizm alanında okudum ve IREST, Sorbonne Paris 1'de turizm ve otel işletmeciliği yüksek lisansını tamamladım. Fransızca, İngilizce ve İspanyolca konuşuyorum; biraz da İtalyanca biliyorum.",
               "Çalışarak okuduğum yıllarda seyahatin perde arkasını keşfettim: büyük uluslararası etkinlikler için konaklama ayırtmak, grup seyahatleri düzenlemek, yolcuları son dakikada başka otellere yerleştirmek ve her gün dünyanın dört bir yanındaki otellerle ve çevrim içi seyahat acenteleriyle çalışmak. Fiyatların nasıl oluştuğunu… ve gerçek fırsatların nerede saklandığını orada öğrendim.",
               "**Neden Eunodia?** Başta sadece en iyi uçak bileti fiyatlarını gösteren küçük bir araç yapmak istiyordum. Sonra, anın en iyi fırsatlarını herkesle paylaşan gerçek bir site kurmanın harika olacağını düşündüm: uçuşlar, oteller, aktiviteler. Eunodia böyle doğdu.",
               "Beni en çok heyecanlandıran şey **kişiye özel seyahatler hazırlamak**: rotayı tasarlamak, doğru uçuşu ve doğru oteli doğru fiyata bulmak… ve birinin mutlu bir şekilde yola çıktığını görmek. İyi bir seyahat mutluluk getirir; bu işi bu yüzden yapıyorum.",
               "Eunodia bağımsız bir projedir: **serbest çalışan bir girişimciyim** ve siteyi kendim yönetiyorum. Site sizin için ücretsizdir: rezervasyon yaptığınızda iş ortaklarımızdan küçük komisyonlar alır, size hiçbir ek maliyeti yoktur.",
           ],
           "contact": "Bir sorunuz ya da bir seyahat fikriniz mi var? Bana {mail} adresinden yazın ya da Instagram ve TikTok'ta {handle} hesabından ulaşın.",
           "go": "Seyahatimi José ile planla"},
    "ar": {"nav": "من أنا", "title": "من أنا؟",
           "lead": "مرحبًا، أنا خوسيه لويس كاردوزو بينتوس، من باريس ومؤسس Eunodia.",
           "meta": "خوسيه لويس كاردوزو بينتوس من باريس، خريج السياحة ومؤسس Eunodia: لماذا أنشأت الموقع.",
           "alt": "خوسيه لويس كاردوزو بينتوس، مؤسس Eunodia", "job": "مؤسس Eunodia",
           "paras": [
               "السفر هو شغفي. درست السياحة حتى الماجستير في إدارة الأنشطة السياحية والفندقية في معهد IREST بجامعة السوربون باريس 1. أتحدث الفرنسية والإنجليزية والإسبانية، ولدي معرفة بسيطة بالإيطالية.",
               "خلال دراستي بنظام التناوب بين الدراسة والعمل، اكتشفت ما يحدث خلف كواليس السفر: حجز أماكن الإقامة لفعاليات دولية كبرى، وتنظيم الرحلات الجماعية، وإعادة إسكان المسافرين في اللحظة الأخيرة، والتعامل يوميًا مع فنادق ووكالات سفر إلكترونية من جميع أنحاء العالم. هناك تعلّمت كيف تتشكّل الأسعار… وأين تختبئ أفضل العروض.",
               "**لماذا Eunodia؟** في البداية، أردت فقط إنشاء أداة صغيرة تعرض أفضل أسعار الرحلات الجوية. ثم فكّرت أنه سيكون رائعًا بناء موقع حقيقي لمشاركة أفضل عروض اللحظة مع الجميع: رحلات جوية، فنادق، أنشطة. هكذا وُلدت Eunodia.",
               "أكثر ما يشغفني هو **تحضير رحلات مصمّمة حسب الطلب**: تخيّل خط الرحلة، وإيجاد الرحلة والفندق المناسبين بالسعر المناسب… ثم رؤية شخص ينطلق سعيدًا. الرحلة الناجحة تجلب السعادة، ولهذا أقوم بهذا العمل.",
               "Eunodia مشروع مستقل: **أعمل لحسابي الخاص** وأدير الموقع بنفسي. الموقع مجاني لك: يحصل على عمولات صغيرة من شركائنا عندما تحجز، دون أي تكلفة إضافية عليك.",
           ],
           "contact": "لديك سؤال أو فكرة رحلة؟ راسلني على {mail} أو تابعني على إنستغرام وتيك توك {handle}.",
           "go": "خطّط رحلتي مع خوسيه لويس"},
    "zh": {"nav": "关于我", "title": "关于我",
           "lead": "你好，我是 José，巴黎人，Eunodia 的创始人。",
           "meta": "来自巴黎的 José，旅游专业毕业，Eunodia 创始人：我为什么创建这个网站。",
           "alt": "Eunodia 创始人 José", "job": "Eunodia 创始人",
           "paras": [
               "旅行是我的热爱。我一直在学习旅游专业，并在巴黎第一大学（索邦）IREST 获得了旅游与酒店管理硕士学位。我会说法语、英语和西班牙语，也懂一点意大利语。",
               "在工学交替的学习期间，我了解了旅行行业的幕后：为大型国际活动预订住宿、组织团体旅行、在最后一刻为旅客重新安排酒店，并每天与世界各地的酒店和在线旅行社打交道。正是在那里，我学会了价格是如何形成的……以及真正的好价藏在哪里。",
               "**为什么创建 Eunodia？** 起初，我只是想做一个显示最低机票价格的小工具。后来我觉得，建一个真正的网站，把当下最好的优惠分享给所有人，会更有意思：机票、酒店、活动。Eunodia 就这样诞生了。",
               "我最热爱的是**定制旅行**：设计行程，以合适的价格找到合适的航班和酒店……然后看着别人开心地出发。一次成功的旅行能带来幸福，这就是我做这份工作的原因。",
               "Eunodia 是一个独立项目：**我是个体经营者**，网站由我亲自运营。网站对你免费：当你预订时，我们的合作伙伴会支付少量佣金，你无需支付任何额外费用。",
           ],
           "contact": "有问题或旅行想法？请发邮件至 {mail}，或在 Instagram 和 TikTok 上关注 {handle}。",
           "go": "和 José 一起规划我的旅行"},
    "ko": {"nav": "소개", "title": "저를 소개합니다",
           "lead": "안녕하세요, 파리 출신이자 Eunodia의 창립자인 José입니다.",
           "meta": "파리 출신, 관광학 전공, Eunodia 창립자 José: 제가 이 사이트를 만든 이유.",
           "alt": "Eunodia 창립자 José", "job": "Eunodia 창립자",
           "paras": [
               "여행은 제 열정입니다. 관광학을 공부했고, 소르본 파리 1대학 IREST에서 관광·호텔 경영 석사 과정을 마쳤습니다. 프랑스어, 영어, 스페인어를 할 수 있고 이탈리아어도 조금 합니다.",
               "일과 학업을 병행하던 시절, 여행업계의 뒷무대를 경험했습니다. 대형 국제 행사를 위한 숙소 예약, 단체 여행 기획, 마지막 순간의 숙소 재배정, 그리고 전 세계 호텔 및 온라인 여행사와의 매일같은 협업까지요. 그곳에서 가격이 어떻게 정해지는지… 그리고 진짜 특가가 어디에 숨어 있는지 배웠습니다.",
               "**왜 Eunodia인가요?** 처음에는 최저 항공권 가격을 보여주는 작은 도구를 만들고 싶었을 뿐이었습니다. 그러다 지금 가장 좋은 특가를 모두와 나누는 진짜 웹사이트를 만들면 정말 멋지겠다고 생각했습니다. 항공권, 호텔, 액티비티까지요. 그렇게 Eunodia가 탄생했습니다.",
               "제가 가장 좋아하는 일은 **맞춤 여행을 준비하는 것**입니다. 일정을 짜고, 알맞은 항공편과 호텔을 알맞은 가격에 찾고… 누군가가 행복하게 떠나는 모습을 보는 것이죠. 좋은 여행은 행복을 줍니다. 그래서 저는 이 일을 합니다.",
               "Eunodia는 독립 프로젝트입니다. **저는 1인 자영업자**이며 사이트를 직접 운영합니다. 사이트는 무료입니다. 예약하시면 파트너사로부터 소정의 수수료를 받으며, 추가 비용은 전혀 없습니다.",
           ],
           "contact": "궁금한 점이나 여행 계획이 있으신가요? {mail}로 메일을 보내시거나 Instagram과 TikTok {handle}에서 만나보세요.",
           "go": "José와 여행 계획하기"},
    "hi": {"nav": "मेरे बारे में", "title": "मेरे बारे में",
           "lead": "नमस्ते, मैं José हूँ, पेरिस से, और Eunodia का संस्थापक।",
           "meta": "José, पेरिस से, पर्यटन और होटल प्रबंधन में स्नातक, Eunodia के संस्थापक: मैंने यह साइट क्यों बनाई।",
           "alt": "José, Eunodia के संस्थापक", "job": "Eunodia के संस्थापक",
           "paras": [
               "यात्रा मेरा जुनून है। मैंने पर्यटन की पढ़ाई की, IREST, सोरबोन पेरिस 1 से पर्यटन और होटल प्रबंधन में मास्टर डिग्री तक। मैं फ़्रेंच, अंग्रेज़ी और स्पेनिश बोलता हूँ, और थोड़ी इतालवी भी।",
               "पढ़ाई के साथ काम करते हुए मैंने यात्रा की दुनिया को पर्दे के पीछे से देखा: बड़े अंतरराष्ट्रीय आयोजनों के लिए ठहरने की बुकिंग, ग्रुप यात्राओं का आयोजन, आख़िरी समय पर यात्रियों के लिए नई जगह ढूँढना, और दुनिया भर के होटलों और ऑनलाइन ट्रैवल एजेंसियों के साथ रोज़ काम करना। वहीं मैंने सीखा कि कीमतें कैसे बनती हैं… और असली ऑफ़र कहाँ छिपे होते हैं।",
               "**Eunodia क्यों?** शुरुआत में मैं बस उड़ानों की सबसे अच्छी कीमतें दिखाने वाला एक छोटा-सा टूल बनाना चाहता था। फिर मुझे लगा कि एक असली वेबसाइट बनाकर सबके साथ इस समय के सबसे अच्छे ऑफ़र बाँटना कमाल होगा: उड़ानें, होटल, गतिविधियाँ। ऐसे Eunodia का जन्म हुआ।",
               "मुझे सबसे ज़्यादा पसंद है **आपकी पसंद के मुताबिक़ यात्राएँ तैयार करना**: यात्रा का कार्यक्रम बनाना, सही कीमत पर सही उड़ान और होटल ढूँढना… और किसी को ख़ुशी-ख़ुशी रवाना होते देखना। एक अच्छी यात्रा ख़ुशी देती है, और इसीलिए मैं यह करता हूँ।",
               "Eunodia एक स्वतंत्र प्रोजेक्ट है: **मैं स्व-रोज़गार हूँ** और साइट ख़ुद चलाता हूँ। यह आपके लिए मुफ़्त है: जब आप बुक करते हैं, तो इसे हमारे साझेदारों से छोटा कमीशन मिलता है, आपको कोई अतिरिक्त ख़र्च नहीं।",
           ],
           "contact": "कोई सवाल, कोई यात्रा का इरादा? मुझे {mail} पर लिखें या Instagram और TikTok पर {handle} पर मिलें।",
           "go": "José के साथ अपनी यात्रा की योजना बनाएँ"},
    "ru": {"nav": "Обо мне", "title": "Обо мне",
           "lead": "Здравствуйте! Меня зовут Хосе, я из Парижа и основал Eunodia.",
           "meta": "Хосе из Парижа, выпускник программы по туризму и гостиничному делу, основатель Eunodia: зачем я создал сайт.",
           "alt": "Хосе, основатель Eunodia", "job": "Основатель Eunodia",
           "paras": [
               "Путешествия — моя страсть. Я изучал туризм вплоть до магистратуры по управлению туризмом и гостиничным бизнесом в IREST (Сорбонна, Париж 1). Говорю на французском, английском и испанском, немного знаю итальянский.",
               "Во время учёбы с практикой я увидел мир путешествий изнутри: бронировал жильё для крупных международных мероприятий, организовывал групповые поездки, в последний момент переселял путешественников и каждый день работал с отелями и онлайн-турагентствами по всему миру. Там я понял, как складываются цены… и где прячутся настоящие выгодные предложения.",
               "**Почему Eunodia?** Сначала я хотел сделать небольшой инструмент с лучшими ценами на авиабилеты. Потом подумал, что было бы здорово создать настоящий сайт и делиться со всеми лучшими предложениями момента: авиабилеты, отели, развлечения. Так появилась Eunodia.",
               "Больше всего я люблю **подбирать индивидуальные путешествия**: продумывать маршрут, находить подходящий рейс и отель по хорошей цене… и видеть, как человек уезжает счастливым. Хорошее путешествие приносит счастье, поэтому я этим и занимаюсь.",
               "Eunodia — независимый проект: **я работаю на себя** и веду сайт сам. Для вас это бесплатно: сайт получает небольшие комиссии от партнёров, когда вы бронируете, без дополнительных затрат для вас.",
           ],
           "contact": "Есть вопрос или мечтаете о поездке? Напишите мне на {mail} или найдите меня в Instagram и TikTok: {handle}.",
           "go": "Спланировать поездку с Хосе"},
    "ja": {"nav": "運営者について", "title": "運営者について",
           "lead": "こんにちは、パリ出身のホセです。Eunodiaを立ち上げました。",
           "meta": "パリ出身、観光・ホテル経営を学んだEunodia創設者のホセが、このサイトを作った理由。",
           "alt": "ホセ（Eunodia創設者）", "job": "Eunodia創設者",
           "paras": [
               "旅は私の情熱です。パリ第1大学（ソルボンヌ）のIRESTで、観光・ホテル経営の修士課程まで学びました。フランス語、英語、スペイン語を話し、イタリア語も少しできます。",
               "働きながら学ぶ中で、旅行業界の裏側を知りました。大規模な国際イベントの宿泊手配、団体旅行の企画、直前の宿泊先の振り替え、そして世界中のホテルやオンライン旅行会社との日々のやり取り。そこで、価格がどう決まるのか…そして本当のお得がどこに隠れているのかを学びました。",
               "**なぜEunodia？** 最初は、航空券の最安値を表示する小さなツールを作りたかっただけでした。そのうち、本格的なサイトを作って、航空券・ホテル・アクティビティなど今いちばんお得な情報をみんなと共有できたら素敵だと思うようになりました。こうしてEunodiaが生まれました。",
               "いちばん好きなのは**オーダーメイドの旅を考えること**です。旅程を組み、ちょうどいい価格のフライトとホテルを見つけ…そして誰かが笑顔で旅立つのを見ること。いい旅は幸せをくれる。だから私はこの仕事をしています。",
               "Eunodiaは独立したプロジェクトです。**私は個人事業主**として、ひとりでサイトを運営しています。ご利用は無料です。ご予約時にパートナーから小さな手数料を受け取りますが、お客様の追加負担はありません。",
           ],
           "contact": "ご質問や旅のご相談は、{mail}までメールいただくか、InstagramとTikTok {handle} でどうぞ。",
           "go": "ホセと旅を計画する"},
})


def who_page(p):
    """Page « Qui suis-je ? » : le fondateur, son parcours et pourquoi Eunodia existe."""
    w = WHO.get(p.lang, WHO["en"])
    bold = lambda text: re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", e(text))
    handle = f"@{p.site['instagram']}" if p.site.get("instagram") else ""
    links = social_profiles(p.site)
    social = " / ".join(f'<a href="{e(url)}" rel="me noopener" target="_blank">{name}</a>' for name, url, _ in links)
    contact = e(w["contact"]).replace("{mail}", '<a href="mailto:contact@eunodia.com">contact@eunodia.com</a>').replace("{handle}", f"{e(handle)} ({social})" if social else "")
    paras = "".join(f"<p>{bold(t)}</p>" for t in w["paras"])
    photo = f"{p.base}assets/jose-luis.jpg"
    person = schema_tag({"@context": "https://schema.org", "@type": "Person", "name": "José",
                         "jobTitle": w["job"], "image": f"{p.site['url']}assets/jose-luis.jpg", "homeLocation": "Paris",
                         "worksFor": {"@type": "Organization", "name": p.site["name"], "url": p.site["url"]},
                         "sameAs": [url for _, url, _ in links]})
    body = f"""<section class="page wrap">
  <h1>{e(w['title'])}</h1>
  <p class="lead">{e(w['lead'])}</p>
  <div class="who">
    <img class="who-photo" src="{photo}" width="800" height="1000" alt="{e(w['alt'])}">
    <div class="who-text">
      {paras}
      <p class="who-contact">{contact}</p>
      <a class="search-go" href="{p.site['root']}{CUSTOM_PATH}">{e(w['go'])}</a>
    </div>
  </div>
</section>{person}"""
    return layout(p, f"{w['title']} | {p.site['name']}", w["meta"], WHO_PATH, body, photo="PAR" if photo_exists("PAR") else None)


def about_page(p):
    items = "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in TEXT[p.lang]["faq"])
    body = f'<section class="page wrap narrow"><h1>{p.t("info_title")}</h1><p class="lead">{p.t("info_lead")}</p><div class="faq">{items}</div><p class="info-contact"><a href="mailto:contact@eunodia.com">contact@eunodia.com</a></p><a class="search-go" href="{p.root}">{p.t("info_go")}</a></section>'
    return layout(p, f"{p.t('info_title')} | {p.site['name']}", p.t("info_meta"), "a-propos/", body, photo=INFO_PHOTO if photo_exists(INFO_PHOTO) else None)


def credits_page(p):
    credits = load_credits()
    rows = "".join(
        f'<li><strong>{e(p.city(code, credit["city"]))}</strong><br>{photo_credit(p, credit)}</li>'
        for code, credit in sorted(credits.items(), key=lambda item: item[1]["city"]) if photo_exists(code)
    )
    rows += "".join(
        f'<li><strong>{e(p.city(code, credit["city"]))} (2)</strong><br>{photo_credit(p, credit)}</li>'
        for code, credit in sorted(musts_credits().items(), key=lambda item: item[1]["city"])
        if (DOCS / "assets" / "photos" / "extra" / f"{code}-must.jpg").exists()
    )
    if photo_exists(WORLD_PHOTO):
        rows += f'<li><strong>{e(WORLD_CREDIT["city"])}</strong><br>{photo_credit(p, WORLD_CREDIT)}</li>'
    if photo_exists(INFO_PHOTO):
        rows += f'<li><strong>{e(INFO_CREDIT["city"])}</strong><br>{photo_credit(p, INFO_CREDIT)}</li>'
    video_path = DOCS / "assets" / "video" / "credit.json"
    if video_path.exists():
        video = json.loads(video_path.read_text())
        rows += "".join(
            f'<li><strong>Video</strong><br><a href="{e(item["source"])}" rel="noopener">{e(item["artist"])}</a>, '
            f'<a href="{e(item["license_url"])}" rel="noopener">{e(item["license"])}</a></li>'
            for item in video
        )
    body = f'<section class="page wrap narrow"><h1>{p.t("credits")}</h1><p class="lead">{p.t("credits_lead")}</p><ul class="credit-list">{rows}</ul></section>'
    return layout(p, f"{p.t('credits')} | {p.site['name']}", p.t("credits_lead"), "credits/", body)


LEGAL_PATH = "mentions-legales/"
MAIL = '<a href="mailto:contact@eunodia.com">contact@eunodia.com</a>'
LEGAL = {
    "fr": {
        "nav": "Mentions légales et confidentialité", "title": "Mentions légales et confidentialité",
        "lead": "Qui édite Eunodia, où le site est hébergé et comment tes données sont traitées.",
        "updated": "Dernière mise à jour : 13 novembre 2026.",
        "sections": [
            ("Éditeur du site", [f"Eunodia est un site édité à titre professionnel par un entrepreneur individuel immatriculé en France. Contact : {MAIL}.",
                                 "Le directeur de la publication est l'éditeur du site."]),
            ("Hébergement", ["Le site est hébergé par GitHub, Inc. (GitHub Pages), 88 Colin P. Kelly Jr. Street, San Francisco, CA 94107, États-Unis."]),
            ("Ce que fait Eunodia", ["Eunodia compare des prix de vols et d'autres services de voyage trouvés chez des partenaires. Eunodia ne vend pas de billets : tu réserves chez la compagnie ou l'agence, au prix qu'elle affiche.",
                                     "Certains liens sont des liens d'affiliation : si tu réserves après avoir cliqué, Eunodia peut toucher une commission, sans frais supplémentaires pour toi.",
                                     "Les prix sont indicatifs et peuvent changer vite. Vérifie toujours le prix final, les bagages et les conditions avant de payer."]),
            ("Propriété intellectuelle", ["Les textes et la mise en page d'Eunodia sont protégés. Les photos viennent de Wikimedia Commons, sous licences libres : leurs auteurs et leurs licences sont listés sur la page <a href=\"{root}credits/\">Crédits photos</a>. Les marques citées appartiennent à leurs propriétaires."]),
            ("Données personnelles", [f"Le responsable du traitement est l'éditeur du site, joignable à {MAIL}. Eunodia ne vend pas tes données.",
                                      "<strong>Newsletter.</strong> Ton adresse e-mail sert seulement à t'envoyer la newsletter. Elle est gérée par Brevo, qui l'héberge pour Eunodia. Tu peux te désinscrire à tout moment avec le lien en bas de chaque e-mail, et elle est gardée tant que tu restes inscrit.",
                                      "<strong>Voyage sur mesure.</strong> Ton prénom, ton e-mail, ta destination, tes dates, ton budget et ton message servent seulement à te répondre et à préparer ton voyage. Le formulaire est transmis par le service FormSubmit. Ces informations sont gardées le temps de traiter ta demande, puis le temps imposé par la loi.",
                                      "<strong>Mesure d'audience.</strong> Eunodia utilise Cloudflare Web Analytics pour compter les visites. D'après Cloudflare, cet outil ne dépose pas de cookie et ne suit pas les visiteurs d'un site à l'autre."]),
            ("Cookies et partenaires", ["Le site garde ton choix de langue le temps de ta visite et dépose quelques cookies techniques nécessaires au moteur de recherche de vols (fourni par Travelpayouts).",
                                        "Quand tu cliques sur un lien partenaire (par exemple Aviasales, Klook ou Omio), le site du partenaire peut déposer ses propres cookies, soumis à sa propre politique de confidentialité."]),
            ("Tes droits", [f"Tu peux demander l'accès à tes données, leur correction ou leur suppression, ou t'opposer à leur utilisation, en écrivant à {MAIL}. Tu peux aussi saisir la CNIL (cnil.fr)."]),
        ],
    },
    "en": {
        "nav": "Legal notice & privacy", "title": "Legal notice & privacy",
        "lead": "Who publishes Eunodia, where the site is hosted and how your data is handled.",
        "updated": "Last updated: 13 November 2026.",
        "sections": [
            ("Publisher", [f"Eunodia is published on a professional basis by a sole trader registered in France. Contact: {MAIL}.",
                           "The publication director is the publisher of the site."]),
            ("Hosting", ["The site is hosted by GitHub, Inc. (GitHub Pages), 88 Colin P. Kelly Jr. Street, San Francisco, CA 94107, United States."]),
            ("What Eunodia does", ["Eunodia compares flight prices and other travel services found at partners. Eunodia does not sell tickets: you book with the airline or agency, at the price it shows.",
                                   "Some links are affiliate links: if you book after clicking, Eunodia may earn a commission, at no extra cost to you.",
                                   "Prices are indicative and can change fast. Always check the final price, baggage and conditions before you pay."]),
            ("Intellectual property", ["Eunodia's texts and layout are protected. Photos come from Wikimedia Commons under free licences: authors and licences are listed on the <a href=\"{root}credits/\">Photo credits</a> page. Brands mentioned belong to their owners."]),
            ("Personal data", [f"The data controller is the site's publisher, reachable at {MAIL}. Eunodia does not sell your data.",
                               "<strong>Newsletter.</strong> Your email address is only used to send you the newsletter. It is handled by Brevo, which stores it for Eunodia. You can unsubscribe at any time with the link at the bottom of each email, and it is kept while you stay subscribed.",
                               "<strong>Tailor-made trips.</strong> Your first name, email, destination, dates, budget and message are only used to reply and plan your trip. The form is sent through the FormSubmit service. This information is kept while your request is handled, then for as long as the law requires.",
                               "<strong>Audience measurement.</strong> Eunodia uses Cloudflare Web Analytics to count visits. According to Cloudflare, this tool sets no cookie and does not track visitors across sites."]),
            ("Cookies and partners", ["The site remembers your language choice during your visit and sets a few technical cookies needed by the flight search engine (provided by Travelpayouts).",
                                      "When you click a partner link (for example Aviasales, Klook or Omio), the partner's site may set its own cookies, covered by its own privacy policy."]),
            ("Your rights", [f"You can ask to access, correct or delete your data, or object to its use, by writing to {MAIL}. You can also complain to your data protection authority (in France, the CNIL: cnil.fr)."]),
        ],
    },
    "es": {
        "nav": "Aviso legal y privacidad", "title": "Aviso legal y privacidad",
        "lead": "Quién edita Eunodia, dónde está alojado el sitio y cómo se tratan tus datos.",
        "updated": "Última actualización: 13 de noviembre de 2026.",
        "sections": [
            ("Editor del sitio", [f"Eunodia es un sitio editado con carácter profesional por un empresario individual registrado en Francia. Contacto: {MAIL}.",
                                  "El director de la publicación es el editor del sitio."]),
            ("Alojamiento", ["El sitio está alojado por GitHub, Inc. (GitHub Pages), 88 Colin P. Kelly Jr. Street, San Francisco, CA 94107, Estados Unidos."]),
            ("Qué hace Eunodia", ["Eunodia compara precios de vuelos y de otros servicios de viaje encontrados en sus socios. Eunodia no vende billetes: reservas en la aerolínea o la agencia, al precio que muestra.",
                                  "Algunos enlaces son de afiliación: si reservas después de hacer clic, Eunodia puede recibir una comisión, sin coste adicional para ti.",
                                  "Los precios son orientativos y pueden cambiar rápido. Comprueba siempre el precio final, el equipaje y las condiciones antes de pagar."]),
            ("Propiedad intelectual", ["Los textos y el diseño de Eunodia están protegidos. Las fotos proceden de Wikimedia Commons con licencias libres: sus autores y licencias figuran en la página de <a href=\"{root}credits/\">Créditos de fotos</a>. Las marcas citadas pertenecen a sus propietarios."]),
            ("Datos personales", [f"El responsable del tratamiento es el editor del sitio, localizable en {MAIL}. Eunodia no vende tus datos.",
                                  "<strong>Boletín.</strong> Tu correo solo sirve para enviarte el boletín. Lo gestiona Brevo, que lo aloja para Eunodia. Puedes darte de baja cuando quieras con el enlace al final de cada correo, y se conserva mientras sigas suscrito.",
                                  "<strong>Viaje a medida.</strong> Tu nombre, correo, destino, fechas, presupuesto y mensaje solo sirven para responderte y preparar tu viaje. El formulario se envía a través del servicio FormSubmit. Esta información se conserva mientras se atiende tu solicitud y después el tiempo que exija la ley.",
                                  "<strong>Medición de audiencia.</strong> Eunodia usa Cloudflare Web Analytics para contar las visitas. Según Cloudflare, esta herramienta no instala cookies ni sigue a los visitantes entre sitios."]),
            ("Cookies y socios", ["El sitio recuerda tu idioma durante la visita e instala unas pocas cookies técnicas necesarias para el buscador de vuelos (proporcionado por Travelpayouts).",
                                  "Al hacer clic en un enlace de un socio (por ejemplo Aviasales, Klook u Omio), el sitio del socio puede instalar sus propias cookies, sujetas a su política de privacidad."]),
            ("Tus derechos", [f"Puedes pedir el acceso a tus datos, su corrección o su supresión, u oponerte a su uso, escribiendo a {MAIL}. También puedes reclamar ante tu autoridad de protección de datos (en Francia, la CNIL: cnil.fr)."]),
        ],
    },
}


def legal_text(lang):
    return LEGAL.get(lang, LEGAL["en"])


def legal_page(p):
    t = legal_text(p.lang)
    blocks = "".join(f"<h2>{e(title)}</h2>" + "".join(f"<p>{para.replace('{root}', p.root)}</p>" for para in paras) for title, paras in t["sections"])
    body = f'<section class="page wrap narrow"><h1>{e(t["title"])}</h1><p class="lead">{e(t["lead"])}</p><div class="legal">{blocks}<p class="legal-date">{e(t["updated"])}</p></div></section>'
    return layout(p, f"{t['title']} | {p.site['name']}", t["lead"], LEGAL_PATH, body)


def news_done_page(p):
    title, lead, first, second = NEWS_DONE[p.lang]
    body = (f'<section class="page wrap"><h1>{e(title)}</h1><p class="lead">{e(lead)}</p></section>'
            f'<section class="done-actions wrap"><a class="go" href="{p.root}vols/">{e(first)}</a>'
            f'<a class="done-link" href="{p.root}destinations/">{e(second)}</a></section>')
    return layout(p, f"{title} | {p.site['name']}", lead, "newsletter-confirmee/", body, noindex=True, photo="SYD")


def missing_page(p):
    body = f'<section class="page wrap narrow"><h1>{p.t("missing")}</h1><p class="lead">{p.t("missing_lead")}</p><a class="search-go" href="{p.root}">{p.t("back_home")}</a></section>'
    return layout(p, f"{p.t('missing')} | {p.site['name']}", p.t("missing_lead"), "404.html", body)


# Baidu : page déjà adaptée au mobile (pas de transcodage) et mots-clés que les internautes chinois tapent
BAIDU_HEAD = ('\n<meta name="applicable-device" content="pc,mobile">\n<meta http-equiv="Cache-Control" content="no-transform">'
              '\n<meta http-equiv="Cache-Control" content="no-siteapp">\n<meta name="keywords" content="特价机票,便宜机票,机票查询,国际机票,廉价航空">')
RESULTS_PATH = "recherche/"
WHITE_LABEL_ID = "24366"
WHITE_LABEL_CURRENCY = {"en": "usd", "ar": "usd", "ko": "usd", "zh": "usd", "hi": "inr", "ru": "rub", "ja": "jpy"}


RESULTS_TEXT = {  # titre, phrase d'accroche, trois avantages de la page de résultats de vols
    "fr": ("Trouve ton vol", "Compare les compagnies et les agences, bagages compris. Tu réserves directement chez le vendeur, au prix affiché.",
           (("Prix bagages compris", "Choisis tes bagages : le prix affiché devient le prix final."),
            ("Achat direct", "Le bouton t'envoie chez la compagnie ou l'agence qui vend le billet."),
            ("Aucuns frais Eunodia", "Tu paies le prix du vendeur, rien de plus."))),
    "en": ("Find your flight", "Compare airlines and agencies, bags included. You book directly with the seller, at the price shown.",
           (("Bags included", "Pick your bags: the price shown becomes the final price."),
            ("Book direct", "The button takes you to the airline or agency selling the ticket."),
            ("No Eunodia fees", "You pay the seller's price, nothing more."))),
    "es": ("Encuentra tu vuelo", "Compara aerolíneas y agencias, con equipaje incluido. Reservas directamente con el vendedor, al precio indicado.",
           (("Precio con equipaje", "Elige tu equipaje: el precio indicado se convierte en el precio final."),
            ("Compra directa", "El botón te lleva a la aerolínea o agencia que vende el billete."),
            ("Sin gastos de Eunodia", "Pagas el precio del vendedor, nada más."))),
    "de": ("Finde deinen Flug", "Vergleiche Airlines und Agenturen, inklusive Gepäck. Du buchst direkt beim Anbieter, zum angezeigten Preis.",
           (("Preis inklusive Gepäck", "Wähle dein Gepäck: Der angezeigte Preis wird zum Endpreis."),
            ("Direkt buchen", "Der Button führt dich zur Airline oder Agentur, die das Ticket verkauft."),
            ("Keine Eunodia-Gebühren", "Du zahlst den Preis des Anbieters, sonst nichts."))),
    "it": ("Trova il tuo volo", "Confronta compagnie aeree e agenzie, bagagli inclusi. Prenoti direttamente dal venditore, al prezzo indicato.",
           (("Prezzo con bagagli", "Scegli i bagagli: il prezzo indicato diventa il prezzo finale."),
            ("Acquisto diretto", "Il pulsante ti porta alla compagnia o all'agenzia che vende il biglietto."),
            ("Nessun costo Eunodia", "Paghi il prezzo del venditore, niente di più."))),
    "pt": ("Encontre o seu voo", "Compare companhias aéreas e agências, com bagagem incluída. Reserva diretamente com o vendedor, ao preço indicado.",
           (("Preço com bagagem", "Escolha a sua bagagem: o preço indicado passa a ser o preço final."),
            ("Compra direta", "O botão leva-o à companhia ou agência que vende o bilhete."),
            ("Sem taxas Eunodia", "Paga o preço do vendedor, nada mais."))),
    "nl": ("Vind je vlucht", "Vergelijk luchtvaartmaatschappijen en bureaus, inclusief bagage. Je boekt rechtstreeks bij de verkoper, tegen de getoonde prijs.",
           (("Prijs met bagage", "Kies je bagage: de getoonde prijs wordt de eindprijs."),
            ("Direct boeken", "De knop brengt je naar de maatschappij of het bureau dat het ticket verkoopt."),
            ("Geen Eunodia-kosten", "Je betaalt de prijs van de verkoper, meer niet."))),
    "tr": ("Uçuşunu bul", "Havayollarını ve acenteleri bagaj dahil karşılaştır. Biletini doğrudan satıcıdan, gösterilen fiyata alırsın.",
           (("Bagaj dahil fiyat", "Bagajını seç: gösterilen fiyat son fiyat olur."),
            ("Doğrudan satın al", "Düğme seni bileti satan havayoluna veya acenteye götürür."),
            ("Eunodia ücreti yok", "Yalnızca satıcının fiyatını ödersin."))),
    "ar": ("ابحث عن رحلتك", "قارن بين شركات الطيران والوكالات مع الأمتعة. تحجز مباشرة لدى البائع بالسعر المعروض.",
           (("السعر مع الأمتعة", "اختر أمتعتك: يصبح السعر المعروض هو السعر النهائي."),
            ("شراء مباشر", "ينقلك الزر إلى شركة الطيران أو الوكالة التي تبيع التذكرة."),
            ("بلا رسوم من Eunodia", "تدفع سعر البائع فقط، لا أكثر."))),
    "ko": ("항공편 찾기", "항공사와 여행사를 수하물 포함 가격으로 비교하세요. 표시된 가격으로 판매처에서 직접 예약합니다.",
           (("수하물 포함 가격", "수하물을 선택하면 표시된 가격이 최종 가격이 됩니다."),
            ("직접 구매", "버튼을 누르면 항공권을 판매하는 항공사나 여행사로 이동합니다."),
            ("Eunodia 수수료 없음", "판매처의 가격만 내면 됩니다."))),
    "zh": ("查找航班", "比较航空公司和代理商的含行李价格，按显示的价格直接向卖家预订。",
           (("含行李价格", "选择行李后，显示的价格即为最终价格。"),
            ("直接购买", "点击按钮即可前往出售机票的航空公司或代理商。"),
            ("Eunodia 不收费", "您只需支付卖家的价格。"))),
    "hi": ("अपनी उड़ान खोजें", "सामान सहित एयरलाइनों और एजेंसियों की तुलना करें। आप दिखाई गई कीमत पर सीधे विक्रेता से बुक करते हैं।",
           (("सामान सहित कीमत", "अपना सामान चुनें: दिखाई गई कीमत ही अंतिम कीमत बन जाती है।"),
            ("सीधी खरीद", "बटन आपको टिकट बेचने वाली एयरलाइन या एजेंसी तक ले जाता है।"),
            ("Eunodia का कोई शुल्क नहीं", "आप केवल विक्रेता की कीमत चुकाते हैं।"))),
    "ru": ("Найдите свой рейс", "Сравнивайте авиакомпании и агентства с учётом багажа. Бронирование напрямую у продавца по указанной цене.",
           (("Цена с багажом", "Выберите багаж: указанная цена станет итоговой."),
            ("Покупка напрямую", "Кнопка ведёт к авиакомпании или агентству, которое продаёт билет."),
            ("Без комиссии Eunodia", "Вы платите только цену продавца, ничего больше."))),
    "ja": ("フライトを探す", "航空会社と旅行会社を手荷物込みで比較。表示価格のまま販売元で直接予約できます。",
           (("手荷物込みの価格", "手荷物を選ぶと、表示価格がそのまま最終価格になります。"),
            ("直接購入", "ボタンから、航空券を販売する航空会社または旅行会社へ移動します。"),
            ("Eunodiaの手数料なし", "お支払いは販売元の価格のみです。"))),
}


def results_page(p):
    """Résultats de recherche de vols : moteur Travelpayouts intégré au site (non indexé, comme toute page de résultats)."""
    currency = p.search_currency()
    title, lead, perks = RESULTS_TEXT.get(p.lang, RESULTS_TEXT["en"])
    items = "".join(f"<li><strong>{e(a)}</strong><span>{e(b)}</span></li>" for a, b in perks)
    body = f"""<section class="page wrap">
  <h1>{e(title)}</h1>
  <p class="lead">{e(lead)}</p>
  <div class="wl">
    <div class="wl-card"><div id="tpwl-search"></div></div>
    <ul class="wl-perks">{items}</ul>
    <div id="tpwl-tickets"></div>
  </div>
</section>"""
    extra = f"""<script>document.cookie = "hide_hotels=true; max-age=31536000; path=/; SameSite=Lax"; ["tpwl_locale={p.lang}", "tpwl_currency={currency}"].forEach(function (c) {{ document.cookie = c + "; path=/; max-age=31536000; SameSite=Lax"; document.cookie = c + "; path=/; domain=." + location.hostname.replace(/^www\\./, "") + "; max-age=31536000; SameSite=Lax"; }});</script>
<script type="module" async src="https://tpembd.com/wl_web/main.js?wl_id={WHITE_LABEL_ID}"></script>"""
    return layout(p, f"{title} | {p.site['name']}", lead, RESULTS_PATH, body, noindex=True, extra=extra, photo="TYO" if photo_exists("TYO") else None)


def test_booking_page(p):
    mode = p.t("test_server") if p.site.get("test_api") else p.t("test_demo")
    body = f"""<section class="page wrap narrow">
  <p class="notice"><strong>{p.t('test_banner', mode=mode)}</strong> {p.t('test_banner_b')}</p>
  <div id="booking" tabindex="-1" data-api="{e(p.site.get('test_api', ''))}"></div>
</section>"""
    extra = f'<script src="{p.base}assets/booking.js?v={p.site["version"]}" defer></script>'
    return layout(p, f"{p.t('test_title')} | {p.site['name']}", p.t("test_meta"), "test-reservation/", body, noindex=True, extra=extra)


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def city_index(places, countries):
    rows = [
        [code, place["name"], countries.get(place["country"], "")]
        for code, place in places.items() if place["airports"]
    ]
    return sorted(rows, key=lambda row: row[1])


def build_language(p, data, cities, updated_at, groups, origins=()):
    lang, folder = p.lang, p.folder
    updated = DAY_FORMAT.get(lang, "{day} {month}").format(day=updated_at.day, month=DATE_MONTHS[lang][updated_at.month - 1]) + f", {updated_at:%H:%M} UTC"
    offers = data["offers"]
    translated = [
        {**offer, "city": p.city(offer["code"], offer["city"]), "region": p.region(offer["region"]), "region_key": offer["region"]}
        for offer in offers
    ]
    if lang != ROOT_LANG:
        write(folder / "prices.json", json.dumps({**data, "offers": translated}, ensure_ascii=False, separators=(",", ":")) + "\n")
    home_html = home(p, cities, offers, updated, origins)
    tabs, hotels = hotel_search(p, cities)  # onglets Vols / Hôtels au-dessus de la recherche
    flights = search_form(p)
    home_html = home_html.replace(flights, tabs + flights + hotels, 1)
    write(folder / "index.html", home_html)
    world = folder / "depuis"
    if world.exists():
        shutil.rmtree(world)
    if origins:
        write(world / "index.html", world_index(p, origins))
    for origin in origins:
        write(world / origin["slug"] / "index.html", origin_page(p, origin))
        for route in origin["pages"] if lang in FULL_LANGS else ():
            write(world / origin["slug"] / route["to_slug"] / "index.html", route_page(p, origin, route, origins, updated))
    write(folder / "vols" / "index.html", flights_page(p, origins))
    places = world_destinations(origins)
    write(folder / "destinations" / "index.html", world_places_index(p, places, p.zones) if places else destinations_index(p, cities))
    to_world = folder / "vers"
    if to_world.exists():
        shutil.rmtree(to_world)
    for place in places:
        write(to_world / place["slug"] / "index.html", world_place_page(p, place))
    for origin in origins:
        write(DOCS / "assets" / "routes" / lang / f"{origin['code']}.json", json.dumps(route_rows(p, origin), ensure_ascii=False, separators=(",", ":")))
    write(folder / "a-propos" / "index.html", about_page(p))
    if lang == "fr":
        write(folder / "voyage-sur-mesure" / "index.html", custom_page(p))
    if origins:
        write(folder / "barometre" / "index.html", barometer_page(p, origins, updated))
    write(folder / "newsletter-confirmee" / "index.html", news_done_page(p))
    deals = folder / "vols-pas-chers"
    if deals.exists():
        shutil.rmtree(deals)
    by_code = {c["code"]: c for c in cities}
    write(deals / "index.html", collections_index(p, groups, origins))
    for group in groups:
        write(deals / group["slug"] / "index.html", collection_page(p, group, groups, by_code, updated))
    if lang in FULL_LANGS:
        write(folder / "test-reservation" / "index.html", test_booking_page(p))
    write(folder / RESULTS_PATH / "index.html", results_page(p))
    write(folder / "credits" / "index.html", credits_page(p))
    write(folder / LEGAL_PATH / "index.html", legal_page(p))
    keep = {c["slug"] for c in cities}
    for child in (folder / "destinations").iterdir():
        if child.is_dir() and child.name not in keep:
            shutil.rmtree(child)
    for city in cities:
        write(folder / "destinations" / city["slug"] / "index.html", destination_page(p, city, cities))


def asset_version():
    """Change dès qu'un fichier du site change, pour que les navigateurs le rechargent."""
    digest = hashlib.sha256()
    for name in ("app.js", "booking.js", "style.css"):
        path = DOCS / "assets" / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def build(data, site, catalog=None):
    """catalog associe chaque langue à (villes, pays), quand les listes sont disponibles."""
    site = dict(site)
    after = site["url"].split("//", 1)[1]
    site["root"] = "/" + after.split("/", 1)[1] if "/" in after else "/"
    site["version"] = asset_version()
    data = retrack(data, site.get("project"))
    offers = data["offers"]
    names_path = DOCS / "assets" / "names.json"
    names = json.loads(names_path.read_text()) if names_path.exists() else {}
    cases_path = DOCS / "assets" / "cases.json"
    cases = json.loads(cases_path.read_text()) if cases_path.exists() else {}
    for lang, (places, countries) in (catalog or {}).items():
        names[lang] = {code: place["name"] for code, place in places.items() if place["airports"]}
        declined = {code: {k: place["cases"][k] for k in ("su", "ro", "vi") if place["cases"].get(k)}
                    for code, place in places.items() if place["airports"] and place.get("cases")}
        if declined:
            cases[lang] = declined
    if catalog:
        write(cases_path, json.dumps(cases, ensure_ascii=False, separators=(",", ":")))
    names = clean_names(names)
    cities = destinations(offers, names.get("fr"))
    slugs = {c["code"]: c["slug"] for c in cities}
    for offer in offers:
        offer["slug"] = slugs[offer["code"]]
    updated_at = datetime.fromisoformat(data["updated"])
    write(DOCS / "prices.json", json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    groups = collections(offers)
    origins = load_world(names.get("fr", {}), site.get("project"))
    # suggestions de la recherche : les villes les plus desservies d'abord (« tok » propose Tokyo avant Tokat)
    busy = {}
    for origin in origins:
        busy[origin["code"]] = busy.get(origin["code"], 0) + len(origin["routes"])
        for route in origin["routes"]:
            busy[route["to"]] = busy.get(route["to"], 0) + 1
    for lang, (places, countries) in (catalog or {}).items():
        rows = [[code, names[lang].get(code, name), *rest] for code, name, *rest in city_index(places, countries)]
        rows.sort(key=lambda row: -busy.get(row[0], 0))
        write(DOCS / "assets" / f"cities-{lang}.json", json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    if catalog:
        write(names_path, json.dumps(names, ensure_ascii=False, separators=(",", ":")))
    zones_path = DOCS / "assets" / "zones.json"
    zones = json.loads(zones_path.read_text()) if zones_path.exists() else {}
    geo_path = DOCS / "assets" / "geo.json"
    geo = json.loads(geo_path.read_text()) if geo_path.exists() else {}
    countries_path = DOCS / "assets" / "countries.json"
    countries = json.loads(countries_path.read_text()) if countries_path.exists() else {}
    FR_NAMES.update({c["code"]: c.get("city", "") for c in cities})
    FR_NAMES.update(names.get("fr") or {})
    for lang in LANGS:
        page = Page(site, lang, names.get(lang) or names.get("en"))  # hindi : noms anglais tant que la liste n'est pas récupérée
        page.zones, page.countries, page.geo = zones, countries, geo
        page.cases = cases.get(lang, {})
        build_language(page, data, cities, updated_at, groups, origins)
    write(DOCS / "404.html", missing_page(Page(site, ROOT_LANG, names.get(ROOT_LANG))))
    route_pages = [route_path(origin, route) for origin in origins for route in origin["pages"]]
    pages = ["", "vols/", "vols-pas-chers/", "destinations/", "a-propos/", LEGAL_PATH] + [f"destinations/{c['slug']}/" for c in cities]
    pages += [f"vols-pas-chers/{g['slug']}/" for g in groups]
    if origins:
        pages += ["depuis/", "barometre/"]
    for origin in origins:
        pages.append(f"depuis/{origin['slug']}/")
    pages += [f"vers/{place['slug']}/" for place in world_destinations(origins)]
    urls = "".join(
        f"<url><loc>{e(site['url'] + ('' if lang == ROOT_LANG else lang + '/') + page)}</loc></url>"
        for lang in LANGS for page in pages + (route_pages if lang in FULL_LANGS else [])
    )
    urls += f"<url><loc>{e(site['url'] + CUSTOM_PATH)}</loc></url>"
    write(DOCS / "sitemap.xml", f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
    write(DOCS / "manifest.webmanifest", json.dumps({
        "name": site["name"], "short_name": site["name"], "start_url": site["root"], "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#0b0b0b",
        "icons": [{"src": f"{site['root']}assets/icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"} for size in (192, 512)],
    }, ensure_ascii=False))
    write(DOCS / "robots.txt", f"User-agent: *\nAllow: /\nSitemap: {site['url']}sitemap.xml\n")
    if site.get("indexnow_key"):  # preuve pour Bing que les envois IndexNow viennent bien du site
        write(DOCS / f"{site['indexnow_key']}.txt", site["indexnow_key"])
    return len(cities)


def continent(row):
    zone, country = (row.get("time_zone") or "").split("/")[0], row.get("country_code")
    if country in SOUTH_AMERICA:
        return "SA"
    if country in ("US", "CA", "MX"):
        return "NA"
    if country == "CV":
        return "AF"
    return {"Africa": "AF", "America": "NA", "Cuba": "NA", "Asia": "AS", "Europe": "EU", "Atlantic": "EU",
            "Australia": "OC", "Pacific": "OC", "Indian": "IN"}.get(zone, "XX")


def load_catalog():
    rows = radar.http_json(f"{radar.TP_BASE}/data/en/cities.json")
    write(DOCS / "assets" / "zones.json", json.dumps({row["code"]: continent(row) for row in rows}, separators=(",", ":")))
    geo = {row["code"]: [row["coordinates"]["lat"], row["coordinates"]["lon"], row.get("time_zone")]
           for row in rows if (row.get("coordinates") or {}).get("lat") is not None}
    write(DOCS / "assets" / "geo.json", json.dumps(geo, separators=(",", ":")))
    catalog, country_names = {}, {}
    for lang in LANGS:
        code = DATA_LANGS.get(lang, lang)
        places = radar.load_places(code)
        rows = radar.http_json(f"{radar.TP_BASE}/data/{code}/countries.json")
        catalog[lang] = (places, {row["code"]: row.get("name") or row["code"] for row in rows})
        country_names[lang] = catalog[lang][1]
    write(DOCS / "assets" / "countries.json", json.dumps(
        {"cities": {code: place["country"] for code, place in catalog["fr"][0].items()}, "names": country_names},
        ensure_ascii=False, separators=(",", ":")))
    return catalog


MOVED_MARK = "<!-- eunodia:page-deplacee -->"
GONE_PAGES = [  # pages signalées en 404 par Google avant la mise en place des redirections
    "it/vers/st-domingue/", "de/depuis/miami/baltimore/", "nl/depuis/new-york/punta-cana/", "nl/depuis/madrid/edinbourg/",
    "nl/depuis/miami/nassau/", "nl/depuis/buenos-aires/quito/", "de/depuis/barcelone/palma-de-mallorca/",
    "ar/depuis/paris/bucarest/", "zh/depuis/dubai/makhatchkala/", "nl/depuis/dubai/makhatchkala/",
    # signalées en 404 le 17 nov. 2026 (Search Console, validation échouée)
    "ar/depuis/istanbul/tirana/", "ar/depuis/los-angeles/houston/", "ar/depuis/santiago/recife/",
    "ar/depuis/tokyo/ho-chi-minh-ville/", "ar/destinations/belfast/", "de/depuis/los-angeles/baltimore/",
    "de/depuis/santiago/florianopolis/", "depuis/berlin/palerme/", "depuis/lisbonne/agadir/",
    "depuis/washington/saint-domingue/", "es/depuis/mexico/montego-bay/", "es/depuis/seoul/vladivostok/",
    "es/depuis/stockholm/antalya/", "it/depuis/buenos-aires/punta-cana/", "it/vers/mahe-ile/",
    "ko/depuis/amsterdam/manchester/", "ko/depuis/lima/brasilia/", "ko/destinations/hue/",
    "nl/depuis/rome/marrakech/", "pt/depuis/amsterdam/manchester/", "pt/depuis/casablanca/verone/",
    "pt/depuis/santiago/francfort/", "pt/depuis/singapour/bali/", "tr/depuis/hong-kong/jakarta/",
    "tr/depuis/londres/paris/", "tr/depuis/los-angeles/philadelphie/", "tr/depuis/mexico/newburgh/",
    "tr/depuis/santiago/francfort/", "tr/depuis/seoul/kuala-lumpur/", "tr/depuis/seoul/singapour/",
    "tr/vers/panama-ville/", "zh/depuis/bangkok/sanya/", "zh/depuis/madrid/edinbourg/",
    "zh/depuis/paris/seville/",
    # signalées en 404 le 24 nov. 2026 (Search Console, adresses de langues sans page de trajet)
    "ar/depuis/berlin/oslo/", "ar/depuis/bogota/los-angeles/", "ar/depuis/bogota/medellin/",
    "ar/depuis/bogota/salvador/", "ar/depuis/johannesbourg/dublin/", "ar/depuis/lima/montevideo/",
    "ar/depuis/lisbonne/cracovie/", "ar/depuis/madrid/edinbourg/", "ar/depuis/miami/punta-cana/",
    "ar/depuis/new-york/las-vegas/", "ar/depuis/santiago/florianopolis/", "ar/depuis/santiago/montreal/",
    "ar/depuis/santiago/panama-ville/", "ar/depuis/tokyo/pekin/", "de/depuis/berlin/oslo/",
    "de/depuis/bogota/los-angeles/", "de/depuis/bogota/medellin/", "de/depuis/bogota/salvador/",
    "de/depuis/istanbul/tirana/", "de/depuis/johannesbourg/dublin/", "de/depuis/le-caire/rome/",
    "de/depuis/lima/montevideo/", "de/depuis/lisbonne/cracovie/", "de/depuis/madrid/edinbourg/",
    "de/depuis/miami/punta-cana/", "de/depuis/santiago/panama-ville/", "de/depuis/santiago/recife/",
    "de/depuis/tokyo/ho-chi-minh-ville/", "en/destinations/ushuaia/", "it/depuis/amsterdam/manchester/",
    "it/depuis/barcelone/ibiza/", "it/depuis/dubai/makhatchkala/", "it/depuis/mexico/seattle/",
    "it/depuis/miami/nassau/", "it/depuis/miami/punta-cana/", "it/depuis/new-york/punta-cana/",
    "it/depuis/santiago/francfort/", "ko/depuis/santiago/francfort/", "nl/depuis/amsterdam/manchester/",
    "nl/depuis/lima/brasilia/", "nl/depuis/santiago/francfort/", "pt/depuis/lima/brasilia/",
    "tr/depuis/amsterdam/manchester/", "tr/depuis/lima/brasilia/", "zh/depuis/amsterdam/manchester/",
    "zh/depuis/lima/brasilia/", "zh/depuis/santiago/francfort/",
    # signalées en 404 le 27 nov. 2026 (Search Console, validation échouée)
    "ar/depuis/amsterdam/paris/", "ar/depuis/bangkok/sanya/", "ar/depuis/barcelone/chisinau/",
    "ar/depuis/buenos-aires/mexico/", "ar/depuis/casablanca/agadir/", "ar/depuis/casablanca/madrid/",
    "ar/depuis/dubai/entebbe/", "ar/depuis/istanbul/tbilissi/", "ar/depuis/lisbonne/naples-nap/",
    "ar/depuis/new-york/orlando/", "ar/depuis/new-york/quito/", "ar/depuis/sao-paulo/malaga/",
    "ar/depuis/sao-paulo/st-domingue/", "ar/depuis/singapour/manille/", "ar/depuis/sydney/bangkok/",
    "ar/depuis/sydney/hong-kong/", "de/depuis/amsterdam/rabat/", "de/depuis/bangkok/hangzhou/",
    "de/depuis/barcelone/manchester/", "de/depuis/buenos-aires/guadalajara/", "de/depuis/buenos-aires/puerto-plata/",
    "de/depuis/hong-kong/macao/", "de/depuis/le-caire/tbilissi/", "de/depuis/los-angeles/chicago/",
    "de/depuis/los-angeles/punta-cana/", "de/depuis/madrid/dublin/", "de/depuis/miami/san-francisco/",
    "de/depuis/new-york/san-diego/", "de/depuis/new-york/tampa/", "de/depuis/paris/birmingham-bhx/",
    "de/depuis/rome/cracovie/", "de/depuis/singapour/denpasar-bali/", "depuis/amsterdam/edinbourg/",
    "depuis/istanbul/podgorica/", "depuis/kinshasa/mahe-seychelles/", "depuis/lima/denver/",
    "depuis/new-york/madrid/", "destinations/ushuaia/", "en/depuis/mexico/st-domingue/",
    "es/depuis/sao-paulo/le-cap/", "es/destinations/belfast/", "it/depuis/buenos-aires/asuncion/",
    "it/depuis/johannesbourg/dar-es-salam/", "it/depuis/rome/ibiza/", "ko/depuis/barcelone/venise/",
    "ko/depuis/rome/ibiza/", "nl/depuis/berlin/tirana/", "nl/destinations/iassy/",
    "pt/depuis/berlin/tirana/", "pt/depuis/johannesbourg/dar-es-salam/", "pt/depuis/mexico/montego-bay/",
    "pt/depuis/rome/ibiza/", "tr/depuis/berlin/tirana/", "tr/depuis/rome/ibiza/",
    "zh/depuis/johannesbourg/dar-es-salam/",
    # signalées en 404 le 30/11/2026
    "ar/depuis/amsterdam/copenhague/", "ar/depuis/amsterdam/milan/", "ar/depuis/amsterdam/naples-nap/",
    "ar/depuis/bangkok/kuala-lumpur/", "ar/depuis/berlin/alicante/", "ar/depuis/dubai/mersin/",
    "ar/depuis/johannesbourg/addis-abeba/", "ar/depuis/le-caire/podgorica/", "ar/depuis/londres/valence/",
    "ar/depuis/los-angeles/guadalajara/", "ar/depuis/madrid/catane/", "ar/depuis/miami/brasilia/",
    "ar/depuis/miami/chicago/", "ar/depuis/miami/san-jose/", "ar/depuis/santiago/brasilia/",
    "ar/depuis/sao-paulo/quito/", "ar/depuis/toronto/new-york/", "de/depuis/buenos-aires/punta-cana/",
    "de/depuis/istanbul/munich/", "de/depuis/le-caire/barcelone/", "de/depuis/lima/francfort/",
    "de/depuis/lima/toronto/", "de/depuis/los-angeles/vancouver/", "de/depuis/miami/boston/",
    "de/depuis/miami/oranjestad/", "de/depuis/new-york/chicago/", "de/depuis/rome/sofia/",
    "de/depuis/seoul/chongqing/", "de/depuis/singapour/hong-kong/", "de/depuis/singapour/manille/",
    "de/depuis/singapour/shanghai/", "de/depuis/singapour/shenzhen/", "de/depuis/toronto/kingston/",
    "de/depuis/toronto/lima/", "es/destinations/iassy/", "it/depuis/bangkok/seoul/",
    "it/depuis/barcelone/verone/", "it/depuis/lisbonne/naples-nap/", "it/depuis/singapour/siem-reap/",
]


def built_pages():
    """Dossiers (relatifs au site) qui ont une vraie page dans cette construction."""
    pages = set()
    for path in DOCS.rglob("index.html"):
        if MOVED_MARK not in path.read_text(errors="ignore")[:400]:
            folder = path.parent.relative_to(DOCS).as_posix()
            pages.add("" if folder == "." else folder + "/")
    return pages


def moved_target(page, pages):
    """Page la plus proche encore en ligne : le dossier parent, ou les destinations pour /vers/."""
    parts = page.strip("/").split("/")
    while parts:
        parts.pop()
        if parts and parts[-1] == "vers":
            parts[-1] = "destinations"
        candidate = "/".join(parts) + "/" if parts else ""
        if candidate in pages:
            return candidate
    return ""


def renamed_page(page):
    """Nouvelle adresse d'une page dont la ville a changé d'adresse (« vers/odz/ » -> « vers/lodz/ »)."""
    parts = page.strip("/").split("/")
    start = 1 if parts[0] in LANGS and parts[0] != ROOT_LANG else 0
    table = {"depuis": WORLD_RENAMES, "vers": WORLD_RENAMES, "destinations": DEST_RENAMES}.get(parts[start] if len(parts) > start else "")
    if not table:
        return page
    return "/".join(parts[:start + 1] + [table.get(part, part) for part in parts[start + 1:]]) + "/"


def keep_moved_pages(state, url="/"):
    """Une page qui disparaît (trajet sans prix, ville renommée…) redirige vers la page la plus proche au lieu d'une erreur 404."""
    pages = built_pages()
    known = set(json.loads(state.read_text())) if state.exists() else set()
    known |= set(GONE_PAGES) | pages
    moved = sorted(known - pages)
    for page in moved:
        new = renamed_page(page)
        target = e(url + (new if new in pages else moved_target(new, pages)))
        # simple redirection (pas de « noindex » : Google le déconseille avec une redirection et une balise canonique)
        write(DOCS / page / "index.html", f'<!doctype html>{MOVED_MARK}<html><head><meta charset="utf-8"><title>Eunodia</title>'
              f'<link rel="canonical" href="{target}">'
              f'<meta http-equiv="refresh" content="0; url={target}"></head>'
              f'<body><a href="{target}">Eunodia</a></body></html>\n')
    write(state, json.dumps(sorted(known), ensure_ascii=False, separators=(",", ":")) + "\n")
    return moved


def main():
    config = tomllib.loads((ROOT / "config.toml").read_text())
    path = DOCS / "prices.json"
    if not path.exists():
        print("prices.json manquant : site non construit.", file=sys.stderr)
        return 1
    data = json.loads(path.read_text())
    try:
        catalog = load_catalog()
    except RuntimeError as error:
        print(f"Listes des villes non mises à jour : {error}", file=sys.stderr)
        catalog = None
    global RATES, SLUG_MEMORY
    RATES = load_rates(RATES)
    SLUG_MEMORY = ROOT / "data" / "adresses.json"
    count = build(data, config["site"], catalog)
    print(f"{count} destinations générées en {len(LANGS)} langues.")
    moved = keep_moved_pages(ROOT / "data" / "pages_connues.json", config["site"]["url"])
    print(f"{len(moved)} anciennes pages redirigées.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
