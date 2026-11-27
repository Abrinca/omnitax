"""The kinds of keys of a link, in one place: how a key is written, split and matched, and how a row of links is checked.

A link attaches a key to a node.  The kind says what the key is, and so how it is matched:

* ``genome``  an assembly accession (GCF_000005845.2): exact; else the same version; else the same number (versions of an assembly);
* ``seq``     an INSDC sequence accession, optionally with a region (``ACC.start.stop``, SILVA's ids): exact; else the same accession,
              whatever the region (so an accession without a region stands for its regions, and a region finds the only other one stored,
              as a genome's number stands for its versions); several regions left are ambiguous;
* anything else (a taxonomy kind: ``ncbi`` with the key ``562``): exact.

Every taxonomy also carries an *implicit* link ``<its kind>:<id>`` for each of its own nodes (see ``Taxonomy.links``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence

from .store import GENOME, SEQ, Link

_REGION = re.compile(r"\.(\d+)\.(\d+)$")


def genome_key(accession: str) -> str:
    """The key stores keep a genome under: the accession in upper case, without the ``RS_`` or
    ``GB_`` that GTDB puts in front (``RS_GCF_000005845.2`` is ``GCF_000005845.2``).  The version stays."""
    key = accession.strip().upper()
    return key[3:] if key[:3] in ("RS_", "GB_") else key


def split_accession(key: str) -> tuple[str, str]:
    """``("GCF_000005845", "2")``; the version is ``""`` when there is none."""
    base, dot, version = key.rpartition(".")
    return (base, version) if dot and version.isascii() and version.isdigit() else (key, "")


def link_key(kind: str, key: str) -> str:
    """The key as stores keep it: a genome as :func:`genome_key`, a sequence accession in upper case, any other key as it is (stripped)."""
    return genome_key(key) if kind == GENOME else key.strip().upper() if kind == SEQ else key.strip()


def split_key(kind: str, key: str) -> tuple[str, str]:
    """``(base, rest)`` of a key as stored: a genome's accession without and with its version, a sequence's accession without and with its
    region (``"start.stop"``), any other key whole.  The base is what stores index and what :meth:`Store.links` is asked for."""
    if kind == GENOME:
        return split_accession(key)
    if kind == SEQ and (found := _REGION.search(key)):
        return key[: found.start()], f"{found[1]}.{found[2]}"
    return key, ""


def _other_database(base: str) -> str:
    """``GCA_1`` for ``GCF_1`` and the other way round."""
    return {"GCA_": "GCF_", "GCF_": "GCA_"}.get(base[:4], base[:4]) + base[4:]


def link_bases(kind: str, keys: Iterable[str], gca_gcf: bool = False) -> list[str]:
    """What to ask :meth:`Store.links` for: the bases of the keys (``gca_gcf``: of both databases, for genomes)."""
    bases = {split_key(kind, link_key(kind, k))[0] for k in keys}
    return sorted(bases | {_other_database(b) for b in bases} if gca_gcf and kind == GENOME else bases)


def as_link(row: tuple) -> Link:
    """A row of ``Rows.links`` (a :class:`Link`, or a plain ``(key, node[, name[, source[, kind[, attrs]]]])`` tuple) as a Link with its key as stores keep it."""
    link = Link(*row)
    return link._replace(key=link_key(link.kind, link.key))


def link_id(row: tuple) -> tuple[str, str]:
    """``(key as stored, source)``: what names a link; a source lists a key once."""
    link = as_link(row)
    return link.key, link.source


def checked_links(rows: Iterable[tuple]) -> Iterator[Link]:
    """``rows`` as links, each source one kind (a source of two kinds is a ``ValueError``)."""
    kinds: dict[str, str] = {}
    for row in rows:
        link = as_link(row)
        if kinds.setdefault(link.source, link.kind) != link.kind:
            raise ValueError(f"the source {link.source} has links of two kinds: {kinds[link.source]} and {link.kind}")
        yield link


def match_link(kind: str, key: str, stored: Mapping[str, Sequence[Link]], gca_gcf: bool = False, sources: Sequence[str] = (), first: bool = True) -> list[Link]:
    """The links ``key`` stands for (``stored``: the answer of :meth:`Store.links` for :func:`link_bases`).  The same rule in every store and in
    ``translate``.  Of the links of the ``sources`` (labels, best first; none given: all):

    1. the same key wins;
    2. else, for a genome with a version, the genomes of that version (``gca_gcf``: of the other database);
    3. else all links of that base (a genome's number whatever the version, a sequence's accession whatever the region).

    Several keys left are ambiguous.  One key may be linked by several sources: ``first`` takes the best source; otherwise the sources
    must agree on the node (the answer is then the best link), or they are ambiguous.  So one link is a match, several are ambiguous,
    none: unknown.  ``gca_gcf``: ``GCA_`` and ``GCF_`` accessions of one number are the same genome (otherwise they are two).
    """
    key = link_key(kind, key)
    base, rest = split_key(kind, key)
    rank = {s: i for i, s in enumerate(sources)}
    if not gca_gcf and len(only := stored.get(base, ())) == 1:  # the common case, and the same answer: one link is the match if its source is wanted
        return list(only) if not rank or only[0].source in rank else []
    bases = {base, _other_database(base)} if gca_gcf and kind == GENOME else {base}
    wanted = sorted((g for b in bases for g in stored.get(b, ()) if not rank or g.source in rank), key=lambda g: (g.key, rank.get(g.source, 0)))  # by key, the best source first
    same_key = [g for g in wanted if g.key == key]
    same_version = [g for g in wanted if kind == GENOME and rest and split_accession(g.key)[1] == rest]
    found = same_key or same_version or wanted  # rule 1, 2, 3
    if len({g.key for g in found}) > 1 or (not first and len({g.node for g in found}) > 1):
        return found
    return found[:1]
