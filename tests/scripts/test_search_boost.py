"""Tests for the pure rules of scripts/search_boost.py."""

import pytest

from scripts.search_boost import MAX_TERMS, may_boost, merged_terms, remaining_terms


@pytest.mark.parametrize(
    "current, ours, expected",
    [
        ([], ["виши"], ["виши"]),
        (["виши"], ["виши"], ["виши"]),
        (["by hand"], ["урьож", "уриаж"], ["by hand", "урьож", "уриаж"]),
    ],
)
def test_merged_terms_keeps_existing_and_adds_once(current, ours, expected):
    assert merged_terms(current, ours) == expected


def test_merged_terms_refuses_more_than_the_app_allows():
    with pytest.raises(ValueError):
        merged_terms([str(i) for i in range(MAX_TERMS)], ["виши"])


@pytest.mark.parametrize(
    "current, ours, expected",
    [
        (["виши"], ["виши"], []),
        (["by hand", "виши"], ["виши"], ["by hand"]),
        ([], ["виши"], []),
    ],
)
def test_remaining_terms_removes_only_ours(current, ours, expected):
    assert remaining_terms(current, ours) == expected


@pytest.mark.parametrize(
    "status, inventory, tags, expected",
    [
        ("ACTIVE", 5, ["Козметика"], True),
        ("ACTIVE", 5, ["лекарство"], False),
        ("ACTIVE", 5, ["само-в-аптека"], False),
        ("ACTIVE", 0, [], False),
        ("DRAFT", 5, [], False),
    ],
)
def test_may_boost_never_a_medicine_and_only_in_stock(status, inventory, tags, expected):
    assert may_boost({"status": status, "totalInventory": inventory, "tags": tags}) is expected
