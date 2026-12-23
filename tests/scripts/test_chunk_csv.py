"""Tests for scripts/chunk_csv.py"""

from __future__ import annotations

import contextlib
import csv
import io

from scripts.chunk_csv import chunk_csv


def test_chunks_skip_products_without_price_and_count_them(tmp_path):
    """A product row with an empty or zero price would be imported at 0.00."""
    raw_csv = tmp_path / "raw.csv"
    with open(raw_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Title", "URL handle", "Price"])
        writer.writerows([
            ["Priced", "priced", "5.99"],
            ["", "priced", ""],  # image row of a priced product stays
            ["Empty price", "empty-price", ""],
            ["", "empty-price", ""],  # image row goes with its product
            ["Zero price", "zero-price", "0"],
            ["Also priced", "also-priced", "1.20"],
        ])
    summary = io.StringIO()

    with contextlib.redirect_stdout(summary):
        output_files = chunk_csv(str(raw_csv), str(tmp_path / "out"), chunk_size=1)

    exported = []
    for path in output_files:
        with open(path, encoding="utf-8") as f:
            exported.append([row["URL handle"] for row in csv.DictReader(f)])
    assert exported == [["priced", "priced"], ["also-priced"]]
    assert "Skipped, no price: 2 products" in summary.getvalue()
