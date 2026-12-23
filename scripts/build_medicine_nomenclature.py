#!/usr/bin/env python3
"""
Build the nomenclature page of the medicinal products sold online.

Ordinance 28/2008, art. 41(1), item 6 requires the site to publish the
international non-proprietary names (INN) and the trade names of the
medicinal products it offers. This script reads the catalogue, keeps the
medicines, takes the active substance stated in each description and
writes one Shopify page with a table.

A product counts as a medicine by the same rule as the theme
(viapharma.us-theme/snippets/medicine-notice.liquid). Left out: products
tagged "само-в-аптека" (not sold online) and products whose own title or
description marks them as something else (supplement, medical device,
"нелекарствен продукт"). When in doubt a product is left out and counted.

Usage:
    python scripts/build_medicine_nomenclature.py --dry-run   # Count only
    python scripts/build_medicine_nomenclature.py --hidden    # Write the page unpublished, for review
    python scripts/build_medicine_nomenclature.py             # Write and publish the page
"""

from __future__ import annotations

import argparse
import datetime
import html
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.common.credentials import load_shopify_credentials
from src.shopify.api_client import ShopifyAPIClient

PAGE_HANDLE = "nomenklatura-lekarstveni-produkti"
PAGE_TITLE = "Номенклатура на лекарствените продукти"
INTRODUCTION = (
    "Лекарствени продукти без лекарско предписание, които аптеката предлага по интернет. "
    "Списъкът се обновява от каталога."
)
PHARMACY_ONLY_TAG = "само-в-аптека"
NO_INN = "—"
MAX_INN_LENGTH = 600
# The crawl left this marker where a long "Състав" text was cut; such a list is incomplete.
CUT_MARKER = "рещ (като гореща напитка)"

MEDICINE_TYPE = "Лекарства"
HOMEOPATHY_TAG = "Хомеопатия"
MEDICINE_PHRASES = ("лекарствен продукт", "лекарственият продукт", "лекарствено средство")
NOT_MEDICINE_PHRASES = ("хранителна добавка", "медицинско изделие", "не е лекарств")
# Stricter than the theme: inflected forms, "нелекарствен", "а не лекарствено средство", devices by title.
NOT_MEDICINE_TEXT = re.compile(
    r"хранителн\w+ добавк\w+|медицинск\w+ издели\w+|нелекарствен\w*|\bне(?: е)? лекарств\w+"
    r"|не се използва като лекарств\w+|козметич\w+ (?:продукт|средство)\b",
    re.IGNORECASE,
)
DEVICE_TITLE = re.compile(r"инхалатор|апарат|\bуред|небулизатор|термометър", re.IGNORECASE)
# A homeopathic single remedy: the whole title is a Latin stock name and a potency ("Arnica montana 9 ch").
SINGLE_REMEDY = re.compile(r"^([A-Za-z][A-Za-z .()=-]*?)\s*\d+\s?(?:ch|сн|k|dh)?\s*$", re.IGNORECASE)

