"""What a taxonomy is made of, and what a storage backend must answer.

``Rec`` is one node, ``Rows`` is a whole taxonomy as four streams and a small metadata
table (loaders produce them, stores take them in and give them out again).  ``Store`` is the
protocol the algorithms in :mod:`omnitax.core` are written against: a few
batched primitives, so a remote store costs one round trip per batch.
"""

from __future__ import annotations

import re
import unicodedata
from array import array
from collections.abc import Iterable, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import NamedTuple, Protocol

#: Version of the HTTP API of :mod:`omnitax.server`; :class:`~omnitax.remote.RemoteStore` refuses another.
API_VERSION = 1

#: Longest alias chain (merged ids merged again) and longest lineage the stores follow.
MAX_ALIAS_HOPS = 100
MAX_DEPTH = 10_000

#: GTDB's seven ranks, domain ... species.  They also define the ``d__...;s__`` format of ``lineage_string()``.  This is not a universal ladder
#: (there is no kingdom: eukaryotes have one, and NCBI's prokaryotes since 2024): every function that needs ranks takes ``ranks=`` for another.
GTDB_RANKS = ("domain", "phylum", "class", "order", "family", "genus", "species")

#: How ``search`` compares: each mode finds what the one before finds, then more.
MATCHES = ("exact", "prefix", "substring", "fuzzy")

#: Longest text ``search`` takes (the server's limit for any string too).
MAX_QUERY = 200

#: Name classes the word index leaves out (NCBI's authorities: "Name Author, 1870"), so only exact searches
#: and searches that ask for them by ``classes`` find them.
NOT_INDEXED = ("authority",)

#: How good a name class is (smaller: better; the node's own name is ``name``; any other class is 1).
#: Authorities ("Name Author, 1870") only match exactly: they are noise for autocomplete.
CLASS_RANK = {"name": 0, "includes": 2, "in-part": 2, "type material": 2, "authority": 3}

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


#: The ``source`` of links that come with a taxonomy (a loader's own, or given without one).
DEFAULT_SOURCE = "taxonomy"
#: The kinds of keys with a rule of their own (see below); the kind of any other key is that of a taxonomy (``ncbi``, ``gbif``, ...).
GENOME, SEQ = "genome", "seq"


class Hit(NamedTuple):
    """A node found by name: the ``name`` that matched (see :func:`name_pref`) and its class
    (``"name"`` for the node's own)."""

    rec: Rec
    name: str
    name_class: str


# -- names: how they are compared and ranked ----------------------------------------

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


def node_key(node: str) -> tuple[int, int, str]:
    """Orders node ids that tie: numerically when the id is digits (``9`` before ``10``), after those textually.
    ``write_taxonomy`` sorts the names of a taxonomy by the same rule in SQL."""
    return (0, int(node), "") if node.isascii() and node.isdigit() and len(node) <= 18 else (1, 0, node)


def name_pref(lc: str, name_class: str, rank: str) -> int:
    """How good a name is, whatever the query (smaller is better): the class (:data:`CLASS_RANK`: a node's own
    name, then synonyms and common names, then ``includes`` and the like), then whether the node has a standard
    rank, then the length.  The stores sort a match by this, then by ``lc``, the node id and the order of the names."""
    return name_pref_of(lc, name_class) + (rank not in GTDB_RANKS) * NONSTANDARD


def name_pref_of(lc: str, name_class: str) -> int:
    """:func:`name_pref` without the rank (the part a database can add itself: ``NONSTANDARD`` for a rank that is not standard)."""
    return CLASS_RANK.get(name_class, 1) * 2 * NONSTANDARD + min(len(lc), NONSTANDARD - 1)


NONSTANDARD = 1024  # the weight of a rank that is not standard in name_pref: above any length


def number_tree(pairs: Iterable[tuple[str, str | None]]) -> tuple[list[str], array]:
    """Nested intervals for a forest given as ``(id, parent)`` in the order of ``id``: the ids in pre-order
    (children in the order of ``id``), and for each the size of its subtree.  A node's ``left`` is its position
    (1 for the first) and its ``right`` is ``left + size - 1``, so a node is in the subtree of another exactly
    when its ``left`` is between theirs.  A parent that is no node makes a root; nodes that no root reaches (a cycle) are left out."""
    ids: list[str] = []
    parents: list[str | None] = []
    for id, parent in pairs:
        ids.append(id)
        parents.append(parent)
    index = {id: i for i, id in enumerate(ids)}
    n = len(ids)
    up = array("i", (index.get(p, -1) if p is not None else -1 for p in parents))
    first = array("i", bytes(4 * (n + 2)))  # children of i: kids[first[i]:first[i + 1]], by CSR
    for parent in up:
        first[parent + 2] += 1  # parent -1 (roots) counts in slot 1
    for i in range(1, n + 2):
        first[i] += first[i - 1]
    kids, fill = array("i", bytes(4 * n)), array("i", first)
    for child, parent in enumerate(up):
        kids[fill[parent + 1]] = child
        fill[parent + 1] += 1
    order = array("i")
    stack = list(reversed(kids[first[0] : first[1]]))  # the roots
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(reversed(kids[first[node + 1] : first[node + 2]]))
    size = array("i", [1]) * n
    for node in reversed(order):
        if up[node] >= 0:
            size[up[node]] += size[node]
    return [ids[i] for i in order], array("i", (size[i] for i in order))


