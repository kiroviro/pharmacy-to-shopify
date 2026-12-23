#!/usr/bin/env python3
"""
Price Monitoring System: benu.bg vs viapharma.us

Monitors price changes and syncs Shopify store without full re-crawl.

WORKFLOW:
1. Fetch current prices from benu.bg (source of truth)
2. Fetch current prices from viapharma.us (Shopify store)
3. Generate change report with three categories:
   - Price increases (benu.bg raised prices)
   - Price decreases (benu.bg lowered prices)
   - Drift detected (viapharma.us doesn't match benu.bg)

4. Options for syncing:
   --report-only     Just generate report, no changes
   --auto-sync       Automatically update Shopify prices
   --review          Generate report and ask for confirmation

Usage:
    # Daily monitoring (report only)
    python3 scripts/price_monitor.py --report-only

    # Sync prices to Shopify (requires API credentials)
    python3 scripts/price_monitor.py --auto-sync

    # Interactive review mode
    python3 scripts/price_monitor.py --review

    # Check specific products
    python3 scripts/price_monitor.py --handles "product-handle-1,product-handle-2"

    # Sample check (100 random products)
    python3 scripts/price_monitor.py --sample 100 --report-only

SETUP:
    Set environment variables:
    - SHOPIFY_SHOP: Your shop name (e.g., "viapharma-us")
    - SHOPIFY_ACCESS_TOKEN: Admin API access token
"""

from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from datetime import datetime

import requests

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.common.constants import BROWSER_HEADERS, USER_AGENTS
from src.common.credentials import load_shopify_credentials
from src.common.csv_utils import iter_product_rows
from src.common.price_change import PriceChange
from src.common.price_fetcher import fetch_source_price as _fetch_source_price
from src.shopify.api_client import ShopifyAPIClient

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def _chunked(items: list, size: int) -> list[list]:
    """Split a list into chunks of the given size."""
    return [items[i : i + size] for i in range(0, len(items), size)]


