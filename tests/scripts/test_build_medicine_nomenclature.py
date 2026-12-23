"""Tests for scripts/build_medicine_nomenclature.py"""

import datetime
from unittest.mock import MagicMock

import pytest

from scripts.build_medicine_nomenclature import (
    PAGE_HANDLE,
    extract_inn,
    homeopathic_stock,
    is_medicine,
    marked_not_medicine,
    nomenclature_rows,
    page_html,
    save_page,
)


def composition(*lines: str) -> str:
    """A description whose "Състав" section holds the given paragraphs."""
    body = "".join(f"<p>{line}</p>" for line in lines)
    return f"<h3>Описание</h3><p>Текст.</p><h3>Състав</h3>{body}<h3>Начин на употреба</h3><p>ибупрофен</p>"


STATED = [
    (["Съдържа: 25 mg декскетопрофен"], "декскетопрофен"),
    (["1 таблетка съдържа:", "ибупрофен - 400 mg", "Псевдоефедринов хидрохлорид - 60 mg"],
     "ибупрофен; Псевдоефедринов хидрохлорид"),
    (["Всяка таблетка съдържа 2 mg лоперамидов хидрохлорид."], "лоперамидов хидрохлорид"),
    (["Активното вещество в 1 таблетка е парацетамол 500 mg"], "парацетамол"),
    (["Съдържание в 1 супозитории:", "Активното вещество е бизакодил 5 mg или 10 mg."], "бизакодил"),
    (["Състав в 1 саше:", "Активното вещество - ацетилцистеин 600 mg."], "ацетилцистеин"),
    (["Парацетамол (500 mg), гвайфенезин (200 mg) и фенилефринов хидрохлорид (10 mg)"],
     "Парацетамол, гвайфенезин и фенилефринов хидрохлорид"),
    (["Флурбипрофен 8,75 mg.", "(Flurbiprofen)"], "Флурбипрофен (Flurbiprofen)"),
    (["Цетиризинов дихидрохлорид 10 mg", "Един ml съдържа 10 mg цетиризинов дихидрохлорид. Една капка съдържа 0,5 mg."],
     "Цетиризинов дихидрохлорид"),
    (["Съдържание в 1 ml (20 капки) разтвор - 5 mg левоцетиризинов дихидрохлорид."], "левоцетиризинов дихидрохлорид"),
    (["амброксолов хидрохлорид (1 капсула съдържа 75 mg амброксолов хидрохлорид)"], "амброксолов хидрохлорид"),
    (["Етанол 70%"], "Етанол"),
    (["1 000 микрограма Цианокобаламин (витамин В12)"], "Цианокобаламин (витамин В12)"),
    (["Лоратадин 10 mg. Помощни вещества: лактоза монохидрат, талк."], "Лоратадин"),
    (["Мащерка, течен екстракт от стръкове (1:1); Екстрагент: етанол", "Живовлек, течен екстракт от листа"],
     "Мащерка, течен екстракт от стръкове (1:1); Живовлек, течен екстракт от листа"),
    (["сух екстракт от корени коприва. Може да се приема дълго време."], "сух екстракт от корени коприва"),
    (["Съдържание в 1 г се съдържат 20 мг кетоконазол."], "кетоконазол"),
    (["Състав: всяка мека капсула съдържа 320 mg гъст екстракт от Сереноа репенс (9-11:1)."],
     "гъст екстракт от Сереноа репенс (9-11:1)"),
    (["Съдържа: Левоцетиризин 1 ml от разтвора съдържа 0,5 mg левоцетиризин."], "Левоцетиризин"),
    (["Диметинденов малеат (Dimetindene maleate), Всеки грам от този гел съдържа 1 mg диметинденов малеат."],
     "Диметинденов малеат (Dimetindene maleate)"),
    (["масло от лавандула {Lavandula angustifolia, aetheroleum) - 80 мг."], "масло от лавандула (Lavandula angustifolia, aetheroleum)"),
    (["0,15 ml течен екстракт от Ким (1:2,5-3,5), екстракционен разтворител етанол 30% об/об"], "течен екстракт от Ким (1:2,5-3,5)"),
    (["70 мл етанол и пречистена вода до 100мл."], "етанол"),
    ([":", "фамотидин - използван за намаляване на киселините;", "калциев карбонат - антиацид.",
      "Продуктът действа в две посоки.", "Оптималната комбинация поддържа киселинността"], "фамотидин; калциев карбонат"),
    (["Екстракт от живовлек", "- втечнява секрета и облекчава кашлицата.", "Екстракт от мащерка"],
     "Екстракт от живовлек; Екстракт от мащерка"),
    (["Лекарствени вещества:", "Sepia officinalis - D6 5 g", "Calcium fluoratum trit. D12 250 mg"],
     "Sepia officinalis - D6; Calcium fluoratum trit. D12"),
]