UNIT = r"(?:mg|мг|милиграма?|g|гр?|грама?|ml|мл|mcg|µg|μg|мкг|микрограма?|IU|UI|IE|%)"
NUMBER = r"(?:(?<!\w)\d{1,3}(?:\s\d{3})+|\d+)(?:[.,]\d+)?"
DOSE = re.compile(
    rf"(?:[-–:]\s*)?{NUMBER}\s*{UNIT}(?![a-zа-я])\.?(?:\s*/\s*(?:{NUMBER}\s*)?(?:{UNIT}|доза|таблетка)(?![a-zа-я]))?",
    re.IGNORECASE,
)
COMPOSITION_SECTION = re.compile(r"<h3>\s*Състав\s*</h3>(.*?)(?=<h3>|$)", re.DOTALL)
BLOCK = re.compile(r"<(?:p|li)[^>]*>(.*?)</(?:p|li)>", re.DOTALL)
SENTENCE_END = re.compile(r"(?:(?<=[а-яa-z]{5})|(?<=[)%]))\.\s+(?=[А-ЯA-Z][а-яa-z]|\d)")
LABEL = re.compile(
    r"(?:Активн\w+ веществ\w+|Активн\w+ съставк\w+|Лекарствен\w+ веществ\w+)"
    r"(?:\s+(?:в|за)\s+[^:]{1,40}?)?\s*(?::|\s-\s|\bе\b|\bса\b:?)\s*(.*)",
    re.IGNORECASE,
)
LEAD_IN = re.compile(
    r"^(?:(?:Състав|Съдържание)\b[^:]{0,60}?(?::|\s-\s|\bсъдържат?\b|$)|За\b[^:]{0,60}(?::|$)|Съдържа\s*:?"
    r"|(?:В\s+)?(?:\d|една|един|едно|всяка|всеки|всяко)[^:]{0,60}?\bсъдържат?\b\s*:?)\s*",
    re.IGNORECASE,
)
EXCIPIENTS = re.compile(r"(?:Помощни|Други|Останали\w*|Неактивни)\s+(?:вещества|съставки)", re.IGNORECASE)
SOLVENT = re.compile(
    r"[,;]?\s*\b(?:Екстра(?:гент\w*|хиращ\w* агент\w*)|екстракционен разтворител)|\s+и пречистена вода\b", re.IGNORECASE
)
# "X 1 ml от разтвора съдържа 0,5 mg X", "X, Всеки грам съдържа 1 mg X": the tail repeats the substance with its dose.
REPEATED_DOSE = re.compile(
    rf"[,;]?\s+(?:всек[иа]|всяко|един|една|едно|{NUMBER}\s?(?:ml|мл|g|г))\s[^.]*?\b(?:съдържат?|доставя)\b.*$", re.IGNORECASE
)
# "парацетамол, който облекчава болката", "фамотидин - използван за ...": one substance and its explanation.
EXPLANATION = re.compile(r",\s+(?:ко[йя]то|което|които)\b.*$|\s[-–]\s+(?=[а-я]{3}).*$")
# Statements in the running text of the description, used when the "Състав" section gives nothing.
STATED_IN_TEXT = (
    re.compile(r"\bсъдържа(?:щ\w*)?\s+(?!актив|малк|комбинац)([а-яa-z][а-яa-z -]{3,60}?)(?=\s+[-–]\s|,\s+ко[йя]то|,\s+които)"),
    re.compile(r"\bот активни вещества\s+([а-яa-z][^.:]{3,200})\."),
)
POTENCY = re.compile(r"\b(?:\d+\s?(?:CH|СН|DH|K|К)|[DCДС]\s?\d+|TM|MT|ТМ|МТ)\b")
MIXED_SCRIPT = re.compile(r"[A-Za-z]{3,}[А-Яа-я]{3,}|[А-Яа-я]{3,}[A-Za-z]{3,}")
EXCIPIENT_WORDS = re.compile(
    r"целулоза|стеарат|талк|диоксид|парабен|пречистена вода|дестилирана вода|лактоза|макрогол|захарин|сорбитол"
    r"|аромат|оцветител|багрил|вода за",
    re.IGNORECASE,
)
PROSE = re.compile(
    r"\b(?:съдържат?|ко[йя]то|което|които|използва\w*|симптом\w*|лечение\w*|профилактика\w*|облекчава\w*"
    r"|действие\w*|препоръчва\w*|прилага\w*|дозировка\w*|дневн\w*|пъти|прием\w*|употреба\w*|възрастни|деца|пациент\w*|предотвратяване|съдържание|произход\w*|източник\w*|получен\w*)\b"
    r"|\b(?i:няма|може)\b|(?-i:\b(?:се|да|не|са|е)\b)"
    # a sentence whose subject carries the definite article: "Продуктът ...", "Комбинацията ..."
    r"|^(?-i:[А-Я][а-я]+(?:ът|ят|ната|ното|ните|ията))\b",
    re.IGNORECASE,
)
PRODUCTS_QUERY = """
query($cursor: String) {
  products(first: 100, after: $cursor, query: "status:active") {
    pageInfo { hasNextPage endCursor }
    edges { node { handle title productType tags status publishedAt descriptionHtml } }
  }
}
"""


def strip_tags(markup: str) -> str:
    """Remove HTML tags the way Liquid's strip_html does: no spaces added."""
    return re.sub(r"<[^>]*>", "", markup or "")


