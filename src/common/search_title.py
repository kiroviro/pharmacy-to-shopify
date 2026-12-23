"""
Search-engine (SEO) title builder for product pages.

Rule: brand + product name + pack size + " | <store>", at most ``max_len``
characters, cut at a word boundary, never an ellipsis. When the name is too
long the pack size is kept and the words before it are shortened.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .transliteration import transliterate

# A trailing 5-6 digit supplier code, e.g. "... 50мл 588829" or "... х 1, 900660".
TRAILING_CODE_RE = re.compile(r"[\s,]+\d{5,6}\.?\s*$")

_UNITS = (
    "мл|ml|гр|г|g|кг|kg|мг|mg|мкг|mcg|л|l|бр|броя|брой|капсули|капс|таблетки|табл|"
    "таблети|сашета|саше|ампули|дози|пакетчета|пакета|порции|шота|пастили|капки|см|cm|мм|mm|м|m|ч|ch|dh|ед|iu|me|ме"
)
_NUM = r"\d+(?:[.,/]\d+)*"
# "50мл", "х30", "x2", "5/5см", "10см/10см", "21дози", "(25х2)"
_PACK_TOKEN_RE = re.compile(
    rf"^\(?(?:[хx×]?{_NUM}(?:{_UNITS})?)(?:[/хx×+]{_NUM}(?:{_UNITS})?)*\)?[.,]?$",
    re.IGNORECASE,
)
_CODE_RE = re.compile(r"^\d{5,}$")
_TIMES = {"х", "x", "×"}
_UNIT_WORD_RE = re.compile(rf"^(?:{_UNITS}|[хx×])[.,]?$", re.IGNORECASE)
_DANGLING = {
    "с",
    "със",
    "и",
    "за",
    "при",
    "от",
    "на",
    "в",
    "във",
    "до",
    "без",
    "по",
    "или",
    "срещу",
    "против",
    "with",
    "for",
    "and",
    "the",
    "of",
    "&",
    "+",
    "-",
    "–",
    "—",
    "/",
}


def strip_trailing_code(title: str) -> str:
    """Remove a trailing 5-6 digit supplier code (and the comma before it)."""
    return TRAILING_CODE_RE.sub("", title).rstrip(" ,")


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", transliterate(text).lower())


def _brand_in_title(title: str, brand: str) -> bool:
    """True if the title already names the brand, also in Cyrillic ("Урго" for URGO)."""
    if brand.lower() in title.lower():
        return True
    first_brand = _normalize(brand.split()[0])
    if len(first_brand) < 3:
        return False
    return any(
        SequenceMatcher(None, _normalize(word), first_brand).ratio() >= 0.7 for word in title.split() if len(word) >= 3
    )


def _is_amount(word: str) -> bool:
    """A word with a number that reads as a pack size: "50мл", "х30", "200", "5/5см"."""
    return bool(_PACK_TOKEN_RE.match(word)) and not _CODE_RE.match(word.strip("(),."))


def _is_bare_number(word: str) -> bool:
    return word.strip("(),.").replace(",", "").replace(".", "").isdigit()


def _is_unit(word: str) -> bool:
    return bool(_UNIT_WORD_RE.match(word)) and not any(c.isdigit() for c in word)


def _find_pack(words: list[str]) -> tuple[int, int] | None:
    """Return [start, end) of the last pack size: "х 30 капсули", "50 мл", "21дози х 6мл"."""
    for last in range(len(words) - 1, -1, -1):
        if not _is_amount(words[last]):
            continue
        if _is_bare_number(words[last]):
            followed = last + 1 < len(words) and _is_unit(words[last + 1])
            after_times = last > 0 and words[last - 1].lower() in _TIMES
            if not (followed or after_times):
                continue
        start, end = last, last + 1
        while end < len(words) and _is_unit(words[end]) and words[end].lower() not in _TIMES:
            end += 1
        while start > 0:
            prev = words[start - 1]
            if _is_amount(prev) or prev.lower() in _TIMES:
                start -= 1
            elif _is_unit(prev) and start >= 2 and _is_amount(words[start - 2]):
                start -= 2
            else:
                break
        return start, end
    return None


def _clean_tail(words: list[str]) -> list[str]:
    """Drop trailing connectors ("за", "и", "+") and an unclosed parenthesis."""
    words = list(words)
    while words:
        text = " ".join(words)
        if text.count("(") > text.count(")"):
            words = text[: text.rfind("(")].split()
            continue
        last = words[-1].rstrip(",;:")
        if not last or last.lower() in _DANGLING:
            words.pop()
            continue
        words[-1] = last
        break
    return words


def _fit_words(words: list[str], budget: int) -> list[str]:
    out: list[str] = []
    for word in words:
        if len(" ".join(out + [word])) > budget:
            break
        out.append(word)
    return _clean_tail(out)


def build_search_title(
    title: str,
    brand: str = "",
    store_name: str = "ViaPharma",
    max_len: int = 60,
    keep: tuple[str, ...] = (),
) -> str:
    """Build a product SEO title that fits ``max_len`` without an ellipsis.

    ``keep`` lists words that must survive shortening (e.g. "SPF30" when a
    sibling product differs only by it); they go right before the pack size.
    """
    title = " ".join(strip_trailing_code(title or "").split()).rstrip(" .,")
    if not title:
        return ""
    brand = " ".join((brand or "").split())
    suffix = f" | {store_name}"
    name = title if not brand or _brand_in_title(title, brand) else f"{brand} {title}"

    if len(name) + len(suffix) <= max_len:
        return name + suffix

    budget = max_len - len(suffix)
    words = name.split()
    pack = _find_pack(words)
    tail_words: list[str] = []
    head_words = words
    if pack and pack[0] > 0:
        tail_words = _clean_tail(words[pack[0] : pack[1]])
        head_words = words[: pack[0]]
    kept = [w for w in keep if w in words and w not in tail_words]
    tail = " ".join(kept + tail_words).rstrip(".")
    head = _fit_words(
        [w for w in head_words if w not in kept] if kept else head_words, budget - len(tail) - 1 if tail else budget
    )
    if head:
        text = f"{' '.join(head)} {tail}" if tail else " ".join(head).rstrip(".")
        if len(text) <= budget:
            return text + suffix
    head = _fit_words(words, budget)
    if head:
        return " ".join(head).rstrip(".") + suffix
    return name[:budget].rstrip() + suffix
