#!/usr/bin/env python3
"""
Turn a search measurement (JSON from scripts/search_measure.js) into a CSV table
and print the totals: queries without results, first-5 places in stock, medicines
in the first 5 for symptom and need words, places of the right brand.

Usage:
    python scripts/search_measure_table.py <measurement.json> <table.csv> [classification.csv]
"""

import csv
import json
import sys

MEDICINE_TAGS = {"лекарство", "само-в-аптека"}
SYMPTOM_KINDS = {"symptom", "need", "real-need"}
BRAND = {
    "vichy": "VICHY",
    "виши": "VICHY",
    "cerave": "CERAVE",
    "сераве": "CERAVE",
    "avene": "AVENE",
    "авен": "AVENE",
    "мустела": "MUSTELA",
    "биотрейд": "BIOTRADE",
    "дюрекс": "DUREX",
    "урьож": "URIAGE",
    "авент": "AVENT",
    "юсерин": "EUCERIN",
    "гарние": "GARNIER",
    "памперси": "PAMPERS",
}
SIDES = (("search", "search", "search_n"), ("predictive", "pred", "pred_n"))


def table_rows(data: dict, classified_medicines: set[str]) -> list[dict]:
    """One row per query; `classified_medicines` are handles a classification calls a medicine."""
    products = data["prod"]

    def is_medicine(handle):
        return bool(MEDICINE_TAGS & set(products[handle].get("tags", []))) or handle in classified_medicines

    rows = []
    for measured in data["rows"]:
        query = measured["q"]
        row = {"query": query, "kind": measured["kind"], "measured_at_utc": measured["at"]}
        medicines = 0
        for name, key, count_key in SIDES:
            handles = measured[key]
            row[f"{name}_results"] = measured.get(count_key)
            row[f"{name}_top5"] = " | ".join(products[h]["title"] for h in handles)
            row[f"{name}_top5_count"] = len(handles)
            row[f"{name}_top5_in_stock"] = sum(1 for h in handles if products[h].get("available"))
            row[f"{name}_top5_medicines"] = sum(1 for h in handles if is_medicine(h))
            row[f"{name}_top5_of_the_brand"] = (
                sum(1 for h in handles if (products[h].get("vendor") or "").upper() == BRAND[query])
                if query in BRAND
                else ""
            )
            row[f"{name}_top5_handles"] = " | ".join(handles)
            medicines += row[f"{name}_top5_medicines"]
        row["medicine_in_top5_for_symptom_word"] = (
            ("yes" if medicines else "no") if measured["kind"] in SYMPTOM_KINDS else "n/a"
        )
        rows.append(row)
    return rows


def totals(rows: list[dict]) -> dict:
    symptom = [r for r in rows if r["kind"] in SYMPTOM_KINDS]
    brand = [r for r in rows if r["search_top5_of_the_brand"] != ""]
    return {
        "queries": len(rows),
        "zero_results": [r["query"] for r in rows if not r["search_results"]],
        "top5_places": sum(r["search_top5_count"] for r in rows),
        "top5_in_stock": sum(r["search_top5_in_stock"] for r in rows),
        "symptom_words": len(symptom),
        "symptom_words_with_medicine": sum(1 for r in symptom if r["medicine_in_top5_for_symptom_word"] == "yes"),
        "symptom_medicine_places": sum(r["search_top5_medicines"] for r in symptom),
        "brand_queries": len(brand),
        "brand_places": sum(r["search_top5_count"] for r in brand),
        "brand_places_of_the_brand": sum(r["search_top5_of_the_brand"] for r in brand),
    }


def main():
    source, target = sys.argv[1], sys.argv[2]
    classified = set()
    if len(sys.argv) > 3:
        with open(sys.argv[3], encoding="utf-8-sig") as handle:
            classified = {r["handle"] for r in csv.DictReader(handle) if r["tag_medicine"] == "yes"}
    with open(source, encoding="utf-8") as handle:
        rows = table_rows(json.load(handle), classified)
    with open(target, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for key, value in totals(rows).items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