NOT_STATED = [
    [],
    [": парацетамол - аналгетик и антипиретик, кодеин фосфат - аналгетик и кофеин, който засилва действието."],
    ["Стандартна дневна дозировка:", "По 2 таблетки"],
    ["Микрокристална целулоза, талк, магнезиев стеарат."],
    ["Натриев хиалуронат, натриев хлорид и вода за инжектиране"],
    ["(флавоноиди, витамини)"],
    ["Matricariae flos extractum (Течен екстракт от Лайка (Matricaria recutita L.)"],
    ["Aconitum 6 CH 0.091 mg, Kрещ (като гореща напитка)."],
    ["Paracetamoрещ"],
]


@pytest.mark.parametrize(("lines", "expected"), STATED)
def test_extract_inn_takes_stated_substances(lines, expected):
    assert extract_inn(composition(*lines)) == expected


@pytest.mark.parametrize("lines", NOT_STATED)
def test_extract_inn_gives_none_when_not_stated(lines):
    assert extract_inn(composition(*lines)) is None


@pytest.mark.parametrize(
    ("running_text", "expected"),
    [
        ("Аналгин съдържа метамизол натрий - аналгетик от групата на пиразолоните.", "метамизол натрий"),
        ("Лекарствен продукт, съдържащ ибупрофен, който намалява болката.", "ибупрофен"),
        ("Съдържа комбинацията от активни вещества макрогол 3350, натриев хлорид и калиев хлорид.",
         "макрогол 3350, натриев хлорид и калиев хлорид"),
        ("Гелът съдържа активна съставка, която принадлежи към антихистамините.", None),
        ("Той съдържа малки количества етанол (алкохол).", None),
        ("Ако сте алергични към активните вещества или към някоя от останалите съставки.", None),
    ],
)
def test_extract_inn_reads_running_text_when_the_section_gives_nothing(running_text, expected):
    description = f"<h3>Описание</h3><p>{running_text}</p><h3>Състав</h3><p>Микрокристална целулоза, талк.</p>"
    assert extract_inn(description) == expected
    assert extract_inn(description, homeopathic=True) is None


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["Arnica montana 9 CH"], "Arnica montana 9 CH"),
        (["За 1 доза от 1 g пилули", "Anas barbariae extractum 200K .....0.01 ml"], "Anas barbariae extractum 200K"),
        (["Химичен произход - Алуминий"], None),
        (["Калциев карбонат от черупка на стрида"], None),
    ],
)
def test_extract_inn_wants_a_potency_for_homeopathy(lines, expected):
    assert extract_inn(composition(*lines), homeopathic=True) == expected


