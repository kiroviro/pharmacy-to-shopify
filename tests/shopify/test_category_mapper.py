"""Rules that give a product its Shopify standard category."""

from unittest.mock import Mock

import pytest

from scripts.assign_product_category import GID, apply, plan
from src.shopify.category_mapper import HEALTH_CARE, MEDICINE, SUPPLEMENT, category_for


@pytest.mark.parametrize(
    ("title", "tags", "product_class", "expected"),
    [
        ("Крем с етикет", ["лекарство"], "cosmetic", MEDICINE),
        ("Магнезий прах 100 г", [], "food supplement", SUPPLEMENT),
        ("Апарат за кръвно налягане Omron", [], "medical device", "hb-1-4-3"),
        ("Маншет за апарат за кръвно", [], "medical device", "hb-1-3-3-1"),
        ("Маска за инхалатор", [], "medical device", "hb-1-20-6"),
        ("Тест за бременност х2", [], "medical device", "hb-1-15-5"),
        ("Tena Lady", ["Подложки за инконтиненция"], "medical device", "hb-1-11-8"),
        ("Капсули за имунитет х60", [], "other", SUPPLEMENT),
        ("Вагинални капсули х10", [], "other", HEALTH_CARE),
        ("Крем за суха кожа 50мл", [], "cosmetic", "hb-3-2-9"),
        ("Комплект капсули и крем", [], "other", HEALTH_CARE),
        ("Тест ленти за кръвна захар х50", [], "other", "hb-1-3-2-2"),
        ("Спрей за нос 30мл", [], "medical device", HEALTH_CARE),
        ("Олио за превенция от стрии", [], "cosmetic", HEALTH_CARE),
        ("Капсули за нормална кръвна захар", [], "other", SUPPLEMENT),
        ("Ланцети за глюкомер х200", [], "medical device", "hb-1-3-2"),
        ("Спрей за нос с пантенол", [], "other", HEALTH_CARE),
        ("Сироп при кашлица", [], "other", HEALTH_CARE),
        ("Капсули х60", [], "", None),
    ],
)
def test_category_for(title, tags, product_class, expected):
    assert category_for(title, tags, product_class) == expected


def _product(handle, title, tags=(), category=None):
    return {
        "id": handle,
        "handle": handle,
        "title": title,
        "tags": list(tags),
        "category": {"id": GID + category} if category else None,
    }


def test_plan_changes_only_empty_and_medicine():
    products = [
        _product("kept", "Капсули", category="bt"),
        _product("medicine", "Сироп", ["лекарство"], "bt"),
        _product("done", "Сироп", ["лекарство"], MEDICINE),
        _product("new", "Капсули"),
        _product("unclear", "Нещо"),
    ]
    changes, unclear = plan(products, {p["handle"]: "other" for p in products if p["handle"] != "unclear"})
    assert [(c["handle"], c["new"]) for c in changes] == [("medicine", MEDICINE), ("new", SUPPLEMENT)]
    assert [p["handle"] for p in unclear] == ["unclear"]


def test_apply_reports_refused_and_failed():
    answers = {
        "p0": {"product": {"category": {"id": GID + SUPPLEMENT}}, "userErrors": []},
        "p1": {"product": None, "userErrors": [{"message": "refused"}]},
    }
    changes = [{**_product(h, "Капсули"), "new": SUPPLEMENT} for h in ("good", "bad")]
    errors = apply(Mock(**{"graphql_request.return_value": answers}), changes)
    assert len(errors) == 1 and errors[0].startswith("bad")
    assert len(apply(Mock(**{"graphql_request.return_value": None}), changes)) == 2
