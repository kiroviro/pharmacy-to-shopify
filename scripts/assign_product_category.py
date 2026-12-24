#!/usr/bin/env python3
"""
Give the Shopify standard category to active products that have none.

A product tagged "лекарство" gets "Medicine & Drugs" even when another category
stands there. Every other product with a category stays as it is. The rules are in
src/shopify/category_mapper.py; a product they cannot name goes to --unclear.

Usage:
    python scripts/assign_product_category.py --classes <csv: handle,class>            # Dry run
    python scripts/assign_product_category.py --classes <csv> --unclear ~/unclear.csv
    python scripts/assign_product_category.py --classes <csv> --apply --backup ~/before.json
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.common.credentials import load_shopify_credentials
from src.shopify.api_client import ShopifyAPIClient
from src.shopify.category_mapper import MEDICINE, category_for

GID = "gid://shopify/TaxonomyCategory/"
BATCH = 20
PRODUCTS = """query($after:String){ products(first:250, after:$after, query:"status:active"){
  pageInfo{ hasNextPage endCursor } nodes{ id handle title tags category{ id } } } }"""


def fetch_products(client: ShopifyAPIClient) -> list[dict]:
    products, after = [], None
    while True:
        data = client.graphql_request(PRODUCTS, {"after": after}, timeout=90)
        if data is None:
            raise SystemExit("The product list could not be read; see the log")
        products += data["products"]["nodes"]
        if not data["products"]["pageInfo"]["hasNextPage"]:
            return products
        after = data["products"]["pageInfo"]["endCursor"]


def plan(products: list[dict], classes: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Split the products into changes (with the new code under "new") and unclear ones."""
    changes, unclear = [], []
    for product in products:
        current = ((product["category"] or {}).get("id") or "").removeprefix(GID)
        code = category_for(product["title"], product["tags"], classes.get(product["handle"], ""))
        if code == current or (current and code != MEDICINE):
            continue
        (changes if code else unclear).append({**product, "new": code})
    return changes, unclear


def apply(client: ShopifyAPIClient, changes: list[dict]) -> list[str]:
    """Write in batches. Returns the errors, one line per product. A second run repeats only the failed ones."""
    errors = []
    for start in range(0, len(changes), BATCH):
        batch = changes[start : start + BATCH]
        body = " ".join(
            f'p{i}: productUpdate(product:{{id:"{c["id"]}", category:"{GID}{c["new"]}"}})'
            "{ product{ category{ id } } userErrors{ message } }"
            for i, c in enumerate(batch)
        )
        data = client.graphql_request(f"mutation{{ {body} }}", timeout=90) or {}
        for i, change in enumerate(batch):
            result = data.get(f"p{i}") or {}
            written = ((result.get("product") or {}).get("category") or {}).get("id")
            if written != GID + change["new"]:
                errors.append(f"{change['handle']}: {result.get('userErrors')} {written}")
        print(f"{start + len(batch)}/{len(changes)}", flush=True)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--classes", required=True, help="CSV with the columns handle and class")
    parser.add_argument("--unclear", help="CSV file for the products no rule can name")
    parser.add_argument("--apply", action="store_true", help="Write to the shop")
    parser.add_argument("--backup", help="Backup file written before --apply (required with --apply)")
    args = parser.parse_args()
    if args.apply and not args.backup:
        parser.error("--apply needs --backup")

    with open(args.classes, encoding="utf-8-sig") as file:
        classes = {row["handle"]: row["class"] for row in csv.DictReader(file)}
    with ShopifyAPIClient(*load_shopify_credentials()) as client:
        changes, unclear = plan(fetch_products(client), classes)
        for code, count in Counter(c["new"] for c in changes).most_common():
            print(f"{count:5} {code}")
        print(f"To write: {len(changes)}; unclear: {len(unclear)}")
        if args.unclear:
            with open(args.unclear, "w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(["handle", "title", "class", "tags"])
                writer.writerows(
                    [p["handle"], p["title"], classes.get(p["handle"], ""), ", ".join(p["tags"])] for p in unclear
                )
        if not args.apply:
            return 0
        with open(args.backup, "w", encoding="utf-8") as file:
            json.dump(changes, file, ensure_ascii=False, indent=1)
        errors = apply(client, changes)
        print(f"Errors: {len(errors)}", *errors[:20], sep="\n")
        return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
