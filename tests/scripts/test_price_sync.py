"""Tests for scripts/price_sync.py"""

import contextlib
import csv
import io
from unittest.mock import MagicMock, patch

import pytest

from scripts.price_sync import (
    compare_prices,
    fetch_shopify_price,
    generate_shopify_csv,
    load_handles_from_csv,
    print_summary,
)
from src.common.price_change import PriceChange
from tests.scripts.fake_session import fake_session

# ── fetch_shopify_price ──────────────────────────────────────────────────────


class TestFetchShopifyPrice:
    def test_parses_price_correctly(self):
        session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "product": {
                "variants": [{"price": "19.99"}],
            }
        }
        session.get.return_value = mock_resp

        eur, err = fetch_shopify_price(session, "test-product")

        assert eur == 19.99
        assert err is None

    def test_handles_404(self):
        session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        session.get.return_value = mock_resp

        eur, err = fetch_shopify_price(session, "nonexistent")

        assert eur is None
        assert "Not found" in err

    def test_handles_no_variants(self):
        session = MagicMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"product": {"variants": []}}
        session.get.return_value = mock_resp

        eur, err = fetch_shopify_price(session, "no-variants")

        assert eur is None
        assert err == "No variants"

    def test_handles_exception(self):
        session = MagicMock()
        session.get.side_effect = ConnectionError("Network error")

        eur, err = fetch_shopify_price(session, "error-product")

        assert eur is None
        assert err is not None


# ── load_handles_from_csv ────────────────────────────────────────────────────


class TestLoadHandlesFromCSV:
    def test_loads_handles_and_titles(self, tmp_path):
        csv_file = tmp_path / "products.csv"
        csv_file.write_text(
            "Title,URL handle\n"
            "Product A,product-a\n"
            "Product B,product-b\n",
            encoding="utf-8",
        )

        result = load_handles_from_csv(str(csv_file))

        assert result == [("product-a", "Product A"), ("product-b", "Product B")]

    def test_skips_rows_without_title(self, tmp_path):
        csv_file = tmp_path / "products.csv"
        csv_file.write_text(
            "Title,URL handle\n"
            "Product A,product-a\n"
            ",variant-row\n"
            "Product B,product-b\n",
            encoding="utf-8",
        )

        result = load_handles_from_csv(str(csv_file))

        assert len(result) == 2
        assert result[0][0] == "product-a"
        assert result[1][0] == "product-b"

    def test_skips_rows_without_handle(self, tmp_path):
        csv_file = tmp_path / "products.csv"
        csv_file.write_text(
            "Title,URL handle\n"
            "Product A,product-a\n"
            "No Handle,\n",
            encoding="utf-8",
        )

        result = load_handles_from_csv(str(csv_file))

        assert len(result) == 1


# ── compare_prices ───────────────────────────────────────────────────────────


class TestComparePrices:
    def test_detects_price_increase(self):
        products = [("prod-a", "Product A")]

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            return_value=(10.00, None),
        ), patch(
            "scripts.price_sync.fetch_source_price",
            return_value=(15.00, None),
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 1
        assert changes[0].change_pct > 0
        assert changes[0].new_price == 15.00

    def test_detects_price_decrease(self):
        products = [("prod-a", "Product A")]

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            return_value=(20.00, None),
        ), patch(
            "scripts.price_sync.fetch_source_price",
            return_value=(10.00, None),
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 1
        assert changes[0].change_pct < 0

    def test_ignores_within_tolerance(self):
        products = [("prod-a", "Product A")]

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            return_value=(10.00, None),
        ), patch(
            "scripts.price_sync.fetch_source_price",
            return_value=(10.10, None),
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 0

    def test_skips_shopify_error(self):
        products = [("prod-a", "Product A")]

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            return_value=(None, "Not found on Shopify"),
        ), patch(
            "scripts.price_sync.fetch_source_price",
            return_value=(10.00, None),
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 0

    def test_skips_benu_error(self):
        products = [("prod-a", "Product A")]

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            return_value=(10.00, None),
        ), patch(
            "scripts.price_sync.fetch_source_price",
            return_value=(None, "Product not found (404)"),
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 0

    def test_multiple_products(self):
        products = [
            ("prod-a", "Product A"),
            ("prod-b", "Product B"),
        ]

        shopify_prices = {
            "prod-a": (10.00, None),
            "prod-b": (20.00, None),
        }
        benu_prices = {
            "prod-a": (15.00, None),  # increase
            "prod-b": (20.10, None),  # within tolerance
        }

        with patch(
            "scripts.price_sync.fetch_shopify_price",
            side_effect=lambda s, h: shopify_prices[h],
        ), patch(
            "scripts.price_sync.fetch_source_price",
            side_effect=lambda s, h: benu_prices[h],
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices(products, delay=0)

        assert len(changes) == 1
        assert changes[0].handle == "prod-a"


# ── Same currency on both sides (store base currency is EUR since 2026-03-09) ─


class TestSameCurrency:
    @pytest.mark.parametrize(
        ("source_price", "expected"),
        [
            (10.00, []),  # equal prices are no change
            (10.26, []),  # within the 0.26 EUR tolerance
            (10.27, [(10.00, 10.27)]),  # over the tolerance
        ],
    )
    def test_compares_store_and_source_without_conversion(self, source_price, expected):
        with patch(
            "scripts.price_sync._get_session", return_value=fake_session(source_price)
        ), patch("scripts.price_sync.time.sleep"):
            changes = compare_prices([("prod-a", "Product A")], delay=0, verbose=False)

        assert [(c.old_price, c.new_price) for c in changes] == expected

    def test_summary_labels_the_currency(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            print_summary([PriceChange("prod-a", "Product A", 10.0, 12.0, 20.0)])

        assert "10.00 → 12.00 EUR" in output.getvalue()


# ── generate_shopify_csv ─────────────────────────────────────────────────────


class TestGenerateShopifyCSV:
    def test_writes_correct_columns(self, tmp_path):
        output = tmp_path / "updates.csv"
        changes = [
            PriceChange(
                handle="prod-a",
                title="Product A",
                old_price=10.00,
                new_price=15.00,
                change_pct=50.0,
                source_url="https://benu.bg/prod-a",
                shopify_url="https://viapharma.us/products/prod-a",
            ),
        ]

        generate_shopify_csv(changes, str(output))

        with open(output, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert len(rows) == 1
        assert rows[0]["Handle"] == "prod-a"
        assert rows[0]["Variant Price"] == "15.00"
        assert "Title" in rows[0]

    def test_handles_empty_changes(self, tmp_path):
        output = tmp_path / "empty.csv"
        generate_shopify_csv([], str(output))

        with open(output, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        assert len(rows) == 0
