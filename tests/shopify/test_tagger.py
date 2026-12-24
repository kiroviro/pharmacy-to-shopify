"""Tests for src/shopify/tagger.py"""

from unittest.mock import MagicMock

import pytest

from src.shopify.tagger import DEEP_DISCOUNT_TAG, EXCLUDED_TAGS, DiscountTagger

MAIN_TAG = "Намаление"


def _tagger(dry_run: bool = True) -> DiscountTagger:
    """Return a dry-run tagger that never touches Shopify."""
    return DiscountTagger(
        shop="test-store",
        access_token="shpat_fake",
        dry_run=dry_run,
    )


# ---------------------------------------------------------------------------
# classify_product (pure logic, no API)
# ---------------------------------------------------------------------------


class TestClassifyProduct:
    """Test the pure classification logic (no API calls)."""

    def test_discounted_without_tag_needs_add(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/1",
            "tags": ["Козметика"],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": "20.00", "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) == "add"

    def test_discounted_with_tag_already_correct(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/2",
            "tags": ["Козметика", "Намаление"],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": "20.00", "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) is None

    def test_not_discounted_with_tag_needs_remove(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/3",
            "tags": ["Козметика", "Намаление"],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": None, "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) == "remove"

    def test_not_discounted_without_tag_already_correct(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/4",
            "tags": ["Козметика"],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": None, "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) is None

    def test_compare_at_price_zero_not_discounted(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/5",
            "tags": [],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": "0.00", "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) is None

    def test_compare_at_price_equals_price_not_discounted(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/6",
            "tags": [],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": "15.00", "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) is None

    def test_multiple_variants_one_discounted(self):
        tagger = _tagger()
        product = {
            "id": "gid://shopify/Product/7",
            "tags": [],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": None, "price": "10.00"}},
                    {"node": {"compareAtPrice": "25.00", "price": "20.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) == "add"

    def test_custom_tag_name(self):
        tagger = DiscountTagger(
            shop="test-store",
            access_token="shpat_fake",
            dry_run=True,
            tag="On Sale",
        )
        product = {
            "id": "gid://shopify/Product/8",
            "tags": [],
            "variants": {
                "edges": [
                    {"node": {"compareAtPrice": "20.00", "price": "15.00"}},
                ]
            },
        }
        assert tagger.classify_product(product) == "add"


# ---------------------------------------------------------------------------
# tag_actions: the "Намаление 20+" tag and the excluded tag
# ---------------------------------------------------------------------------


def _product(prices: list[tuple], tags: list[str], number: int = 1) -> dict:
    """A product with one variant per (compare_at, price) pair."""
    return {
        "id": f"gid://shopify/Product/{number}",
        "tags": tags,
        "variants": {"edges": [{"node": {"compareAtPrice": c, "price": p}} for c, p in prices]},
    }


@pytest.mark.parametrize(
    ("prices", "tags", "expected"),
    [
        pytest.param([("100.00", "80.01")], [], {MAIN_TAG: "add"}, id="19.99-percent-main-tag-only"),
        pytest.param([("100.00", "80.00")], [], {MAIN_TAG: "add", DEEP_DISCOUNT_TAG: "add"}, id="20-percent-both"),
        pytest.param([("0.35", "0.28")], [MAIN_TAG], {DEEP_DISCOUNT_TAG: "add"}, id="20-percent-exact-in-cents"),
        pytest.param(
            [("10.00", "9.00"), ("10.00", "8.00")], [MAIN_TAG], {DEEP_DISCOUNT_TAG: "add"}, id="one-variant-is-enough"
        ),
        pytest.param([("100.00", "50.00")], [MAIN_TAG, DEEP_DISCOUNT_TAG], {}, id="already-correct"),
        pytest.param(
            [("100.00", "80.01")], [MAIN_TAG, DEEP_DISCOUNT_TAG], {DEEP_DISCOUNT_TAG: "remove"}, id="fell-below-20"
        ),
        pytest.param(
            [(None, "80.00")],
            [MAIN_TAG, DEEP_DISCOUNT_TAG],
            {MAIN_TAG: "remove", DEEP_DISCOUNT_TAG: "remove"},
            id="no-longer-reduced",
        ),
        pytest.param([("abc", "80.00")], [], {}, id="unreadable-price"),
    ],
)
def test_tag_actions(prices, tags, expected):
    assert _tagger().tag_actions(_product(prices, tags)) == expected


@pytest.mark.parametrize("excluded", EXCLUDED_TAGS)
def test_medicines_and_pharmacy_only_products_carry_no_discount_tag(excluded):
    """A medicine reduced by 50% gets neither tag and loses the ones it has (R33)."""
    half_price = [("100.00", "50.00")]
    assert _tagger().tag_actions(_product(half_price, [excluded])) == {}
    assert _tagger().tag_actions(_product(half_price, [excluded, MAIN_TAG, DEEP_DISCOUNT_TAG])) == {
        MAIN_TAG: "remove",
        DEEP_DISCOUNT_TAG: "remove",
    }


def test_run_mutates_each_tag_separately():
    """One page: #1 gains both tags, #2 loses the 20+ tag, #3 is correct."""
    tagger = _tagger(dry_run=False)
    page = {
        "products": {
            "edges": [
                {"node": _product([("10.00", "5.00")], [], number=1)},
                {"node": _product([("10.00", "9.00")], [MAIN_TAG, DEEP_DISCOUNT_TAG], number=2)},
                {"node": _product([("10.00", "9.00")], [MAIN_TAG], number=3)},
            ],
            "pageInfo": {"hasNextPage": False},
        }
    }
    tagger.client.graphql_request = MagicMock(side_effect=[page] + [{"t0": {"userErrors": []}}] * 3)

    tagger.run()

    mutations = {call.args[0].split("\n")[1] for call in tagger.client.graphql_request.call_args_list[1:]}
    assert mutations == {
        f't0: tagsAdd(id: "gid://shopify/Product/1", tags: ["{MAIN_TAG}"]) {{ userErrors {{ field message }} }}',
        f't0: tagsAdd(id: "gid://shopify/Product/1", tags: ["{DEEP_DISCOUNT_TAG}"]) {{ userErrors {{ field message }} }}',
        f't0: tagsRemove(id: "gid://shopify/Product/2", tags: ["{DEEP_DISCOUNT_TAG}"]) {{ userErrors {{ field message }} }}',
    }
    assert (tagger.total, tagger.added, tagger.removed, tagger.already_correct) == (3, 2, 1, 1)
    assert tagger.changes[(DEEP_DISCOUNT_TAG, "tagsRemove")] == 1


# ---------------------------------------------------------------------------
# _mutate_tags_batch
# ---------------------------------------------------------------------------


class TestMutateTagsBatch:
    """Test batched mutation logic with mocked API."""

    def test_dry_run_returns_count_without_api(self):
        tagger = _tagger(dry_run=True)
        tagger.client.graphql_request = MagicMock()
        result = tagger._mutate_tags_batch("tagsAdd", ["gid://shopify/Product/1", "gid://shopify/Product/2"])
        assert result == 2
        tagger.client.graphql_request.assert_not_called()

    def test_empty_list_returns_zero(self):
        tagger = _tagger(dry_run=False)
        tagger.client.graphql_request = MagicMock()
        result = tagger._mutate_tags_batch("tagsAdd", [])
        assert result == 0
        tagger.client.graphql_request.assert_not_called()

    def test_successful_batch_returns_count(self):
        tagger = _tagger(dry_run=False)
        tagger.client.graphql_request = MagicMock(
            return_value={
                "t0": {"userErrors": []},
                "t1": {"userErrors": []},
            }
        )
        result = tagger._mutate_tags_batch("tagsAdd", ["gid://shopify/Product/1", "gid://shopify/Product/2"])
        assert result == 2

    def test_partial_failure_returns_success_count(self):
        tagger = _tagger(dry_run=False)
        tagger.client.graphql_request = MagicMock(
            return_value={
                "t0": {"userErrors": []},
                "t1": {"userErrors": [{"field": "id", "message": "Not found"}]},
            }
        )
        result = tagger._mutate_tags_batch("tagsAdd", ["gid://shopify/Product/1", "gid://shopify/Product/2"])
        assert result == 1

    def test_api_failure_returns_zero(self):
        tagger = _tagger(dry_run=False)
        tagger.client.graphql_request = MagicMock(return_value=None)
        result = tagger._mutate_tags_batch("tagsAdd", ["gid://shopify/Product/1"])
        assert result == 0


# ---------------------------------------------------------------------------
# _flush_batch stats tracking
# ---------------------------------------------------------------------------


class TestFlushBatch:
    """Test that _flush_batch updates stats correctly."""

    def test_add_batch_updates_added_counter(self):
        tagger = _tagger(dry_run=True)
        tagger._flush_batch("tagsAdd", ["gid://shopify/Product/1", "gid://shopify/Product/2"])
        assert tagger.added == 2
        assert tagger.failed == 0

    def test_remove_batch_updates_removed_counter(self):
        tagger = _tagger(dry_run=True)
        tagger._flush_batch("tagsRemove", ["gid://shopify/Product/1"])
        assert tagger.removed == 1
        assert tagger.failed == 0

    def test_failed_mutations_tracked(self):
        tagger = _tagger(dry_run=False)
        # Mock partial failure: 1 success, 1 failure
        tagger.client.graphql_request = MagicMock(
            return_value={
                "t0": {"userErrors": []},
                "t1": {"userErrors": [{"field": "id", "message": "error"}]},
            }
        )
        tagger._flush_batch("tagsAdd", ["gid://shopify/Product/1", "gid://shopify/Product/2"])
        assert tagger.added == 1
        assert tagger.failed == 1