def plain_text(markup: str) -> str:
    """Readable text of an HTML fragment: tags become spaces, entities are decoded."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup or ""))).strip()


def is_medicine(product_type: str, tags: list[str], description_html: str) -> bool:
    """The theme's medicine rule (snippets/medicine-notice.liquid)."""
    if product_type == MEDICINE_TYPE or HOMEOPATHY_TAG in tags:
        return True
    text = strip_tags(description_html).lower()
    if any(phrase in text for phrase in NOT_MEDICINE_PHRASES):
        return False
    return any(phrase in text for phrase in MEDICINE_PHRASES)


def marked_not_medicine(title: str, description_html: str) -> bool:
    """The product's own title or description says it is not a medicine."""
    return bool(DEVICE_TITLE.search(title) or NOT_MEDICINE_TEXT.search(plain_text(description_html)))


def homeopathic_stock(title: str) -> str | None:
    """The stock name of a homeopathic single remedy, from its title; None for anything else."""
    match = SINGLE_REMEDY.match(title.strip())
    return match.group(1).strip() if match else None


def _clean(item: str) -> str:
    """One stated substance without its dose, lead-in words and stray punctuation."""
    for _ in range(2):
        item = LEAD_IN.sub("", item)
    item = REPEATED_DOSE.sub("", SOLVENT.split(item)[0])
    explanation = EXPLANATION.search(item)
    if explanation and not EXPLANATION.search(explanation.group()[2:]):
        item = item[: explanation.start()]
    item = DOSE.sub("", item).replace("{", "(").replace("}", ")")
    item = re.sub(r"\(\s*\)", "", item)
    item = re.sub(r"\([^()]*\bсъдържат?\b[^()]*\)", "", item)
    item = re.sub(r"\s+([,;.)])", r"\1", item)
    item = re.sub(r"\s+", " ", item).strip(" .,;:-–/")
    item = re.sub(r"^\d+(?:[.,]\d+)?\s+(?=[^\W\d])|\s+(?:или|и|до|в)$", "", item)
    return item.strip(" .,;:-–/")


def _stated_lines(description_html: str) -> list[str]:
    """Lines of the "Състав" section, from the active-substance label on when there is one."""
    section = COMPOSITION_SECTION.search(description_html or "")
    lines = [plain_text(block) for block in BLOCK.findall(section.group(1))] if section else []
    for position, line in enumerate(lines):
        label = LABEL.search(line)
        if label:
            return [label.group(1)] + lines[position + 1 :]
    return lines


def extract_inn(description_html: str, homeopathic: bool = False) -> str | None:
    """The active substance(s) the description states, or None.

    Reads the "Състав" section; when it gives nothing, a sentence of the
    description that names the substance ("... съдържа X, който ..."). Nothing
    is inferred from the product name. A section gives nothing when it opens with prose instead of
    substances, lists excipients, or shows cut text (the crawl's cut
    marker, unbalanced brackets, a word that mixes Latin and Cyrillic).
    Prose after the first substance ends the list.
    A homeopathic product has no INN: its stocks are taken only when they
    carry a potency (D6, 9 CH, TM), not a description of their origin.
    """
    stated = _from_section(_stated_lines(description_html), homeopathic)
    if stated or homeopathic:
        return stated
    running_text = plain_text(COMPOSITION_SECTION.split(description_html or "")[0])
    for pattern in STATED_IN_TEXT:
        found = pattern.search(running_text)
        stated = found and _clean(found.group(1))
        if stated and not PROSE.search(stated):
            return stated
    return None


def _sentences(lines: list[str]):
    """Sentences of the lines, up to the excipients."""
    for line in lines:
        excipients = EXCIPIENTS.search(line)
        yield from SENTENCE_END.split(line[: excipients.start()] if excipients else line)
        if excipients:
            return


def _from_section(lines: list[str], homeopathic: bool) -> str | None:
    """The substances in the given lines, or None when they do not read as a list of substances."""
    if any(CUT_MARKER in line for line in lines):
        return None
    items: list[str] = []
    for sentence in _sentences(lines):
        item = _clean(sentence)
        if len(item) < 3 or item.casefold() in "; ".join(items).casefold():
            continue
        if PROSE.search(item):
            if not items:
                return None
            if not sentence.lstrip().startswith(("-", "–")):
                break  # running text after the list; a "- ..." line only explains the substance above it
        elif item.startswith("(") and items:
            items[-1] = f"{items[-1]} {item}"
        else:
            items.append(item)

    result = "; ".join(items)
    balanced = all(result.count(left) == result.count(right) for left, right in ("()", "[]", "{}"))
    if (
        not result
        or result.startswith("(")
        or not balanced
        or len(result) > MAX_INN_LENGTH
        or EXCIPIENT_WORDS.search(result)
        or MIXED_SCRIPT.search(result)
        or (homeopathic and not POTENCY.search(result))
    ):
        return None
    return result


