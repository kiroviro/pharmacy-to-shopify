"""Fake requests session shared by the price script tests."""

import json
from unittest.mock import MagicMock


def fake_session(source_price: float, store_price: str = "10.00") -> MagicMock:
    """Session serving the store's product JSON and the source page, both in EUR."""
    product = json.dumps({"variants": [{"price": source_price}]}).replace('"', "&quot;")
    source = MagicMock(status_code=200, text=f'<add-to-cart :product="{product}"></add-to-cart>')
    store = MagicMock(status_code=200)
    store.json.return_value = {"product": {"variants": [{"price": store_price}]}}
    session = MagicMock()
    session.get.side_effect = lambda url, **kwargs: store if "viapharma.us" in url else source
    return session
