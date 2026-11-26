"""How names are compared: the one normal form that a file stores (``lc``) and a query is turned into."""

from __future__ import annotations

import re
import unicodedata

_MAP = str.maketrans({**dict.fromkeys("'\"\u2018\u2019", None), **dict.fromkeys("_-[](){}<>", " "), "\u00d7": "x"})
_BLANKS = re.compile(r"[\s\u200b-\u200d\u2060\ufeff]+")
_ABBREVIATED = re.compile(r"([a-z])(?:\. ?| )(\S.*)$")


def normalize(text: str) -> str:
    """How names and queries are compared: case folded, diacritics removed, whitespace (also non-breaking
    and zero-width) collapsed, ``_`` ``-`` and brackets as blanks, quotes and apostrophes dropped
    (``baker's yeast``), ``×`` as ``x`` (``Mentha × piperita``)."""
    if not text.isascii():
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return _BLANKS.sub(" ", text.casefold().translate(_MAP)).strip()


def query_text(text: str) -> str:
    """The :func:`normalize`\\ d query; a trailing space stays, it ends a word (``escherichia `` finds what follows)."""
    query = normalize(text)
    return query + " " if query and text[-1].isspace() else query


def abbreviated(query: str) -> tuple[str, str] | None:
    """``("e", "coli")`` for ``e. coli`` (also ``e coli``, ``e.coli``): the initial of a genus and what follows it."""
    found = _ABBREVIATED.match(query)
    return (found[1], found[2]) if found else None