def nomenclature_rows(products: list[dict]) -> tuple[list[tuple[str, str, str | None]], list[str]]:
    """Rows (trade name, handle, INN or homeopathic stock) sorted by trade name, and the titles left out as doubtful."""
    rows, left_out = [], []
    for product in products:
        title, tags, description = product["title"].strip(), product["tags"], product["descriptionHtml"]
        if product["status"] != "ACTIVE" or not product["publishedAt"] or PHARMACY_ONLY_TAG in tags:
            continue
        if not is_medicine(product["productType"], tags, description):
            continue
        if marked_not_medicine(title, description):
            left_out.append(title)
            continue
        homeopathic = HOMEOPATHY_TAG in tags
        stated = (homeopathic and homeopathic_stock(title)) or extract_inn(description, homeopathic=homeopathic)
        rows.append((title, product["handle"], stated))
    return sorted(rows, key=lambda row: row[0].casefold()), sorted(left_out)


def page_html(rows: list[tuple[str, str, str | None]], generated_on: datetime.date) -> str:
    """Body of the page: introduction, date of generation and the table."""
    body = "\n".join(
        f'<tr><td><a href="/products/{handle}">{html.escape(title)}</a></td>'
        f"<td>{html.escape(inn) if inn else NO_INN}</td></tr>"
        for title, handle, inn in rows
    )
    return (
        f"<p>{INTRODUCTION}</p>\n"
        f"<p>Дата на обновяване: {generated_on.strftime('%d.%m.%Y')} г. Брой продукти: {len(rows)}.</p>\n"
        "<table>\n<thead><tr><th>Търговско име</th>"
        "<th>Международно непатентно наименование (INN) / хомеопатичен източник</th></tr></thead>\n"
        f"<tbody>\n{body}\n</tbody>\n</table>"
    )


def fetch_products(client: ShopifyAPIClient) -> list[dict]:
    """All active products with the fields the medicine rule needs."""
    products, cursor = [], None
    while True:
        data = client.graphql_request(PRODUCTS_QUERY, {"cursor": cursor}, timeout=60)
        if data is None:
            raise SystemExit("Reading products failed; the page was not changed.")
        products += [edge["node"] for edge in data["products"]["edges"]]
        if not data["products"]["pageInfo"]["hasNextPage"]:
            return products
        cursor = data["products"]["pageInfo"]["endCursor"]


def save_page(client: ShopifyAPIClient, body_html: str, published: bool = True) -> dict:
    """Create the page, or replace its body if the handle exists. Returns the saved page."""
    found = client.rest_request("GET", f"pages.json?handle={PAGE_HANDLE}&fields=id,handle")
    if found is None:
        raise SystemExit("Reading pages failed; the page was not changed.")
    page = {"title": PAGE_TITLE, "body_html": body_html, "published": published}
    if found["pages"]:
        saved = client.rest_request("PUT", f"pages/{found['pages'][0]['id']}.json", {"page": page}, timeout=60)
    else:
        saved = client.rest_request("POST", "pages.json", {"page": {**page, "handle": PAGE_HANDLE}}, timeout=60)
    if saved is None:
        raise SystemExit("Writing the page failed.")
    return saved["page"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the medicine nomenclature page")
    parser.add_argument("--dry-run", action="store_true", help="Count only, do not write the page")
    parser.add_argument("--hidden", action="store_true", help="Save the page unpublished, for review")
    args = parser.parse_args()

    shop, token = load_shopify_credentials()[:2]
    with ShopifyAPIClient(shop, token) as client:
        rows, left_out = nomenclature_rows(fetch_products(client))
        missing = sum(1 for row in rows if row[2] is None)
        print(f"Medicines: {len(rows)}; without a stated INN: {missing}; left out as doubtful: {len(left_out)}")
        if args.dry_run:
            return
        page = save_page(client, page_html(rows, datetime.date.today()), published=not args.hidden)
        print(f"Page saved: /pages/{page['handle']} (id {page['id']}, published: {bool(page.get('published_at'))})")


if __name__ == "__main__":
    main()
