"""What a taxonomy is made of, and what a storage backend must answer.

``Rec`` is one node, ``Rows`` is a whole taxonomy as four streams and a small metadata
table (loaders produce them, stores take them in and give them out again).  ``Store`` is the
protocol the algorithms in :mod:`omnitax.core` are written against: a few
batched primitives, so a remote store costs one round trip per batch.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import NamedTuple, Protocol

#: Version of the HTTP API of :mod:`omnitax.server`; :class:`~omnitax.remote.RemoteStore` refuses another.
API_VERSION = 1

#: Longest alias chain (merged ids merged again) and longest lineage the stores follow.
MAX_ALIAS_HOPS = 100
MAX_DEPTH = 10_000

#: How ``search`` compares: each mode finds what the one before finds, then more.
MATCHES = ("exact", "prefix", "substring", "fuzzy")

EMPTY: Mapping[str, object] = MappingProxyType({})


class Rec(NamedTuple):
    """One node.  ``parent`` is ``None`` for a root; ``attrs`` are taxonomy specific."""

    id: str
    parent: str | None
    rank: str
    name: str
    attrs: Mapping[str, object] = EMPTY


def to_wire(rec: Rec, attrs: bool = True) -> list:
    """``[id, parent, rank, name, attrs | null]``: how records travel (see :mod:`omnitax.server`)."""
    return [rec.id, rec.parent, rec.rank, rec.name, (dict(rec.attrs) or None) if attrs else None]


def from_wire(wire: Sequence) -> Rec:
    return Rec(wire[0], wire[1], wire[2], wire[3], MappingProxyType(wire[4]) if wire[4] else EMPTY)


class GenomeRow(NamedTuple):
    """One genome: its accession (see :func:`genome_key`), the node it belongs to and (optionally)
    its organism name.  Rows of a taxonomy list a genome once; a repeat is an error."""

    accession: str
    node: str
    organism: str | None = None


class Rows(NamedTuple):
    """A taxonomy as streams (any iterable, usually a lazy generator).

    ``names``: ``(node, name, class)`` for names beyond ``Rec.name`` (synonyms, ...).
    ``aliases``: ``(old id, current id | None)``; ``None`` is a deleted id.
    ``genomes``: :class:`GenomeRow`, or a plain ``(accession, node)`` pair.
    ``meta``: JSON-able tables about the whole taxonomy (NCBI: ``divisions``, ``genetic_codes``).
    """

    nodes: Iterable[Rec]
    names: Iterable[tuple[str, str, str]] = ()
    aliases: Iterable[tuple[str, str | None]] = ()
    genomes: Iterable[tuple] = ()
    meta: Mapping[str, object] = EMPTY


_SOURCE_PREFIX = re.compile(r"^(RS|GB)_")
_VERSION = re.compile(r"\.(\d+)$")


def genome_key(accession: str) -> str:
    """The key stores keep a genome under: the accession in upper case, without the ``RS_`` or
    ``GB_`` that GTDB puts in front (``RS_GCF_000005845.2`` is ``GCF_000005845.2``).  The version stays."""
    return _SOURCE_PREFIX.sub("", accession.strip().upper())


def split_accession(key: str) -> tuple[str, str]:
    """``("GCF_000005845", "2")``; the version is ``""`` when there is none."""
    match = _VERSION.search(key)
    return (key[: match.start()], match[1]) if match else (key, "")


def _other_source(base: str) -> str:
    """``GCA_1`` for ``GCF_1`` and the other way round."""
    return {"GCA_": "GCF_", "GCF_": "GCA_"}.get(base[:4], base[:4]) + base[4:]


def genome_bases(accessions: Iterable[str], gca_gcf: bool = False) -> list[str]:
    """What to ask :meth:`Store.genomes` for: the versionless accessions (``gca_gcf``: of both sources)."""
    bases = {split_accession(genome_key(a))[0] for a in accessions}
    return sorted(bases | {_other_source(b) for b in bases} if gca_gcf else bases)


def match_genome(accession: str, stored: Mapping[str, Sequence[GenomeRow]], gca_gcf: bool = False) -> list[GenomeRow]:
    """The stored genomes ``accession`` stands for (``stored``: the answer of :meth:`Store.genomes`
    for :func:`genome_bases`).  The same rule in every store and in ``translate``:

    1. the same accession wins;
    2. else, for an accession with a version, the genomes of that version (``gca_gcf``: of the other source);
    3. else all genomes of that number, whatever the version (a versionless accession ends here).

    One genome is a match, several (sorted by accession) are ambiguous, none: unknown.  ``gca_gcf``: ``GCA_`` and ``GCF_``
    accessions of one number are the same genome (otherwise they are two).
    """
    key = genome_key(accession)
    base, version = split_accession(key)
    candidates = sorted((g for b in ({base, _other_source(base)} if gca_gcf else {base}) for g in stored.get(b, ())), key=lambda g: g.accession)
    if same := [g for g in candidates if g.accession == key]:
        return same
    if version and (same := [g for g in candidates if split_accession(g.accession)[1] == version]):
        return same
    return candidates


class Store(Protocol):
    """Batched primitives.  Unknown ids are left out of the answers; ids that are
    aliases (merged, renamed; at most ``MAX_ALIAS_HOPS`` steps) are answered with the current
    node, under the id asked.  ``meta`` holds the taxonomy's metadata tables (see :class:`Rows`)."""

    meta: Mapping[str, object]

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]: ...

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        """Lineage of each id, root first, the node itself last.  ``attrs=False`` says the
        caller will not read ``Rec.attrs``: a store may leave them out (a remote one saves bytes)."""
        ...

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        """Children of each id (ids without children are left out)."""
        ...

    def search(self, text: str, rank: str | None, match: str, limit: int) -> list[Rec]:
        """Nodes whose name or synonym equals ``text`` (any case); for ``match`` ``"prefix"`` then
        also those that start with it, ``"substring"`` then also those that contain it, ``"fuzzy"``
        then also those that resemble it (``"exact"``: only the first).  Each node once, best first."""
        ...

    def of_rank(self, rank: str) -> Iterator[Rec]:
        """Every node of a rank (streamed: NCBI has 2.5 million species)."""
        ...

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        """``(name, class)`` of each id: its own name first (class ``"name"``), then synonyms etc."""
        ...

    def genomes(self, bases: Sequence[str]) -> dict[str, list[GenomeRow]]:
        """The genomes of each versionless accession (see :func:`genome_bases`), all versions."""
        ...

    def genomes_under(self, id: str) -> dict[str, str]:
        """``{accession: node id}`` of the genomes at ``id`` and everything below."""
        ...

    def rows(self) -> Rows:
        """Everything, for export and copying edits."""
        ...

    def close(self) -> None: ...
