"""Tests for scripts/search_measure_table.py."""

from scripts.search_measure_table import table_rows, totals

DATA = {
    "prod": {
        "drops": {"title": "Капки", "available": True, "tags": ["лекарство"], "vendor": "X"},
        "spray": {"title": "Спрей", "available": False, "tags": [], "vendor": "X"},
        "cream": {"title": "Крем", "available": True, "tags": [], "vendor": "Vichy"},
        "syrup": {"title": "Сироп", "available": True, "tags": [], "vendor": "X"},
    },
    "rows": [
        {
            "q": "хрема",
            "kind": "symptom",
            "at": "t",
            "search_n": 2,
            "search": ["drops", "spray"],
            "pred_n": 1,
            "pred": ["spray"],
        },
        {
            "q": "виши",
            "kind": "brand-cyrillic",
            "at": "t",
            "search_n": 2,
            "search": ["cream", "syrup"],
            "pred_n": 0,
            "pred": [],
        },
        {"q": "дюрекс", "kind": "brand-cyrillic", "at": "t", "search_n": 0, "search": [], "pred_n": 0, "pred": []},
    ],
}


def test_rows_count_stock_medicines_and_brand():
    symptom, brand, empty = table_rows(DATA, classified_medicines=set())
    assert (symptom["search_top5_in_stock"], symptom["search_top5_medicines"]) == (1, 1)
    assert symptom["medicine_in_top5_for_symptom_word"] == "yes"
    assert (brand["search_top5_of_the_brand"], brand["medicine_in_top5_for_symptom_word"]) == (1, "n/a")
    assert empty["search_top5_of_the_brand"] == 0


def test_a_classified_medicine_counts_without_the_tag():
    symptom = table_rows(DATA, classified_medicines={"spray"})[0]
    assert (symptom["search_top5_medicines"], symptom["predictive_top5_medicines"]) == (2, 1)


def test_totals():
    result = totals(table_rows(DATA, classified_medicines=set()))
    assert result["zero_results"] == ["дюрекс"]
    assert (result["top5_places"], result["top5_in_stock"]) == (4, 3)
    assert (result["symptom_words_with_medicine"], result["symptom_medicine_places"]) == (1, 1)
    assert (result["brand_queries"], result["brand_places"], result["brand_places_of_the_brand"]) == (2, 2, 1)