@pytest.mark.parametrize(
    ("product_type", "tags", "description", "expected"),
    [
        ("Лекарства", [], "", True),
        ("Лечение и здраве", ["Хомеопатия"], "<p>хранителна добавка</p>", True),
        ("Лечение и здраве", [], "<p>Това е <b>Лекарствен продукт</b>.</p>", True),
        ("Лечение и здраве", [], "<p>Лекарственият продукт се приема</p>", True),
        ("Лечение и здраве", [], "<p>лекарствено средство</p>", True),
        ("Лечение и здраве", [], "<p>Хранителна добавка, не лекарствен продукт</p>", False),
        ("Лечение и здраве", [], "<p>Медицинско изделие. лекарствен продукт</p>", False),
        ("Лечение и здраве", [], "<p>Продуктът не е лекарство. лекарствен продукт</p>", False),
        ("Лечение и здраве", [], "<p>Капсули с магнезий</p>", False),
    ],
)
def test_is_medicine_follows_theme_rule(product_type, tags, description, expected):
    assert is_medicine(product_type, tags, description) is expected


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Нурофен таблетки х12", "<p>Лекарствен продукт без рецепта.</p>", False),
        ("Куул пач лепенки х6", "<p>Нелекарствен продукт, лесен за употреба.</p>", True),
        ("Креатин прах", "<p>Този продукт е добавка, а не лекарствено средство.</p>", True),
        ("Клеева тинктура", "<p>Продуктът да не се използва като лекарствено средство.</p>", True),
        ("Вируксан прах", "<p>Лекарствен продукт. Хранителната добавка не е заместител на храненето.</p>", True),
        ("Капки за очи", "<p>Продуктът е медицинско изделие.</p>", True),
        ("Инхалатор компресорен", "<p>Нисък разход на лекарствен продукт.</p>", True),
        ("Глицерин 85%", "<p>Лекарствен продукт. Съставка в козметични продукти.</p>", False),
    ],
)
def test_marked_not_medicine(title, description, expected):
    assert marked_not_medicine(title, description) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Hepar sulfuris calcar 15 ch", "Hepar sulfuris calcar"),
        ("Ignatia amara(iamara) 30ch", "Ignatia amara(iamara)"),
        ("Iris tenax (= iris minor) 5 ch", "Iris tenax (= iris minor)"),
        ("Caulophyllum thalictroides 9", "Caulophyllum thalictroides"),
        ("Стодал сироп 200мл Boiron", None),
        ("Viburcol N супозитории х12 Heel", None),
    ],
)
def test_homeopathic_stock_comes_from_single_remedy_titles(title, expected):
    assert homeopathic_stock(title) == expected


def product(title, **overrides):
    base = {
        "title": title,
        "handle": title.lower(),
        "productType": "Лекарства",
        "tags": [],
        "status": "ACTIVE",
        "publishedAt": "2026-01-01T00:00:00Z",
        "descriptionHtml": composition("Съдържа: ибупрофен 400 mg"),
    }
    return {**base, **overrides}


def test_rows_keep_sold_medicines_sorted():
    products = [
        product("Нурофен"),
        product("аспирин", descriptionHtml="<p>без състав</p>"),
        product("Draft", status="DRAFT"),
        product("Hidden", publishedAt=None),
        product("Rx", tags=["само-в-аптека"]),
        product("Vitamin", productType="Витамини и минерали"),
        product("Инхалатор"),
        product("Arnica montana 9 ch", tags=["Хомеопатия"], descriptionHtml="<p>Растителен произход</p>"),
    ]
    rows, left_out = nomenclature_rows(products)
    assert rows == [
        ("Arnica montana 9 ch", "arnica montana 9 ch", "Arnica montana"),
        ("аспирин", "аспирин", None),
        ("Нурофен", "нурофен", "ибупрофен"),
    ]
    assert left_out == ["Инхалатор"]


def test_page_shows_link_date_and_dash():
    body = page_html([("A & B", "a-b", None), ("Нурофен", "nurofen", "ибупрофен")], datetime.date(2026, 12, 23))
    assert '<a href="/products/a-b">A &amp; B</a></td><td>—</td>' in body
    assert '<a href="/products/nurofen">Нурофен</a></td><td>ибупрофен</td>' in body
    assert "23.12.2026 г. Брой продукти: 2." in body
    assert "(INN) / хомеопатичен източник</th>" in body


@pytest.mark.parametrize(
    ("existing_pages", "method", "path", "published"),
    [([], "POST", "pages.json", True), ([{"id": 7, "handle": PAGE_HANDLE}], "PUT", "pages/7.json", False)],
)
def test_save_page_creates_or_updates(existing_pages, method, path, published):
    client = MagicMock()
    client.rest_request.side_effect = [{"pages": existing_pages}, {"page": {"id": 7, "handle": PAGE_HANDLE}}]
    assert save_page(client, "<p>x</p>", published=published)["id"] == 7
    verb, called_path, payload = client.rest_request.call_args.args
    assert (verb, called_path) == (method, path)
    assert payload["page"]["published"] is published
    assert payload["page"].get("handle") == (PAGE_HANDLE if method == "POST" else None)
