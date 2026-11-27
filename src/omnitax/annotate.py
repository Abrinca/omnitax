"""``annotate``: add the lineage, name, rank ... of taxa to the rows of a table, a batch of rows at a time (so a server is
asked once per batch, not once per row)."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from itertools import batched

from .core import Linked, Taxon, Taxonomy, lineage_text
from .store import GENOME, GTDB_RANKS, Rec

log = logging.getLogger("omnitax")

#: The columns that can be added besides a rank (``genus``, ``species``, ...: the name of the node's ancestor of that rank).
COLUMNS = ("id", "name", "rank", "lineage", "lineage_string")
BY = ("id", "name", "link")


def _cell(column: str, taxon: Taxon, chain: Sequence[Rec]) -> str:
    match column:
        case "id" | "name" | "rank":
            return getattr(taxon, column)
        case "lineage":
            return "|".join(r.id for r in chain)
        case "lineage_string":
            return lineage_text(chain, GTDB_RANKS, ";", True)
        case _:  # a rank: the nearest ancestor-or-self of that rank
            return next((r.name for r in reversed(chain) if r.rank == column), "")


def column_names(header: Sequence[str], add: Sequence[str], prefix: str | None = None) -> list[str]:
    """The headers of the added columns: as they are, unless the input has one of that name (then ``omnitax_`` is put before it);
    with ``prefix`` every one gets it."""
    return [f"{prefix}{c}" if prefix is not None else f"omnitax_{c}" if c in header else c for c in add]


def check(tax: Taxonomy, by: str = "id", add: Sequence[str] = ("id", "name", "rank"), ambiguous: str = "empty") -> None:
    """Refuse options that ``annotate`` cannot work with (``annotate`` is a generator: it only does so when the first row is asked for)."""
    if by not in BY or ambiguous not in ("empty", "first"):
        raise ValueError(f"by is one of {', '.join(BY)}; ambiguous is empty or first")
    if bad := [c for c in add if c not in COLUMNS and c not in tax.ranks]:
        raise ValueError(f"cannot add {', '.join(bad)}: the columns are {', '.join(COLUMNS)} and the ranks of the taxonomy ({', '.join(tax.ranks)})")


def annotate(
    tax: Taxonomy,
    rows: Iterable[Sequence[str]],
    column: int = 0,
    by: str = "id",
    add: Sequence[str] = ("id", "name", "rank"),
    *,
    ambiguous: str = "empty",
    sources: str | Sequence[str] | None = None,
    gca_gcf: bool = False,
    kind: str = GENOME,
    batch: int = 1000,
) -> Iterator[list[str]]:
    """Each of ``rows`` with ``add`` appended, for the taxon its ``column`` (counting from 0) holds: ``by="id"`` its id (an old,
    merged id gives the current node), ``"name"`` its exact name (``Taxonomy.lookup``) or ``"link"`` a key of the ``kind`` given (``Taxonomy.links``, default ``genome``:
    an assembly accession; with ``gca_gcf`` and ``sources``).  ``add``: ``id``, ``name``, ``rank``, ``lineage`` (ids, ``|``), ``lineage_string``
    (GTDB's ``d__...;s__...``) or the name of a rank in the taxonomy (``genus``: the name of the ancestor of that rank).
    A value that is empty or names nothing gives empty cells; one that names several taxa (homonyms, or an accession of several
    versions or sources) gives empty cells too, or with ``ambiguous="first"`` those of the best.  How many were not found or ambiguous is logged
    (warning) when the rows are used up.  Rows are handled ``batch`` at a time."""
    check(tax, by, add, ambiguous)
    tally: Counter[str] = Counter()  # empty, missing, unclear, resolved
    for block in batched(rows, batch):
        keys = list(dict.fromkeys(row[column].strip() for row in block if len(row) > column and row[column].strip()))
        found: dict[str, Taxon | None] = {}
        for key, taxon in _resolve(tax, keys, by, ambiguous, sources, gca_gcf, kind).items():
            found[key] = taxon
        chains = tax.store.ancestors([t.id for t in found.values() if t], attrs=False) if any(found.values()) else {}
        for row in block:
            key = row[column].strip() if len(row) > column else ""
            taxon = found.get(key) if key else None
            tally["empty" if not key else "missing" if key not in found else "unclear" if taxon is None else "resolved"] += 1
            yield [*row, *([_cell(c, taxon, chains[taxon.id]) for c in add] if taxon else [""] * len(add))]
    what = {"link": "key", "name": "name"}.get(by, "id")
    parts = [f"{tally.total():,} rows", f"{tally['resolved']:,} resolved", f"{tally['missing']:,} {what}s not found", f"{tally['unclear']:,} ambiguous"]
    if tally["empty"]:
        parts.insert(1, f"{tally['empty']:,} empty")
    lost = tally["missing"] or tally["unclear"]
    log.log(logging.WARNING if lost else logging.INFO, "annotate: %s%s", ", ".join(parts), " (left empty)" if lost else "")


def _resolve(tax: Taxonomy, keys: list[str], by: str, ambiguous: str, sources: str | Sequence[str] | None, gca_gcf: bool, kind: str) -> dict[str, Taxon | None]:
    """The taxon of each key that names one; ``None`` for a key that names several and ``ambiguous`` says empty; keys that name nothing are left out."""
    if by == "id":
        return {k: t for k, t in zip(keys, tax.many(keys), strict=True) if t}
    out: dict[str, Taxon | None] = {}
    if by == "name":
        for key, hits in tax.lookup(keys).items():
            out[key] = hits[0] if len(hits) == 1 or ambiguous == "first" else None
        return out
    links = tax.links(keys, kind, gca_gcf=gca_gcf, sources=sources)
    firsts = {k: found[0].node for k, found in links.items() if not isinstance(found, Linked) and ambiguous == "first"}  # several versions or sources that disagree: the best
    taxa = dict(zip(firsts, tax.many(list(firsts.values())), strict=True))
    return {k: found.taxon if isinstance(found, Linked) else taxa.get(k) for k, found in links.items()}
