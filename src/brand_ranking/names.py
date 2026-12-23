"""Rules for comparing product names. Pure text, no model involved."""

import re
import unicodedata

VERSION_WORDS = frozenset({"plus", "trail", "pro", "max", "mini", "ultra"})

_QUOTES = str.maketrans({"’": "'", "‘": "'", "′": "'", "”": '"', "“": '"', "″": '"', "‑": "-"})
_MARKS = str.maketrans("", "", "™®©")
_WORD = re.compile(r"\d+(?:\.\d+)+|[^\W_]+")
_NUMBER = re.compile(r"\d+(?:\.\d+)*")
_DECADE = re.compile(r"(?:\d\d)?\d0s")
_DESCRIPTORS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"""\s(['"])[^'"]+\1\s*$""",  # quoted colourway at the end
        r"""\b\d+(?:\.\d+)?(?:"|[\s-]?inch(?:es)?\b)""",
        r"\b\d+\s?[GT]B\b",
        # Brackets, unless they hold a version word or a number that is not a year.
        r"[(\[](?![^)\]]*\b(?:" + "|".join(sorted(VERSION_WORDS)) + r")\b)"
        r"(?:[^)\]\d]|\b(?:19|20)\d\d\b)*[)\]]",
        r"'\d\d\b(?!s)",  # '07
        r"^\s*202\d\b|\b202\d\s*$",
        r"\b(?:wo)?men'?s\b",
    )
]


def _singular(word: str) -> str:
    plural = len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is"))
    return word[:-1] if plural and not any(c.isdigit() for c in word) else word


def words(text: str) -> list[str]:
    text = text.translate(_QUOTES).translate(_MARKS)
    text = re.sub(r"(?<=[^\W_])\+", " plus ", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return [_singular(w) for w in _WORD.findall(text)]


def _without_brand(tokens: list[str], brand: str) -> list[str]:
    phrase = words(brand)
    n = len(phrase)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if n and tokens[i : i + n] == phrase:
            i += n
            if tokens[i : i + 1] == ["s"]:  # Nike's
                i += 1
        else:
            out.append(tokens[i])
            i += 1
    return out


def name_key(name: str, brand: str) -> str:
    """The form under which two spellings of one name are equal."""
    text = name.translate(_QUOTES)
    for descriptor in _DESCRIPTORS:
        text = descriptor.sub(" ", text)
    tokens = _without_brand(words(text), brand) or _without_brand(words(name), brand)
    if tokens[:1] == ["the"]:
        tokens = tokens[1:]
    return " ".join(tokens)


def signature(name: str, brand: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """Numbers and version words. Names that differ here are different product lines."""
    tokens = name_key(name, brand).split()
    numbers = [n for t in tokens if not _DECADE.fullmatch(t) for n in _NUMBER.findall(t)]
    return tuple(sorted(numbers)), VERSION_WORDS.intersection(tokens)


def on_page(name: str, page_words: set[str], brand: str) -> bool:
    return all(w in page_words for w in _without_brand(words(name), brand))
