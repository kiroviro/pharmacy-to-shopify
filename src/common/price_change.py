"""
Shared PriceChange dataclass used by price monitoring and sync scripts.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PriceChange:
    """A detected price difference between source site and Shopify store.

    Prices are in EUR: the currency of the source site and of the store.
    """

    handle: str
    title: str
    old_price: float
    new_price: float
    change_pct: float
    source: str = "source"  # "source" (source raised) or "drift" (store drifted low)
    source_url: str = ""
    shopify_url: str = ""
