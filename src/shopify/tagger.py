"""
Shopify Discount Tagger

Tags products as discounted based on compare_at_price vs price, and keeps a
second tag on products reduced by at least 20%.
Uses Shopify GraphQL Admin API with batched mutations for efficiency.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from .api_client import ShopifyAPIClient

logger = logging.getLogger(__name__)

PRODUCTS_QUERY = """
query products($cursor: String) {
    products(first: 250, after: $cursor) {
        edges {
            node {
                id
                tags
                variants(first: 100) {
                    edges {
                        node {
                            compareAtPrice
                            price
                        }
                    }
                }
            }
        }
        pageInfo {
            hasNextPage
            endCursor
        }
    }
}
"""

BATCH_SIZE = 10  # mutations per GraphQL request

DEEP_DISCOUNT_TAG = "Намаление 20+"
DEEP_DISCOUNT_MIN = Decimal("0.20")  # (compare_at - price) / compare_at
PHARMACY_ONLY_TAG = "само-в-аптека"
MEDICINE_TAG = "лекарство"
# A medicine is never shown as reduced: a price promotion of a medicine is advertising
# (ЗЛПХМ чл. 244, ал. 1; чл. 246, ал. 4). Pharmacy-only products are not sold online at all.
EXCLUDED_TAGS = (PHARMACY_ONLY_TAG, MEDICINE_TAG)


class DiscountTagger:
    """
    Tags Shopify products based on discount status.

    A product is "discounted" if any variant has
    compare_at_price > price (and compare_at_price > 0). It also gets
    DEEP_DISCOUNT_TAG if any variant is reduced by DEEP_DISCOUNT_MIN or more.
    A product tagged with one of EXCLUDED_TAGS gets neither tag and loses the ones it has.

    Usage:
        tagger = DiscountTagger(shop="store", access_token="shpat_xxx")
        tagger.run()
    """

    def __init__(
        self,
        shop: str,
        access_token: str,
        dry_run: bool = False,
        tag: str = "Намаление",
    ):
        self.client = ShopifyAPIClient(shop, access_token)
        self.dry_run = dry_run
        self.tag = tag

        # Stats
        self.total = 0
        self.added = 0
        self.removed = 0
        self.failed = 0
        self.already_correct = 0
        self.changes: Counter = Counter()  # (tag, "tagsAdd" | "tagsRemove") -> products

    @staticmethod
    def _max_discount(product: dict) -> Decimal:
        """Largest (compare_at - price) / compare_at over the variants; 0 if none is reduced."""
        best = Decimal(0)
        for edge in product.get("variants", {}).get("edges", []):
            variant = edge["node"]
            compare_at = variant.get("compareAtPrice")
            price = variant.get("price")

            if not compare_at or not price:
                continue

            # Decimal, not float: 0.35 -> 0.28 is exactly 20%, a float says 19.99…%
            try:
                compare_at_d = Decimal(str(compare_at))
                price_d = Decimal(str(price))
                if compare_at_d > price_d and compare_at_d > 0:
                    best = max(best, (compare_at_d - price_d) / compare_at_d)
            except (InvalidOperation, ValueError, TypeError):
                continue

        return best

    def tag_actions(self, product: dict) -> dict[str, str]:
        """
        Changes a product needs, per managed tag.

        Returns:
            {tag: "add" | "remove"} for self.tag and DEEP_DISCOUNT_TAG;
            a tag that is already correct is left out.
        """
        current = product.get("tags", [])
        excluded = any(tag in current for tag in EXCLUDED_TAGS)
        discount = Decimal(0) if excluded else self._max_discount(product)
        wanted = {
            self.tag: discount > 0,
            DEEP_DISCOUNT_TAG: discount >= DEEP_DISCOUNT_MIN,
        }

        actions = {}
        for tag, is_wanted in wanted.items():
            if is_wanted and tag not in current:
                actions[tag] = "add"
            elif not is_wanted and tag in current:
                actions[tag] = "remove"
        return actions

    def classify_product(self, product: dict) -> str | None:
        """
        Classify a product's action needed for the main tag (self.tag).

        Returns:
            "add" if tag should be added,
            "remove" if tag should be removed,
            None if no change needed.
        """
        return self.tag_actions(product).get(self.tag)

    def _mutate_tags_batch(self, operation: str, product_ids: list[str], tag: str | None = None) -> int:
        """
        Execute a batched tag mutation for multiple products.

        Args:
            operation: "tagsAdd" or "tagsRemove"
            product_ids: list of Shopify product GIDs
            tag: tag to add or remove (default: self.tag)

        Returns:
            Number of successfully mutated products.
        """
        if self.dry_run or not product_ids:
            return len(product_ids)

        _VALID_OPS = ("tagsAdd", "tagsRemove")
        if operation not in _VALID_OPS:
            raise ValueError(f"Invalid tag operation: {operation!r} (expected one of {_VALID_OPS})")
        tag = tag or self.tag

        # Build aliased mutations: t0: tagsAdd(...), t1: tagsAdd(...), ...
        fragments = []
        for i, pid in enumerate(product_ids):
            escaped_id = pid.replace("\\", "\\\\").replace('"', '\\"')
            escaped_tag = tag.replace("\\", "\\\\").replace('"', '\\"')
            fragments.append(
                f't{i}: {operation}(id: "{escaped_id}", tags: ["{escaped_tag}"]) {{ userErrors {{ field message }} }}'
            )

        query = "mutation {\n" + "\n".join(fragments) + "\n}"
        result = self.client.graphql_request(query)

        if not result:
            logger.error("Batch %s failed entirely (%d products)", operation, len(product_ids))
            return 0

        success = 0
        for i, pid in enumerate(product_ids):
            alias = f"t{i}"
            entry = result.get(alias, {})
            errors = entry.get("userErrors", [])
            if errors:
                logger.error("Failed %s on %s: %s", operation, pid, errors)
            else:
                success += 1

        return success

    def run(self) -> None:
        """Process all products and update tags."""
        # Reset stats for re-runs
        self.total = 0
        self.added = 0
        self.removed = 0
        self.failed = 0
        self.already_correct = 0
        self.changes = Counter()

        cursor = None
        page = 0
        batches: dict[tuple[str, str], list[str]] = defaultdict(list)  # (operation, tag) -> ids

        while True:
            page += 1
            logger.info("Fetching products page %d...", page)

            result = self.client.graphql_request(
                PRODUCTS_QUERY,
                {"cursor": cursor},
            )
            if not result:
                logger.error("Failed to fetch products")
                break

            products_data = result.get("products", {})
            edges = products_data.get("edges", [])

            if not edges:
                break

            for edge in edges:
                product = edge["node"]
                self.total += 1
                actions = self.tag_actions(product)

                if not actions:
                    self.already_correct += 1

                for tag, action in actions.items():
                    operation = "tagsAdd" if action == "add" else "tagsRemove"
                    batch = batches[(operation, tag)]
                    batch.append(product["id"])

                    # Flush a batch when full
                    if len(batch) >= BATCH_SIZE:
                        self._flush_batch(operation, batches.pop((operation, tag)), tag)

            page_info = products_data.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info["endCursor"]

        # Flush remaining
        for (operation, tag), product_ids in batches.items():
            self._flush_batch(operation, product_ids, tag)

        self._print_summary()

    def _flush_batch(self, operation: str, product_ids: list[str], tag: str | None = None) -> None:
        """Flush a batch of tag mutations and update stats."""
        tag = tag or self.tag
        is_add = operation == "tagsAdd"
        success = self._mutate_tags_batch(operation, product_ids, tag)
        failed = len(product_ids) - success
        self.changes[(tag, operation)] += success

        if is_add:
            self.added += success
        else:
            self.removed += success
        self.failed += failed

        if success:
            verb = "Added" if is_add else "Removed"
            logger.debug("%s tag on %d products", verb, success)
        if failed:
            verb = "add" if is_add else "remove"
            logger.error("Failed to %s tag on %d products", verb, failed)

    def _print_summary(self) -> None:
        """Print tagging summary."""
        print("\n" + "=" * 60)
        print("DISCOUNT TAGGING SUMMARY")
        print("=" * 60)
        if self.dry_run:
            print("  DRY RUN — no changes were made")
        print(f"  Total products scanned: {self.total}")
        print(f"  Tag added:              {self.added}")
        print(f"  Tag removed:            {self.removed}")
        for tag in (self.tag, DEEP_DISCOUNT_TAG):
            print(f"    {tag}: +{self.changes[(tag, 'tagsAdd')]} / -{self.changes[(tag, 'tagsRemove')]}")
        print(f"  Already correct:        {self.already_correct}")
        if self.failed:
            print(f"  Failed:                 {self.failed}")
        print("=" * 60)
