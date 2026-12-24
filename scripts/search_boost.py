#!/usr/bin/env python3
"""
Set, check or remove the product boosts of the store search.

A boost is the product metafield `shopify--discovery--product_search_boost.queries`
(a list of search terms). The Search & Discovery app shows the same values under
"Product boosts". The list of products and terms comes from a JSON file
(default: viapharma.us-theme/backups/search-boosts-added-2026-12-24.json).

A product tagged as a medicine is never boosted. Removal takes away only the
terms of the list, so boosts added later by hand stay.

Usage:
    python scripts/search_boost.py check
    python scripts/search_boost.py apply
    python scripts/search_boost.py remove
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.common.credentials import load_shopify_credentials
from src.shopify.api_client import ShopifyAPIClient

DEFAULT_LIST = os.path.join(
    os.path.dirname(__file__), "..", "..", "viapharma.us-theme", "backups", "search-boosts-added-2026-12-24.json"
)
NAMESPACE = "shopify--discovery--product_search_boost"
KEY = "queries"
MEDICINE_TAGS = {"лекарство", "само-в-аптека"}
MAX_TERMS = 10  # limit of the Search & Discovery app
BATCH = 25  # limit of metafieldsSet

STATE_QUERY = """query($ids:[ID!]!){ nodes(ids:$ids){ ... on Product { id title status tags totalInventory
  metafield(namespace:"%s", key:"%s"){ value } } } }""" % (NAMESPACE, KEY)
SET_MUTATION = """mutation($m:[MetafieldsSetInput!]!){ metafieldsSet(metafields:$m){ userErrors{ field message } } }"""
DELETE_MUTATION = (
    """mutation($m:[MetafieldIdentifierInput!]!){ metafieldsDelete(metafields:$m){ userErrors{ field message } } }"""
)


def merged_terms(current: list[str], ours: list[str]) -> list[str]:
    """Current terms plus ours, without repeats; never more than the app allows."""
    result = list(current) + [t for t in ours if t not in current]
    if len(result) > MAX_TERMS:
        raise ValueError(f"more than {MAX_TERMS} terms: {result}")
    return result


def remaining_terms(current: list[str], ours: list[str]) -> list[str]:
    """Current terms without ours; terms added by someone else stay."""
    return [t for t in current if t not in ours]


def may_boost(product: dict) -> bool:
    """Only an active, in-stock product that is not a medicine is boosted."""
    return product["status"] == "ACTIVE" and product["totalInventory"] > 0 and not MEDICINE_TAGS & set(product["tags"])


def graphql(client: ShopifyAPIClient, query: str, variables: dict) -> dict:
    data = client.graphql_request(query, variables, timeout=60)
    if data is None:
        raise RuntimeError("GraphQL request failed (see the log above)")
    return data


def live_state(client: ShopifyAPIClient, ids: list[str]) -> dict[str, dict]:
    state = {}
    for start in range(0, len(ids), 50):
        for node in graphql(client, STATE_QUERY, {"ids": ids[start : start + 50]})["nodes"]:
            node["terms"] = json.loads(node["metafield"]["value"]) if node["metafield"] else []
            state[node["id"]] = node
    return state


def main():
    parser = argparse.ArgumentParser(description="Product boosts of the store search")
    parser.add_argument("command", choices=["check", "apply", "remove"])
    parser.add_argument("--list", default=DEFAULT_LIST, help="JSON list of products and terms")
    args = parser.parse_args()

    shop, token = load_shopify_credentials()[:2]
    client = ShopifyAPIClient(shop, token)
    wanted = {row["id"]: row["terms"] for row in json.load(open(args.list, encoding="utf-8"))}
    state = live_state(client, list(wanted))

    to_set, to_delete, refused = [], [], []
    for product_id, ours in wanted.items():
        product = state[product_id]
        if args.command == "apply":
            if not may_boost(product):
                refused.append(product["title"])
                continue
            target = merged_terms(product["terms"], ours)
        elif args.command == "remove":
            target = remaining_terms(product["terms"], ours)
        else:
            has = all(t in product["terms"] for t in ours)
            print(f"{'ok     ' if has else 'MISSING'} {product['terms']} {product['title'][:70]}")
            if has and not may_boost(product):
                refused.append(product["title"])
            continue
        if target == product["terms"]:
            continue
        if target:
            to_set.append(
                {
                    "ownerId": product_id,
                    "namespace": NAMESPACE,
                    "key": KEY,
                    "type": "list.single_line_text_field",
                    "value": json.dumps(target, ensure_ascii=False),
                }
            )
        else:
            to_delete.append({"ownerId": product_id, "namespace": NAMESPACE, "key": KEY})

    for start in range(0, len(to_set), BATCH):
        errors = graphql(client, SET_MUTATION, {"m": to_set[start : start + BATCH]})["metafieldsSet"]["userErrors"]
        if errors:
            raise RuntimeError(errors)
    for start in range(0, len(to_delete), BATCH):
        errors = graphql(client, DELETE_MUTATION, {"m": to_delete[start : start + BATCH]})["metafieldsDelete"][
            "userErrors"
        ]
        if errors:
            raise RuntimeError(errors)

    after = live_state(client, list(wanted))
    with_ours = sum(1 for pid, ours in wanted.items() if all(t in after[pid]["terms"] for t in ours))
    print(
        f"{args.command}: list {len(wanted)}, set {len(to_set)}, deleted {len(to_delete)}, "
        f"products that carry the terms now: {with_ours}"
    )
    if refused:
        print(f"NOT boostable (medicine tag, no stock or not active): {len(refused)}")
        for title in refused:
            print("  ", title)


if __name__ == "__main__":
    main()
