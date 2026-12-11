"""What a taxonomy is made of, and what a storage backend must answer.

``Rec`` is one node, ``Rows`` is a whole taxonomy as four streams and a small metadata
table (loaders produce them, stores take them in and give them out again).  ``Store`` is the
protocol the algorithms in :mod:`omnitax.core` are written against: a few
batched primitives, so a remote store costs one round trip per batch.
"""

from __future__ import annotations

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

EMPTY: Mapping[str, object] = MappingProxyType({})


class Unsupported(RuntimeError):
    """What a store cannot answer: a server too old for the call (see :class:`~omnitax.remote.RemoteStore`)."""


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
    """A node found by name: the ``name`` that matched and its class (``"name"`` for the node's own)."""

    rec: Rec
    name: str
    name_class: str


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


class Store(Protocol):
    """Batched primitives.  Unknown ids are left out of the answers; ids that are
    aliases (merged, renamed; at most ``MAX_ALIAS_HOPS`` steps) are answered with the current
    node, under the id asked.  ``kind`` and ``version`` say which taxonomy it is, ``meta`` holds its metadata tables (see :class:`Rows`);
    ``link_sources`` its link sources, in the order they were built, ``ranks`` the ranks of its nodes, ``name_classes`` the classes of its names."""

    kind: str  # of the taxonomy (ncbi, gtdb, custom, ...)
    version: str  # "" when it has none
    meta: Mapping[str, object]
    provenance: Mapping[str, object]  # of the tree: {"omnitax": version, "files": [{"source", "size", "sha256", "verified"}]}
    link_sources: Mapping[str, LinkSource]  # by label, in the order they were built
    ranks: Mapping[str, int]  # the ranks of the nodes, with their counts
    name_classes: Mapping[str, int]  # the classes of the names, with their counts

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]: ...

    def aliases(self, ids: Sequence[str]) -> dict[str, str | None]:
        """The alias rows of ``ids``, as stored and not followed: ``old -> new``, ``None`` for a deleted id.  Ids that are no alias are left out
        (an id can be an alias and a node at once: a reused one)."""
        ...

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        """Lineage of each id, root first, the node itself last.  ``attrs=False`` says the
        caller will not read ``Rec.attrs``: a store may leave them out (a remote one saves bytes)."""
        ...

    def roots(self) -> list[Rec]:
        """The roots (nodes without a parent), in tree order: one for a taxonomy with a single top node."""
        ...

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        """Children of each id (ids without children are left out)."""
        ...

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        """Nodes by name, each once, best first (see :meth:`omnitax.core.Taxonomy.search` for the
        ranking).  ``text`` is compared as :func:`query_text` makes it; empty gives nothing.  ``classes``
        are the name classes to look in; ``None``: all for an exact match, else all but authorities.
        ``within``: an id or ids of nodes (aliases are followed) whose subtrees, themselves included, are searched."""
        ...

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        """The node and everything below it, in pre-order (a node before its descendants), with whether each is a
        leaf; streamed.  Nothing for an unknown id."""
        ...

    def of_rank(self, rank: str) -> Iterator[Rec]:
        """Every node of a rank (streamed: NCBI has 2.5 million species)."""
        ...

    def by_name(self, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        """The nodes each text names exactly (compared as :func:`query_text` makes it, any class), each once, best
        first, as :meth:`search` with ``match="exact"`` would give them but for many texts at once; ``within`` restricts
        to the subtrees of one or more nodes (as in :meth:`search`); texts that name nothing are left out."""
        ...

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        """``(name, class)`` of each id, the best first: its own name (class ``"name"``), then synonyms etc."""
        ...

    def links(self, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        """The links of the sources of this ``kind`` for each base (see :func:`link_bases`): every version or region, every source.
        ``attrs=False`` leaves ``Link.attrs`` out (a translation does not read them, and a server saves the bytes)."""
        ...

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        """``(key, node id, source)`` of the links at ``id`` and everything below, of every kind (the source says which), streamed (there may be millions)."""
        ...

    def rows(self) -> Rows:
        """Everything, for export and copying edits.  The nodes come in the order of their ids (as strings; :func:`omnitax.diff.diff` merges two such streams)."""
        ...

    def close(self) -> None: ...
