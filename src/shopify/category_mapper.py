"""Shopify standard category of a product, from its class, tags and title.

The class comes from the medicine check (columns handle, class). A product that no
narrow rule names gets the parent category "Health Care"; without a class it gets None.
"""

from __future__ import annotations

import re

MEDICINE = "hb-1-16"
SUPPLEMENT = "hb-1-9-6"
HEALTH_CARE = "hb-1"  # the parent: true for every product type that has no category yet

# First match wins, so the narrow rules stand first. The text is the lower-case title.
DEVICE_RULES: list[tuple[str, str]] = [
    (r"термомет", "hb-1-4-9"),
    (r"пулсокси", "hb-1-4-11"),
    (r"комплект глюкомер", "hb-1-4-2"),
    (r"тест.{0,3}ленти", "hb-1-3-2-2"),
    (r"инсулинови игли", "bi-19-7-3-2"),
    (r"ланцет|контролен разтвор", "hb-1-3-2"),
    (r"глюкомер", "hb-1-4-2"),
    (r"маншет|маншон", "hb-1-3-3-1"),
    (r"кръвно", "hb-1-4-3"),
    (r"(маска|накрайник|мундщук|комплект|консуматив|аксесоар).{0,30}инхалатор", "hb-1-20-6"),
    (r"инхалатор|небулайзер", "hb-1-20-1"),
    (r"овулац", "hb-1-4-8"),
    (r"тест.{0,40}бременност", "hb-1-15-5"),
    (r"тест.{0,40}(наркот|алкохол|дрога)", "hb-1-15-3"),
    (r"\bтест\b", "hb-1-15"),
    (r"памперс|пелени за възрастни|пелени-гащи", "hb-1-11-6"),
    (r"ръкавици", "hb-1-30"),
    (r"презерватив", "hb-1-5"),
    (r"стелк", "hb-3-9-4"),
    (r"чорап", "aa-1-18-12"),
    (r"тапи за уши", "hb-3-6-8"),
    (r"марл|компрес|превръзк", "hb-1-8-6-4"),
    (r"пластир|лепенк|лейкопласт", "hb-1-8-6-1"),
    (r"бинт", "hb-1-8-6"),
    (r"наколенк|накитник|налакътник|наглезенк|ортеза|корсет|бандаж|шина", "hb-1-24"),
    (r"катет[ъе]р", "hb-1-11-13"),
    (r"спринцовк", "bi-19-7-3-3"),
    (r"\bигл[иа]\b|абокат", "bi-19-7-3-2"),
    (r"лигнин|памук", "hb-3-3"),
]
DEVICE_TAG_RULES: list[tuple[str, str]] = [
    ("Пелени за възрастни", "hb-1-11-6"),
    ("Подложки за инконтиненция", "hb-1-11-8"),
    ("Гащи и слипове при инконтиненция", "hb-1-11-10"),
    ("Предпазни маски", "hb-1-26"),
    ("Дезинфекция на рани", "hb-1-8-1"),
    ("Дезинфектанти", "hb-1-8-1"),
    ("Медицински превръзки", "hb-1-8-6-4"),
    ("Компреси и марли", "hb-1-8-6-4"),
    ("Лепенки и адхезивни ленти", "hb-1-8-6"),
    ("Бинтове", "hb-1-8-6"),
    ("Ортопедични помощни средства", "hb-1-24"),
]
# Goods applied to the body; the same words in a device or an unclassified product.
TOPICAL_RULES: list[tuple[str, str]] = [
    (r"\bнос\b|назал", HEALTH_CARE),
    (r"(капки|гел|разтвор).{0,25}\bочи|изкуствени сълзи|очен", "hb-3-19-2"),
    (r"(разтвор|течност).{0,20}(лещи|контактни)", "hb-3-19-1-3"),
    (r"(капки|спрей).{0,25}\bуши", "hb-3-6"),
    (r"вода за уста", "hb-3-12-11"),
    (r"\bафт|\bвенци|\bзъб|устната кухина", "hb-3-12"),
    (r"шампоан", "hb-3-10-13"),
    (r"пластир|лепенк", "hb-1-8-6-1"),
    (r"против комари|репелент", "hb-3-2-9-14"),
    (r"акне|\bacne\b", "hb-3-2-9-1"),
    (r"стъпал|пети\b|мазоли|кокоши трън", "hb-3-9"),
    (
        r"\bкрем|крем\b|унгвент|мехлем|\bлосион|емулсия|балсам за тяло|\bcream\b|\bpommade\b|вазелин",
        "hb-3-2-9",
    ),
    (r"\bгел\b.{0,30}(кожа|белези|крака|стави|мускул)|био ойл|пантенол|при (белези|изгаряни)", "hb-3-2-9"),
]
ORAL = re.compile(
    r"капсул|таблет|\bтабл?\b|саше|сироп|дражет|пастил|желирани|\bcaps(ules)?\b|\btab(let)?s?\b|"
    r"софтгел|softgel|ликуид|протеин|разтвор за пиене"
)
NOT_ORAL = re.compile(
    r"вагинал|овул|супозитор|свещич|инхал|за уста|за нос|за очи|за уши|почистващ|дезинф|смучене|"
    r"гърло|кашлица|рефлукс|антисептик"
)


def _first(rules: list[tuple[str, str]], text: str) -> str | None:
    return next((code for pattern, code in rules if re.search(pattern, text)), None)


def category_for(title: str, tags: list[str], product_class: str) -> str | None:
    """Return the taxonomy code (without the gid prefix), or None for an unknown class."""
    text = title.lower()
    if "лекарство" in tags:
        return MEDICINE
    if product_class == "food supplement":
        return SUPPLEMENT
    if product_class == "medical device":
        by_tag = next((code for tag, code in DEVICE_TAG_RULES if tag in tags), None)
        return _first(DEVICE_RULES, text) or by_tag or _first(TOPICAL_RULES, text) or HEALTH_CARE
    if product_class in ("cosmetic", "other"):
        device = _first(DEVICE_RULES, text)
        if device:
            return device
        oral = bool(ORAL.search(text)) and not NOT_ORAL.search(text)
        topical = _first(TOPICAL_RULES, text)
        if oral and topical:
            return HEALTH_CARE
        return SUPPLEMENT if oral else topical or HEALTH_CARE
    return None