class PriceMonitor:
    """
    Monitor and sync prices between benu.bg and viapharma.us.

    Attributes:
        shopify_client: Shopify API client (optional, for sync)
        products: Dict mapping handle -> product info
    """

    def __init__(self, shopify_shop: str | None = None, shopify_token: str | None = None):
        self.shopify_client = None
        if shopify_shop and shopify_token:
            self.shopify_client = ShopifyAPIClient(shopify_shop, shopify_token)

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": random.choice(USER_AGENTS), **BROWSER_HEADERS})

        self.changes: list[PriceChange] = []
        self._checked_count: int = 0

    def fetch_source_price(self, handle: str) -> tuple[float | None, str | None]:
        """Fetch live price (EUR) from source site via shared helper."""
        return _fetch_source_price(self.session, handle)

    def fetch_shopify_prices(self, handles: list[str]) -> dict[str, tuple[float | None, str | None]]:
        """
        Fetch prices from Shopify using batched GraphQL queries.

        Batches handles into groups of 50 and uses products(query:...)
        to fetch multiple products per request (instead of N+1 individual
        productByHandle calls).

        Args:
            handles: List of product handles

        Returns:
            Dict mapping handle -> (price, error)
        """
        if not self.shopify_client:
            return {h: (None, "No Shopify client") for h in handles}

        results = {}

        query = """
        query getProducts($query: String!, $first: Int!) {
            products(query: $query, first: $first) {
                pageInfo { hasNextPage }
                edges {
                    node {
                        handle
                        variants(first: 1) {
                            edges {
                                node {
                                    price
                                }
                            }
                        }
                    }
                }
            }
        }
        """

        for batch in _chunked(handles, 50):
            filter_str = " OR ".join(f"handle:{h}" for h in batch)
            try:
                data = self.shopify_client.graphql_request(
                    query, {"query": filter_str, "first": len(batch)}
                )
                if data and data.get("products"):
                    products_data = data["products"]
                    if products_data.get("pageInfo", {}).get("hasNextPage"):
                        logger.warning(
                            "Shopify returned a truncated page for batch of %d handles — "
                            "some prices may be missing. Reduce batch size if this persists.",
                            len(batch),
                        )
                    for edge in products_data.get("edges", []):
                        node = edge["node"]
                        variants = node.get("variants", {}).get("edges", [])
                        if variants:
                            price = float(variants[0]["node"]["price"])
                            results[node["handle"]] = (price, None)
                        else:
                            results[node["handle"]] = (None, "No variants")
            except Exception as e:
                # On batch failure, mark all handles in batch as errored
                for h in batch:
                    if h not in results:
                        results[h] = (None, str(e)[:50])

            time.sleep(0.3)  # Rate limit between batches

        # Mark any handles not returned by Shopify
        for h in handles:
            if h not in results:
                results[h] = (None, "Not found")

        return results

    def load_products_from_csv(self, csv_path: str) -> list[str]:
        """
        Load product handles from existing Shopify CSV.

        Args:
            csv_path: Path to products.csv

        Returns:
            List of product handles
        """
        handles = []
        for row in iter_product_rows(csv_path):
            handle = row.get("URL handle", "").strip()
            if handle:
                handles.append(handle)
        return handles

    def compare_prices(
        self,
        handles: list[str],
        delay: float = 0.5,
        progress_callback=None,
    ) -> list[PriceChange]:
        """
        Compare prices between benu.bg and Shopify.

        Args:
            handles: Product handles to check
            delay: Delay between requests
            progress_callback: Optional callback(current, total)

        Returns:
            List of detected price changes
        """
        changes = []
        total = len(handles)

        # Batch fetch Shopify prices if client available
        shopify_prices = {}
        if self.shopify_client:
            logger.info("Fetching prices from Shopify...")
            shopify_prices = self.fetch_shopify_prices(handles)

        self._checked_count = total
        logger.info("Comparing %d products with benu.bg...", total)

        for i, handle in enumerate(handles, 1):
            if progress_callback:
                progress_callback(i, total)

            # Fetch benu.bg price
            benu_eur, benu_error = self.fetch_source_price(handle)

            if benu_error:
                logger.debug("Skipping %s: %s", handle, benu_error)
                continue

            # Compare with Shopify (both prices are in EUR)
            if handle in shopify_prices:
                shopify_price, shopify_error = shopify_prices[handle]
                if shopify_price and benu_eur:
                    diff = abs(shopify_price - benu_eur)
                    tolerance = max(0.26, benu_eur * 0.02)  # 2% or 0.26 EUR (was 0.50 BGN)

                    if diff > tolerance:
                        change_pct = ((benu_eur - shopify_price) / shopify_price) * 100
                        changes.append(PriceChange(
                            handle=handle,
                            title=handle[:40],  # Will be enriched later
                            old_price=shopify_price,
                            new_price=benu_eur,
                            change_pct=change_pct,
                            source="benu" if benu_eur > shopify_price else "drift",
                        ))

            time.sleep(delay)

        self.changes = changes
        return changes

    def generate_report(self, changes: list[PriceChange]) -> str:
        """Generate human-readable price change report."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M")

        lines = [
            "=" * 80,
            f"PRICE MONITORING REPORT - {now}",
            "=" * 80,
            "",
            f"Products checked: {self._checked_count or 'N/A'}",
            f"Price changes detected: {len(changes)}",
            "",
        ]

        if not changes:
            lines.append("✓ All prices are in sync!")
            lines.append("")
            return "\n".join(lines)

        # Group by change type
        increases = [c for c in changes if c.change_pct > 0]
        decreases = [c for c in changes if c.change_pct < 0]

        if increases:
            lines.append("-" * 80)
            lines.append(f"PRICE INCREASES ({len(increases)} products)")
            lines.append("-" * 80)
            for c in sorted(increases, key=lambda x: -x.change_pct):
                lines.append(
                    f"  {c.handle[:50]}..."
                    f"\n    {c.old_price:.2f} → {c.new_price:.2f} EUR (+{c.change_pct:.1f}%)"
                )
            lines.append("")

        if decreases:
            lines.append("-" * 80)
            lines.append(f"PRICE DECREASES ({len(decreases)} products)")
            lines.append("-" * 80)
            for c in sorted(decreases, key=lambda x: x.change_pct):
                lines.append(
                    f"  {c.handle[:50]}..."
                    f"\n    {c.old_price:.2f} → {c.new_price:.2f} EUR ({c.change_pct:.1f}%)"
                )
            lines.append("")

        lines.append("=" * 80)
        return "\n".join(lines)

    def sync_to_shopify(self, changes: list[PriceChange], dry_run: bool = True) -> int:
        """
        Update Shopify prices using Admin API.

        Args:
            changes: List of price changes to apply
            dry_run: If True, don't actually update

        Returns:
            Number of products updated
        """
        if not self.shopify_client:
            logger.error("No Shopify client configured")
            return 0

        if dry_run:
            logger.info("[DRY RUN] Would update %d products", len(changes))
            return 0

        # GraphQL mutation to update variant price.
        # productVariantUpdate no longer exists in the Admin API; the bulk
        # mutation takes the product id and a list of variants.
        mutation = """
        mutation productVariantsBulkUpdate($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
            productVariantsBulkUpdate(productId: $productId, variants: $variants) {
                productVariants {
                    id
                    price
                }
                userErrors {
                    field
                    message
                }
            }
        }
        """

        updated = 0
        for change in changes:
            # First, get the product ID and the variant ID
            query = """
            query getProductVariant($handle: String!) {
                productByHandle(handle: $handle) {
                    id
                    variants(first: 1) {
                        edges {
                            node {
                                id
                            }
                        }
                    }
                }
            }
            """

            data = self.shopify_client.graphql_request(query, {"handle": change.handle})
            if not data or not data.get("productByHandle"):
                logger.warning("Product not found: %s", change.handle)
                continue

            variants = data["productByHandle"].get("variants", {}).get("edges", [])
            if not variants:
                logger.warning("No variants for: %s", change.handle)
                continue

            variant_id = variants[0]["node"]["id"]

            # Update the price
            result = self.shopify_client.graphql_request(
                mutation,
                {
                    "productId": data["productByHandle"]["id"],
                    "variants": [{"id": variant_id, "price": str(change.new_price)}],
                },
            )

            if result:
                user_errors = result.get("productVariantsBulkUpdate", {}).get("userErrors", [])
                if user_errors:
                    logger.error("Error updating %s: %s", change.handle, user_errors)
                else:
                    updated += 1
                    logger.info("Updated %s: %.2f EUR", change.handle, change.new_price)

            time.sleep(0.5)  # Rate limit

        return updated


def main():
    parser = argparse.ArgumentParser(
        description="Monitor and sync prices between benu.bg and viapharma.us"
    )
    parser.add_argument(
        "--csv",
        default="data/benu.bg/raw/products.csv",
        help="Path to products CSV (for handle list)",
    )
    parser.add_argument(
        "--handles",
        help="Comma-separated list of specific handles to check",
    )
    parser.add_argument(
        "--sample",
        type=int,
        help="Check random sample of N products",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Generate report without syncing",
    )
    parser.add_argument(
        "--auto-sync",
        action="store_true",
        help="Automatically sync prices to Shopify",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay between requests (seconds)",
    )
    parser.add_argument(
        "--output",
        help="Save report to file",
    )

    args = parser.parse_args()

    # Get Shopify credentials (env vars → .shopify_token.json)
    shop, token = load_shopify_credentials()

    if args.auto_sync and not (shop and token):
        logger.error("Shopify credentials not found. Set SHOPIFY_SHOP/SHOPIFY_ACCESS_TOKEN or run shopify_oauth.py")
        sys.exit(1)

    # Initialize monitor
    monitor = PriceMonitor(shop, token)

    # Get handles to check
    if args.handles:
        handles = [h.strip() for h in args.handles.split(",")]
    elif os.path.exists(args.csv):
        handles = monitor.load_products_from_csv(args.csv)
        logger.info("Loaded %d products from %s", len(handles), args.csv)
    else:
        logger.error("No products to check. Provide --csv or --handles")
        sys.exit(1)

    # Sample if requested
    if args.sample and len(handles) > args.sample:
        handles = random.sample(handles, args.sample)
        logger.info("Sampling %d random products", args.sample)

    # Compare prices
    def progress(current, total):
        if current % 10 == 0:
            print(f"  Progress: {current}/{total} ({current * 100 // total}%)", end="\r")

    changes = monitor.compare_prices(handles, delay=args.delay, progress_callback=progress)
    print()  # Clear progress line

    # Generate report
    report = monitor.generate_report(changes)
    print(report)

    # Save report if requested
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(report)
        logger.info("Report saved to %s", args.output)

    # Sync to Shopify if requested
    if args.auto_sync and changes:
        updated = monitor.sync_to_shopify(changes, dry_run=False)
        logger.info("Updated %d products in Shopify", updated)

    # Exit with code based on changes
    sys.exit(0 if not changes else 1)


if __name__ == "__main__":
    main()
