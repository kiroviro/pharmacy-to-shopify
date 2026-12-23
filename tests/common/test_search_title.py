"""Regression: product SEO titles fit 60 chars, keep the pack size, never end in "..."."""

import pytest

from src.common.search_title import build_search_title, strip_trailing_code


@pytest.mark.parametrize(
    "title, brand, expected",
    [
        # short title, brand already in it (Latin and Cyrillic spelling)
        ("Vichy серум 30мл", "VICHY", "Vichy серум 30мл | ViaPharma"),
        ("Урго тату лепенки за деца х 8", "URGO", "Урго тату лепенки за деца х 8 | ViaPharma"),
        # brand missing from the title is prepended
        ("Rhodiola капсули 500мг х60", "NOW", "NOW Rhodiola капсули 500мг х60 | ViaPharma"),
        # long title: words cut before the pack size, dangling "за" dropped, code removed
        (
            "Vichy aqualia thermal rich крем дневен за суха кожа и много суха кожа 50мл 588225",
            "VICHY",
            "Vichy aqualia thermal rich крем дневен 50мл | ViaPharma",
        ),
        # spaced units stay together; a trailing maker name is dropped
        (
            "Aptamil Cesar Biotik 1 мляко за кърмачета 0-6M 800 гр",
            "APTAMIL",
            "Aptamil Cesar Biotik 1 мляко за кърмачета 800 гр | ViaPharma",
        ),
        # no pack size: plain word-boundary cut
        (
            "Cocosolis Tan & Shine подаръчен сет с масло за тен шоко и блестящ спрей",
            "COCOSOLIS",
            "Cocosolis Tan & Shine подаръчен сет с масло | ViaPharma",
        ),
        ("", "VICHY", ""),
    ],
)
def test_build_search_title(title, brand, expected):
    result = build_search_title(title, brand)
    assert result == expected
    assert len(result) <= 60 and "..." not in result


def test_keep_words_survive_shortening():
    title = "Ортодонтични залъгалки Ultra Air Happy Girl 6-18м. 2бр Avent"
    assert build_search_title(title, "AVENT", keep=("6-18м.",)) == (
        "Ортодонтични залъгалки Ultra Air 6-18м. 2бр | ViaPharma"
    )


def test_single_overlong_word_is_hard_cut():
    result = build_search_title("A" * 80)
    assert result == "A" * 48 + " | ViaPharma"


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Vichy крем 50мл 588829", "Vichy крем 50мл"),
        ("Омнификс лента 5м/10см х 1, 900660", "Омнификс лента 5м/10см х 1"),
        ("Витамин D3 2000 IU", "Витамин D3 2000 IU"),
    ],
)
def test_strip_trailing_code(title, expected):
    assert strip_trailing_code(title) == expected
