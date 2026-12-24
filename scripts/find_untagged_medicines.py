#!/usr/bin/env python3
"""
Find active products that look like medicines but lack the tag "лекарство".

The tag is the one mark of a medicine (theme notice, no discounts, the
nomenclature page). A new product does not get it by itself, so run this
after every product import. Three signals per untagged product:

- description: says "лекарствен продукт" (or names a leaflet and an active
  substance) and never "хранителна добавка", "медицинско изделие" etc.;
- category: tagged "Хомеопатия";
- register: the whole trade name opens the title and is in the register of
  the Drug Agency (bda.bg, monthly XLSX).

Two or more signals: "likely"; one: "check" (a person decides).

The register is read from --register, or fetched from bda.bg into a
temporary folder (never into the repo).

Usage:
    python scripts/find_untagged_medicines.py                        # Dry run: list only
    python scripts/find_untagged_medicines.py --register ~/IAL_Register_11_2026.xlsx
    python scripts/find_untagged_medicines.py --apply --backup ~/before.json
        # Tag the "likely" ones and clear their crossed-out price; the
        # backup (tags and prices before) is written first
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from urllib.parse import urljoin

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from scripts.build_medicine_nomenclature import HOMEOPATHY_TAG, MEDICINE_TAG, plain_text
from src.common.credentials import load_shopify_credentials
from src.shopify.api_client import ShopifyAPIClient

REGISTER_PAGE = "https://www.bda.bg/bg/регистри/регистри-на-лекарствени-продукти"
REGISTER_LINK = re.compile(r'href="([^"]*IAL_Register_\d{1,2}_\d{4}\.xlsx)"', re.IGNORECASE)

MEDICINE_WORDS = re.compile(r"лекарствен продукт|лекарственият продукт|лекарствено средство", re.IGNORECASE)
LEAFLET = re.compile(r"листовка", re.IGNORECASE)
ACTIVE_SUBSTANCE = re.compile(r"активн\w* веществ|лекарствен\w* веществ", re.IGNORECASE)
NOT_A_MEDICINE = re.compile(
    r"хранителн\w* добавк|медицинск\w* издели|козметич\w* (?:продукт|средство)|нелекарствен|\bне (?:е |са )?лекарств",
    re.IGNORECASE,
)
# Words that end a trade name: forms, units, prepositions.
NAME_END = re.compile(
    r"^(?:таблет|капсул|сироп|крем|разтвор|спрей|прах|капки|суспенз|филмир|ефервес|перорал|пастил|"
    r"супозитор|вагинал|емулс|унгвент|гранул|пилул|дермал|назал|обвит|дъвч|течност|саше|солуц|инжекц|"
    r"сублингв|стомашно|твърд|меки|лечеб|шампоан|пластир|мехлем|очни|ушни|"
    r"tablet|capsul|syrup|cream|solution|spray|powder|drops|gel|ointment)\w*$"
    r"|^(?:гел|маз|лак|за|при|с|и|в|на|от|x|х|mg|ml|g|мг|мл|гр?)$",
    re.IGNORECASE,
)
# A register name made of one of these words alone names a substance, not a product.
GENERIC = {
    "витамин",
    "vitamin",
    "магнезий",
    "magnesium",
    "калций",
    "calcium",
    "цинк",
    "zinc",
    "желязо",
    "глюкоза",
    "тинктура",
    "масло",
    "спирт",
    "вода",
    "разтвор",
    "натриев",
    "калиев",
    "йод",
    "alpha",
    "alfa",
    "алфа",
    "валериана",
    "арника",
    "ехинацея",
    "глог",
    "лайка",
    "невен",
}
MIN_NAME_LETTERS = 5

PRODUCTS_QUERY = """
query($cursor: String) {
  products(first: 100, after: $cursor, query: "status:active") {
    pageInfo { hasNextPage endCursor }
    edges { node { id handle title status tags descriptionHtml
      variants(first: 50) { nodes { id price compareAtPrice } } } }
  }
}
"""


def words(text: str) -> list[str]:
    """Lower-case words of a name, punctuation dropped."""
    return re.findall(r"[0-9a-zа-я]+(?:[.,][0-9]+)?", (text or "").lower().replace("ё", "е"))


def name_key(text: str) -> tuple[str, ...]:
    """The leading words of a name up to the first number or form word."""
    key = []
    for word in words(text):
        if re.search(r"\d", word) or NAME_END.match(word):
            break
        key.append(word)
    return tuple(key)


def description_says_medicine(description_html: str) -> bool:
    """The description calls the product a medicine and never something else."""
    text = plain_text(description_html)
    if NOT_A_MEDICINE.search(text):
        return False
    return bool(MEDICINE_WORDS.search(text) or (LEAFLET.search(text) and ACTIVE_SUBSTANCE.search(text)))


def load_register(path: str) -> dict[str, list[tuple[tuple[str, ...], str, str]]]:
    """Register rows indexed by the first word of the trade name: word -> [(name key, reg. no, mode)]."""
    from openpyxl import load_workbook

    sheet = load_workbook(path, read_only=True).worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    header = [str(cell or "").strip() for cell in next(rows)]
    column = {name: header.index(name) for name in ("Рег. №", "Търговско име", "Описание", "Режим на предписване")}
    index: dict[str, list[tuple[tuple[str, ...], str, str]]] = {}
    for row in rows:
        number = str(row[column["Рег. №"]] or "").strip()
        mode = str(row[column["Режим на предписване"]] or "").strip()
        description = str(row[column["Описание"]] or "")
        cyrillic = re.search(r"[А-Яа-я]", description)
        names = {
            name_key(str(row[column["Търговско име"]] or "")),
            name_key(description[cyrillic.start() :] if cyrillic else ""),
        }
        for key in names:
            if not key or (len(key) == 1 and (len(key[0]) < MIN_NAME_LETTERS or key[0] in GENERIC)):
                continue
            entry = (key, number, mode)
            if entry not in index.setdefault(key[0], []):
                index[key[0]].append(entry)
    return index


def register_match(title: str, index: dict) -> list[tuple[str, str]]:
    """(reg. no, mode) of the register entries whose whole trade name opens the title."""
    title_words = words(title)
    if not title_words:
        return []
    found = []
    for key, number, mode in index.get(title_words[0], ()):
        if tuple(title_words[: len(key)]) == key and (number, mode) not in found:
            found.append((number, mode))
    return found


def signals(product: dict, index: dict) -> list[str]:
    """The medicine signals of one product."""
    found = []
    if description_says_medicine(product["descriptionHtml"]):
        found.append("description")
    if HOMEOPATHY_TAG in product["tags"]:
        found.append("homeopathy")
    matches = register_match(product["title"], index)
    if matches:
        found.append("register " + ", ".join(f"{number} ({mode})" for number, mode in matches[:3]))
    return found


def candidates(products: list[dict], index: dict) -> list[dict]:
    """Untagged active products with at least one signal; "likely" first."""
    out = []
    for product in products:
        if product["status"] != "ACTIVE" or MEDICINE_TAG in product["tags"]:
            continue
        found = signals(product, index)
        if found:
            out.append({**product, "signals": found, "verdict": "likely" if len(found) >= 2 else "check"})
    return sorted(out, key=lambda item: (item["verdict"] != "likely", item["title"].casefold()))


def register_url(page_html: str, page_url: str = REGISTER_PAGE) -> str:
    """Address of the register XLSX linked from the register page."""
    match = REGISTER_LINK.search(page_html)
    if not match:
        raise SystemExit("The register page links no IAL_Register_*.xlsx; pass --register.")
    return urljoin(page_url, match.group(1))


def fetch_register_file(session: requests.Session, folder: str) -> str:
    """Save the current register into folder; returns the file path."""
    page = session.get(REGISTER_PAGE, timeout=60)
    page.raise_for_status()
    url = register_url(page.text)
    data = session.get(url, timeout=120)
    data.raise_for_status()
    path = os.path.join(folder, url.rsplit("/", 1)[-1])
    with open(path, "wb") as file:
        file.write(data.content)
    return path


def fetch_products(client: ShopifyAPIClient) -> list[dict]:
    """All active products with id, tags, description and variant prices."""
    products, cursor = [], None
    while True:
        data = client.graphql_request(PRODUCTS_QUERY, {"cursor": cursor}, timeout=60)
        if data is None:
            raise SystemExit("Reading products failed; nothing was changed.")
        products += [edge["node"] for edge in data["products"]["edges"]]
        if not data["products"]["pageInfo"]["hasNextPage"]:
            return products
        cursor = data["products"]["pageInfo"]["endCursor"]


TAG_MUTATION = "mutation($id: ID!, $tags: [String!]!) { tagsAdd(id: $id, tags: $tags) { userErrors { message } } }"
PRICE_MUTATION = (
    "mutation($p: ID!, $v: [ProductVariantsBulkInput!]!) {"
    " productVariantsBulkUpdate(productId: $p, variants: $v) { userErrors { message } } }"
)


def apply(client: ShopifyAPIClient, likely: list[dict], backup_path: str) -> int:
    """Write the backup, then tag each product and clear its crossed-out prices. Returns the count of errors."""
    kept = [{key: product[key] for key in ("id", "handle", "title", "tags", "variants")} for product in likely]
    with open(backup_path, "w", encoding="utf-8") as file:
        json.dump({"taken": time.strftime("%Y-%m-%dT%H:%M:%S"), "products": kept}, file, ensure_ascii=False, indent=1)
    errors = 0
    for product in likely:
        data = client.graphql_request(TAG_MUTATION, {"id": product["id"], "tags": [MEDICINE_TAG]})
        errors += 1 if data is None or data["tagsAdd"]["userErrors"] else 0
        crossed = [{"id": v["id"], "compareAtPrice": None} for v in product["variants"]["nodes"] if v["compareAtPrice"]]
        if crossed:
            data = client.graphql_request(PRICE_MUTATION, {"p": product["id"], "v": crossed})
            errors += 1 if data is None or data["productVariantsBulkUpdate"]["userErrors"] else 0
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description="List untagged products that look like medicines")
    parser.add_argument("--register", help="Register XLSX of the Drug Agency (default: fetched from bda.bg)")
    parser.add_argument("--apply", action="store_true", help='Tag the "likely" ones and clear their crossed-out price')
    parser.add_argument("--backup", help="Backup file written before --apply (required with --apply)")
    args = parser.parse_args()
    if args.apply and not args.backup:
        parser.error("--apply needs --backup")

    with tempfile.TemporaryDirectory() as folder:
        index = load_register(args.register or fetch_register_file(requests.Session(), folder))
    shop, token = load_shopify_credentials()[:2]
    with ShopifyAPIClient(shop, token) as client:
        found = candidates(fetch_products(client), index)
        for item in found:
            print(f"{item['verdict']:6}  {item['title']}  [{'; '.join(item['signals'])}]  /products/{item['handle']}")
        likely = [item for item in found if item["verdict"] == "likely"]
        print(
            f"Untagged products that look like medicines: {len(found)} (likely {len(likely)}, check {len(found) - len(likely)})"
        )
        if not args.apply:
            return
        errors = apply(client, likely, args.backup)
        print(f"Tagged: {len(likely)}; errors: {errors}. Backup: {args.backup}")
        print("Next: scripts/tag_discounted_products.py, then scripts/build_medicine_nomenclature.py; fill custom.inn.")


if __name__ == "__main__":
    main()
