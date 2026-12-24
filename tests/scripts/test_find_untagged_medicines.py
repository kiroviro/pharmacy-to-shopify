"""Tests for scripts/find_untagged_medicines.py"""

import json
from unittest.mock import MagicMock

import pytest
from openpyxl import Workbook

from scripts.find_untagged_medicines import (
    apply,
    candidates,
    description_says_medicine,
    load_register,
    name_key,
    register_match,
    register_url,
)

HEADER = ["Рег. №", "Идентификатор", "Търговско име", "Описание", "Режим на предписване"]
ROWS = [
    [
        9900176,
        "BG / 9900176 / 001",
        "Diarostad",
        "2 mg capsules, hard x 10   Диаростад 2 mg твърди капсули",
        "По лекарско предписание",
    ],
    [
        20150184,
        "BG / 20150184 / 001",
        "Prospan",
        "26 mg lozenges   Проспан 26 mg таблетки за смучене",
        "Без лекарско предписание",
    ],
    [
        20230144,
        "BG / 20230144 / 001",
        "Rhinallergy Control",
        "Риналержи Контрол сублингвални таблетки",
        "Без лекарско предписание",
    ],
    [20010001, "BG / 20010001 / 001", "Magnesium", "Магнезий 250 mg таблетки", "Без лекарско предписание"],
    [20010002, "BG / 20010002 / 001", "Zyx", "Зикс крем", "Без лекарско предписание"],
]


@pytest.fixture
def index(tmp_path):
    book = Workbook()
    book.active.append(HEADER)
    for row in ROWS:
        book.active.append(row)
    path = tmp_path / "register.xlsx"
    book.save(path)
    return load_register(str(path))


def product(title, tags=(), description="", status="ACTIVE", compare_at=None):
    return {
        "id": f"gid://shopify/Product/{abs(hash(title))}",
        "handle": title.lower().replace(" ", "-"),
        "title": title,
        "status": status,
        "tags": list(tags),
        "descriptionHtml": description,
        "variants": {
            "nodes": [{"id": "gid://shopify/ProductVariant/1", "price": "5.00", "compareAtPrice": compare_at}]
        },
    }


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("Диаростад капсули 2мг х10", ("диаростад",)),
        ("Риналержи Контрол при алергичен ринит х 60", ("риналержи", "контрол")),
        ("2 mg capsules", ()),
    ],
)
def test_name_key_stops_at_a_number_or_form_word(text, key):
    assert name_key(text) == key


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("<p>Това е лекарствен продукт.</p>", True),
        ("<p>Прочетете листовката.</p><p>Активното вещество е лоперамид.</p>", True),
        ("<p>Прочетете листовката.</p>", False),
        ("<p>Лекарствен продукт? Не, хранителна добавка.</p>", False),
        ("<p>Продуктът не е лекарство.</p>", False),
        ("<p>Медицинско изделие, не е лекарствен продукт.</p>", False),
    ],
)
def test_description_says_medicine(description, expected):
    assert description_says_medicine(description) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Диаростад капсули 2мг х10", [("9900176", "По лекарско предписание")]),
        ("Diarostad 2 mg", [("9900176", "По лекарско предписание")]),
        ("Риналержи Контрол х60", [("20230144", "Без лекарско предписание")]),
        ("Риналержи спрей", []),  # only part of the trade name
        ("Магнезий 250 mg таблетки", []),  # a substance word alone is no trade name
        ("Зикс крем", []),  # a name shorter than five letters is too weak alone
        ("", []),
    ],
)
def test_register_match_needs_the_whole_trade_name(index, title, expected):
    assert register_match(title, index) == expected


def test_candidates_rank_two_signals_first_and_skip_tagged_and_inactive(index):
    products = [
        product("Проспан таблетки за смучене", description="<p>Лекарствен продукт.</p>"),
        product("Arnica 5 CH", tags=["Хомеопатия"]),
        product("Диаростад капсули", tags=["лекарство"], description="<p>Лекарствен продукт.</p>"),
        product("Диаростад капсули стари", status="DRAFT", description="<p>Лекарствен продукт.</p>"),
        product("Крем за ръце", description="<p>Козметичен продукт.</p>"),
    ]
    found = candidates(products, index)
    assert [(item["title"], item["verdict"]) for item in found] == [
        ("Проспан таблетки за смучене", "likely"),
        ("Arnica 5 CH", "check"),
    ]
    assert found[0]["signals"] == ["description", "register 20150184 (Без лекарско предписание)"]


def test_register_url_finds_the_monthly_file():
    html = '<a href="/images/stories/documents/registers/Register_Lekarstva/IAL_Register_11_2026.xlsx">x</a>'
    assert register_url(html, "https://www.bda.bg/bg/page").endswith("/Register_Lekarstva/IAL_Register_11_2026.xlsx")
    with pytest.raises(SystemExit):
        register_url("<a href='other.xlsx'>")


def test_apply_writes_the_backup_first_then_tags_and_clears_crossed_out_prices(tmp_path):
    client = MagicMock()
    calls = []

    def answer(query, variables):
        calls.append((query, variables, (tmp_path / "before.json").exists()))
        return {"tagsAdd": {"userErrors": []}, "productVariantsBulkUpdate": {"userErrors": []}}

    client.graphql_request.side_effect = answer
    likely = [product("Проспан", compare_at="6.00"), product("Нурофен")]

    assert apply(client, likely, str(tmp_path / "before.json")) == 0
    backup = json.loads((tmp_path / "before.json").read_text(encoding="utf-8"))
    assert [item["title"] for item in backup["products"]] == ["Проспан", "Нурофен"]
    assert all(existed for _, _, existed in calls)
    assert [variables.get("tags") or variables["v"] for _, variables, _ in calls] == [
        ["лекарство"],
        [{"id": "gid://shopify/ProductVariant/1", "compareAtPrice": None}],
        ["лекарство"],
    ]


def test_apply_counts_errors():
    client = MagicMock()
    client.graphql_request.side_effect = [None, {"tagsAdd": {"userErrors": [{"message": "x"}]}}]
    assert apply(client, [product("А"), product("Б")], "/dev/null") == 2