class Link(NamedTuple):
    """One link: a ``key`` attached to a ``node``, with a ``name`` (the organism of a genome, ...; optional), the ``source`` of the
    link (``"ncbi-assemblies"``, ``"gtdb:232"``, ...) and the ``kind`` of the key.  ``attrs`` is one dict of any JSON-able fields, so a new field never needs a new column.  A source lists a key once, a repeat is an error;
    different sources may list it, and may disagree about its node.  The kind of a source is one for all its links."""

    key: str
    node: str
    name: str | None = None
    source: str = DEFAULT_SOURCE
    kind: str = GENOME
    attrs: Mapping[str, object] | None = None  # what else is known of the link (an assembly's category and level, ...): any JSON-able dict


class LinkSource(NamedTuple):
    """A source of links: their ``kind``, how many it has in the taxonomy and the ``provenance`` of the files they came from
    (``{"files": [...]}``, see :mod:`omnitax.loaders`)."""

    kind: str
    links: int
    provenance: Mapping[str, object]


class Rows(NamedTuple):
    """A taxonomy as streams (any iterable, usually a lazy generator).

    ``names``: ``(node, name, class)`` for names beyond ``Rec.name`` (synonyms, ...).
    ``aliases``: ``(old id, current id | None)``; ``None`` is a deleted id.
    ``links``: :class:`Link`, or a plain ``(key, node[, name[, source[, kind[, attrs]]]])`` tuple.
    ``meta``: JSON-able tables about the whole taxonomy (NCBI: ``divisions``, ``genetic_codes``).
    """

    nodes: Iterable[Rec]
    names: Iterable[tuple[str, str, str]] = ()
    aliases: Iterable[tuple[str, str | None]] = ()
    links: Iterable[tuple] = ()
    meta: Mapping[str, object] = EMPTY


# -- the kinds of keys: one place for how a key is written, split and matched ------------------------
#
# A link attaches a key to a node.  The kind says what the key is, and so how it is matched:
#   ``genome``  an assembly accession (GCF_000005845.2): exact; else the same version; else the same number (versions of an assembly);
#   ``seq``     an INSDC sequence accession, optionally with a region (``ACC.start.stop``, SILVA's ids): exact; else the same accession,
#               whatever the region (so an accession without a region stands for its regions, as a genome's number for its versions);
#   anything else (a taxonomy kind: ``ncbi`` with the key ``562``): exact.
# Every taxonomy also carries an *implicit* link ``<its kind>:<id>`` for each of its own nodes (see ``Taxonomy.links``).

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
    found = sorted((g for b in ({base, _other_database(base)} if gca_gcf and kind == GENOME else {base}) for g in stored.get(b, ()) if not rank or g.source in rank), key=lambda g: (g.key, rank.get(g.source, 0)))
    if (same := [g for g in found if g.key == key]) or (kind == GENOME and rest and (same := [g for g in found if split_accession(g.key)[1] == rest])):
        found = same
    if len({g.key for g in found}) > 1 or (not first and len({g.node for g in found}) > 1):
        return found
    return found[:1]


class Store(Protocol):
    """Batched primitives.  Unknown ids are left out of the answers; ids that are
    aliases (merged, renamed; at most ``MAX_ALIAS_HOPS`` steps) are answered with the current
    node, under the id asked.  ``meta`` holds the taxonomy's metadata tables (see :class:`Rows`);
    ``link_sources`` its link sources, in the order they were built, ``ranks`` the ranks of its nodes, ``name_classes`` the classes of its names."""

    meta: Mapping[str, object]
    provenance: Mapping[str, object]  # of the tree: {"omnitax": version, "files": [{"source", "size", "sha256", "verified"}]}
    link_sources: Mapping[str, LinkSource]  # by label, in the order they were built
    ranks: Mapping[str, int]  # the ranks of the nodes, with their counts
    name_classes: Mapping[str, int]  # the classes of the names, with their counts

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]: ...

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        """Lineage of each id, root first, the node itself last.  ``attrs=False`` says the
        caller will not read ``Rec.attrs``: a store may leave them out (a remote one saves bytes)."""
        ...

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        """Children of each id (ids without children are left out)."""
        ...

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | None) -> list[Hit]:
        """Nodes by name, each once, best first (see :meth:`omnitax.core.Taxonomy.search` for the
        ranking).  ``text`` is compared as :func:`query_text` makes it; empty gives nothing.  ``classes``
        are the name classes to look in; ``None``: all for an exact match, else all but authorities.
        ``within``: the id of a node (a current one) whose subtree, itself included, is searched."""
        ...

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        """The node and everything below it, in pre-order (a node before its descendants), with whether each is a
        leaf; streamed.  Nothing for an unknown id."""
        ...

    def of_rank(self, rank: str) -> Iterator[Rec]:
        """Every node of a rank (streamed: NCBI has 2.5 million species)."""
        ...

    def by_name(self, texts: Sequence[str]) -> dict[str, list[Hit]]:
        """The nodes each text names exactly (compared as :func:`query_text` makes it, any class), each once, best
        first, as :meth:`search` with ``match="exact"`` would give them but for many texts at once; texts that name nothing are left out."""
        ...

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        """``(name, class)`` of each id, the best first (see :func:`name_pref`): its own name (class ``"name"``), then synonyms etc."""
        ...

    def links(self, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        """The links of the sources of this ``kind`` for each base (see :func:`link_bases`): every version or region, every source.
        ``attrs=False`` leaves ``Link.attrs`` out (a translation does not read them, and a server saves the bytes)."""
        ...

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        """``(key, node id, source)`` of the links at ``id`` and everything below, of every kind (the source says which), streamed (there may be millions)."""
        ...

    def rows(self) -> Rows:
        """Everything, for export and copying edits."""
        ...

    def close(self) -> None: ...
