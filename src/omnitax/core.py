"""``Taxonomy`` and ``Taxon``: every question about a taxonomy, written once against a ``Store``.

Nothing here knows whether the nodes sit in a dict, a SQLite file or behind a
server; it only calls the batched primitives of :class:`~omnitax.store.Store`.
Taxonomies are read-only: ``subset``, ``prune``, ``add``, ``remove`` and
``with_links`` return new in-memory taxonomies.
"""

from __future__ import annotations

import gzip
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import cache
from itertools import batched, chain
from typing import Any, Literal, NamedTuple, overload

from .memory import MemoryStore
from .store import EMPTY, GENOME, GTDB_RANKS, MATCHES, MAX_QUERY, Link, LinkSource, Rec, Rows, Store, link_bases, link_key, match_link

#: Ids that carry no taxonomic information and should not vote in a consensus.
UNINFORMATIVE = {"ncbi": ("12908", "28384", "48479")}  # unclassified, other, environmental samples

DEFAULT_THRESHOLD = 0.9  # the share of the weight a node must exceed when nothing else is known


class Defaults(NamedTuple):
    """The consensus rule of a conversion: the ``threshold`` and the abstention guard ``min_informative`` (``False``: no abstention)."""

    threshold: float
    min_informative: float | Literal[False]
    measured: bool = False  # whether the benchmark measured this conversion


#: What ``consensus`` and the conversions nobody measured use: the values of the measured one, for now.
FALLBACK = Defaults(DEFAULT_THRESHOLD, 0.2)
#: The defaults of ``translate`` by ``(kind of the source, kind of the target)``.  Only measured conversions are entered, each with its source.
DEFAULTS: dict[tuple[str, str], Defaults] = {
    # GTDB 232 -> NCBI 2026-11, bacteria and archaea, leave-one-species-out and leave-one-genome-out: benchmarks/translate_weights.py
    # (results/translate_weights.md; 0.9 for naming, 0.8 is better for placing novel genomes, see benchmarks/README.md).  ncbi -> gtdb and
    # release -> release were not measured and use FALLBACK.
    ("gtdb", "ncbi"): Defaults(0.9, 0.2, measured=True),
}


def _rule(defaults: Defaults, threshold: float | None, top: float | None, min_informative: float | Literal[False] | None) -> tuple[float | None, float | None]:
    """``(threshold, min_informative)`` to use: what was asked, else the defaults; ``top=`` has no abstention; no abstention is ``None``."""
    if top is not None:
        return threshold, None
    guard = defaults.min_informative if min_informative is None else min_informative
    return (defaults.threshold if threshold is None else threshold), (None if guard is False else guard)

#: Relative slack of weight comparisons, so that sums of fractional weights (1/3 + 1/3 + 1/3) do not
#: turn an exact tie into a coin toss.
EPSILON = 1e-9
MATCH_BATCH = 20_000  # accessions whose links are fetched at a time when translating

#: How ``translate`` weighs the genomes below a node.
WEIGHTS = ("leaf", "genome")

COLUMNS = ("id", "parent", "rank", "name", "lineage", "name_lineage", "rank_lineage", "lineage_string", "leaves", "children")

type Id = str | int | Taxon
type Ids = Id | Iterable[Id]
type Sources = str | Sequence[str] | None


class Placement(NamedTuple):
    """A consensus with its evidence (``details=True``): the ``taxon`` (or ``None``), the weight
    ``support`` of the votes at or below it, the ``total`` weight that counted at its level, and every vote as
    ``(taxon, weight)``, heaviest first.  With ``min_informative`` the votes above the taxon abstained: ``abstained``
    is their weight, ``total`` the rest (``total + abstained`` is the weight of all votes)."""

    taxon: Taxon | None
    support: float
    total: float
    votes: list[tuple[Taxon, float]]
    abstained: float = 0.0

    @property
    def share(self) -> float:
        return self.support / self.total if self.total else 0.0


class Match(NamedTuple):
    """A search hit (``details=True``): the ``taxon``, the ``name`` that matched and its class
    (``"name"`` for the node's own, else ``synonym``, ``common name``, ``unique name``, ...)."""

    taxon: Taxon
    name: str
    name_class: str


#: The ``source`` of the implicit links of a taxonomy to its own nodes.
IMPLICIT = "identity"


class Linked(NamedTuple):
    """What a taxonomy knows of a key: the ``key`` it is stored under, its ``taxon``, (when recorded) its ``name`` (the organism of a genome),
    the ``source`` of the link, the ``kind`` of the key and the link's ``attrs`` (a dict, or ``None``)."""

    key: str
    taxon: Taxon
    name: str | None
    source: str
    kind: str = GENOME
    attrs: Mapping[str, object] | None = None


def _id(node: Id) -> str:
    return node.id if isinstance(node, Taxon) else str(node)


def _ids(nodes: Ids) -> list[str]:
    return [_id(nodes)] if isinstance(nodes, str | int | Taxon) else [_id(n) for n in nodes]


def _slots(lineage: Sequence[Rec], ranks: Sequence[str]) -> list[Rec | None]:
    """The node of each rank in a lineage (nearest to the leaf), ``None`` where there is none."""
    by_rank = {rec.rank: rec for rec in lineage}
    return [by_rank.get(rank) for rank in ranks]


def _formal(rec: Rec) -> bool:
    """Informal species ("Escherichia sp. X") are marked ``specified_species`` false by NCBI."""
    return not (rec.rank == "species" and rec.attrs.get("specified_species") == 0)


def _lineage_string(chain: Sequence[Rec], ranks: Sequence[str], sep: str, prefixes: bool) -> str:
    """The names of a lineage on ``ranks``, root first; with ``prefixes`` each carries the first letter of its rank (``g__``) unless it has it already."""
    slots = _slots(chain, ranks)
    names = [rec.name if rec else "" for rec in slots]
    if prefixes:
        names = [name if name.startswith(prefix := f"{rank[0]}__") else prefix + name for rank, name in zip(ranks, names, strict=True)]
    return sep.join(names)


def _closest(chain: Sequence[Rec], ranks: Sequence[str] | None, formal: bool) -> Rec | None:
    """The last node of a lineage with one of ``ranks`` (any rank when ``None``), skipping informal species when ``formal``."""
    return next((r for r in reversed(chain) if (ranks is None or r.rank in ranks) and (not formal or _formal(r))), None)


class Taxon:
    """A node, bound to its taxonomy.  Immutable; equal when taxonomy and id are."""

    __slots__ = ("_rec", "taxonomy")

    def __init__(self, taxonomy: Taxonomy, rec: Rec) -> None:
        self.taxonomy = taxonomy
        self._rec = rec

    @property
    def id(self) -> str:
        return self._rec.id

    @property
    def name(self) -> str:
        return self._rec.name

    @property
    def rank(self) -> str:
        return self._rec.rank

    @property
    def attrs(self) -> Mapping[str, object]:
        return self._rec.attrs

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Taxon) and (self.taxonomy, self.id) == (other.taxonomy, other.id)

    def __hash__(self) -> int:
        return hash((self.taxonomy, self.id))

    def __repr__(self) -> str:
        return f"Taxon({self.id!r}, {self.name!r}, {self.rank!r})"

    def __str__(self) -> str:
        return self.name

    @property
    def names(self) -> list[tuple[str, str]]:
        """``(name, class)``: its own name (class ``"name"``), then synonyms, common names, ..."""
        return self.taxonomy.store.names([self.id]).get(self.id, [])

    @property
    def parent(self) -> Taxon | None:
        return self.taxonomy.get(self._rec.parent) if self._rec.parent else None

    @property
    def children(self) -> list[Taxon]:
        return [self.taxonomy._taxon(r) for r in self.taxonomy.store.children([self.id]).get(self.id, [])]

    def _lineage(self) -> list[Rec]:
        return self.taxonomy.store.ancestors([self.id])[self.id]

    def lineage(self, ranks: Sequence[str] | None = None, root: Id | None = None) -> list[Taxon] | list[Taxon | None]:
        """Root to this node; with ``ranks``, one slot per rank (``None`` where missing).  ``root``
        (an id or taxon) starts the lineage at that ancestor instead; it is empty (all slots
        ``None``) when ``root`` is not an ancestor of this node."""
        chain = self._lineage()
        if root is not None:
            start = next((i for i, r in enumerate(chain) if r.id == _id(root)), None)
            chain = chain[start:] if start is not None else []
        recs = chain if ranks is None else _slots(chain, ranks)
        return [self.taxonomy._taxon(r) if r else None for r in recs]  # type: ignore[return-value]

    def lineage_string(self, ranks: Sequence[str] = GTDB_RANKS, sep: str = ";", prefixes: bool = True) -> str:
        """The names of the lineage on ``ranks``, root first: ``d__Bacteria;p__Pseudomonadota;...;s__Escherichia coli``,
        GTDB's format (a missing rank stays empty: ``g__``).  ``prefixes=False``: the bare names.
        The prefix is the first letter of the rank, and a name that has it already (GTDB's) does not get it twice."""
        return _lineage_string(self._lineage(), ranks, sep, prefixes)

    def at(self, rank: str) -> Taxon | None:
        """This node or its ancestor of ``rank``."""
        return self.lineage([rank])[0]

    def closest(self, ranks: Sequence[str] | None = None, formal: bool = False) -> Taxon | None:
        """The nearest node, this one included, of one of ``ranks`` (any rank when ``None``);
        ``formal`` skips informally named species."""
        rec = _closest(self._lineage(), ranks, formal)
        return self.taxonomy._taxon(rec) if rec else None

    def descendants(self) -> list[Taxon]:
        """Everything below, in pre-order (a node before its descendants)."""
        return [self.taxonomy._taxon(r) for r, _ in self.taxonomy._subtrees([self._rec], below=True)]

    def leaves(self) -> list[Taxon]:
        """The leaves below; this node itself when it has no children."""
        return [self.taxonomy._taxon(r) for r, leaf in self.taxonomy._subtrees([self._rec]) if leaf]


def _tidy(weight: float) -> float:
    """``weight`` without the noise of adding fractions (187784.99999999988 is 187785.0)."""
    return float(f"{weight:.12g}")


def _votes(lineages: Mapping[str, list[Rec]], weights: Mapping[str, float], skip: set[str], lift: bool = False, ranks: Sequence[str] | None = None) -> list[tuple[list[Rec], float]]:
    """Who votes, as ``(lineage, weight)`` merged per leaf node: the ids with a lineage that does not pass through ``skip``.
    ``lift``: a vote on an informal species (or below one) is a vote for its nearest formal ancestor, and when ``ranks`` are
    given for its nearest ancestor of one of them ("unclassified X" nodes between are no taxa): it says nothing finer."""
    merged: dict[str, tuple[list[Rec], float]] = {}
    for key, weight in weights.items():
        chain = lineages.get(key)
        if chain and lift:
            chain = chain[: next((i for i, r in enumerate(chain) if not _formal(r)), len(chain))]
            if ranks is not None:
                chain = chain[: next((i + 1 for i in range(len(chain) - 1, -1, -1) if chain[i].rank in ranks), 0)]
        if chain and not any(r.id in skip for r in chain):
            merged[chain[-1].id] = (chain, merged.get(chain[-1].id, (chain, 0.0))[1] + weight)
    return list(merged.values())


def _lca(paths: Sequence[Sequence[str]]) -> str | None:
    """The last id the paths (lineages, root first) share."""
    common = []
    for column in zip(*paths, strict=False):
        if len(set(column)) > 1:
            break
        common.append(column[0])
    return common[-1] if common else None


def _decide(votes: Sequence[tuple[list[Rec], float]], threshold: float | None, top: float | None, min_informative: float | None = None) -> str | None:
    """The id of the consensus node of ``votes`` (see :meth:`Taxonomy.consensus`)."""
    if threshold is not None and top is not None:
        raise ValueError("give threshold or top, not both")
    paths = [([r.id for r in chain], weight) for chain, weight in votes]
    total = sum(weight for _, weight in paths)
    if not paths:
        return None
    if top is not None:
        return _top(paths, top, total)
    threshold = DEFAULT_THRESHOLD if threshold is None else threshold
    if threshold >= 1.0 and min_informative is None:
        return _lca([path for path, _ in paths])
    return _majority(paths, threshold, min_informative, total)


def _top(paths: Sequence[tuple[list[str], float]], top: float, total: float) -> str | None:
    """multitax's heuristic: the LCA of the heaviest votes that cover ``top`` of the weight."""
    chosen, covered = [], 0.0
    for path, weight in sorted(paths, key=lambda p: (-round(p[1], 9), -len(p[0]), p[0][-1])):
        chosen.append(path)
        covered += weight
        if covered >= top * total * (1 - EPSILON):
            break
    return _lca(chosen)


def _majority(paths: Sequence[tuple[list[str], float]], threshold: float, min_informative: float | None, total: float) -> str | None:
    """The deepest node that more than ``threshold`` of the weight that does not abstain there has as ancestor-or-self."""
    counts: defaultdict[str, float] = defaultdict(float)
    for path, weight in paths:
        for id in path:
            counts[id] += weight
    if min_informative is None:
        limit = threshold * total * (1 + EPSILON)
        best = min(((-depth, -counts[id], id) for path, _ in paths for depth, id in enumerate(path) if counts[id] > limit), default=None)  # the deeper node, then the heavier, then the smaller id
        return best[2] if best else None
    own: defaultdict[str, float] = defaultdict(float)  # the weight of the votes that end at a node
    for path, weight in paths:
        own[path[-1]] += weight
    where: dict[str, tuple[int, float]] = {}  # node -> (depth, weight of the votes at its proper ancestors, which abstain there)
    for path, _ in paths:
        j = len(path)
        while j and path[j - 1] not in where:  # the nodes above the first known one are known already
            j -= 1
        above = where[path[j - 1]][1] + own[path[j - 1]] if j else 0.0
        for depth in range(j, len(path)):
            where[path[depth]] = (depth, above)
            above += own[path[depth]]
    best = None
    for id, (depth, above) in where.items():
        informative = total - above
        if informative < min_informative * total * (1 - EPSILON):
            continue
        if counts[id] >= informative * (1 - EPSILON) if threshold >= 1.0 else counts[id] > threshold * informative * (1 + EPSILON):
            key = (-depth, -counts[id], id)
            best = key if best is None or key < best else best
    return best[2] if best else None


class Taxonomy:
    """A read-only taxonomy of any ``kind`` (``ncbi``, ``gtdb``, ``silva``, ``custom``, ...)."""

    def __init__(self, store: Store, kind: str = "custom", version: str | None = None, provenance: Mapping[str, Any] | None = None) -> None:
        self.store, self.kind, self.version, self.provenance = store, kind, version, dict(provenance or {})

    @classmethod
    def from_rows(cls, rows: Rows, kind: str = "custom", version: str | None = None, provenance: Mapping[str, Any] | None = None) -> Taxonomy:
        """``provenance``: ``{"files": [...]}`` of the tree and, under ``"link_sources"``, ``{label: {"files": [...]}}`` of each source of links."""
        provenance = dict(provenance or {})
        links = provenance.pop("link_sources", {})
        return cls(MemoryStore(rows, links), kind, version, provenance)

    @property
    def link_sources(self) -> Mapping[str, LinkSource]:
        """The sources of the links, by label, in the order they were built: ``LinkSource(kind, links, provenance)``, the
        provenance being the files the links came from (the assembly summaries, GTDB's metadata)."""
        return self.store.link_sources

    def _whole_provenance(self) -> dict[str, Any]:
        return {**self.provenance, "link_sources": {label: dict(g.provenance) for label, g in self.link_sources.items()}}

    @property
    def sources(self) -> tuple[str, ...]:
        """Where the taxonomy came from: the URLs or paths of its :attr:`provenance` files (not the overlays')."""
        return tuple(f["source"] for f in self.provenance.get("files", ()) if f.get("role") != "overlay")

    def apply(self, overlay: str | os.PathLike[str] | Sequence[str | os.PathLike[str]]) -> Taxonomy:
        """The taxonomy with ``overlay`` applied: a directory with ``nodes.tsv``, ``links.tsv`` and ``remove.tsv`` (or files named so), or several
        in turn.  An overlay says how nodes should be (a new id adds, an existing one changes), so it applies again to a newer version of the
        taxonomy; everything wrong with it is an :class:`omnitax.overlay.OverlayError` before anything is built.  The files are recorded in the
        provenance (``"role": "overlay"``).  See :mod:`omnitax.overlay` and the guide *Adding your own taxa*."""
        from .overlay import apply_all

        items = [overlay] if isinstance(overlay, str | os.PathLike) else list(overlay)
        rows, entries = apply_all(self.store.rows(), items)
        whole = self._whole_provenance()
        return Taxonomy.from_rows(rows, self.kind, self.version, {**whole, "files": [*whole.get("files", ()), *entries]})

    def close(self) -> None:
        """Release the file or connection behind the store."""
        self.store.close()

    def __enter__(self) -> Taxonomy:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Taxonomy({self.kind}:{self.version})" if self.version else f"Taxonomy({self.kind})"

    def _taxon(self, rec: Rec) -> Taxon:
        return Taxon(self, rec)

    def _derive(self, rows: Rows) -> Taxonomy:
        return Taxonomy.from_rows(rows, self.kind, self.version, self._whole_provenance())

    def _subtrees(self, recs: Iterable[Rec], below: bool = False) -> Iterator[tuple[Rec, bool]]:
        """The nodes ``recs`` and everything below them, each once, in pre-order, with whether each is a leaf
        (``below``: without the nodes themselves, unless another lies above them)."""
        seen: set[str] = set()
        for rec in recs:
            nodes = self.store.subtree(rec.id)
            if below:
                next(nodes, None)
            for sub, leaf in nodes:
                if sub.id not in seen:
                    seen.add(sub.id)
                    yield sub, leaf

    # -- lookup -------------------------------------------------------------

    def __getitem__(self, id: Id) -> Taxon:
        if (taxon := self.get(id)) is None:
            raise KeyError(_id(id))
        return taxon

    def __contains__(self, id: object) -> bool:
        return isinstance(id, str | int | Taxon) and self.get(id) is not None

    def get(self, id: Id) -> Taxon | None:
        return self.many([id])[0]

    def many(self, ids: Iterable[Id]) -> list[Taxon | None]:
        """One batched lookup; ``None`` where an id is unknown or deleted."""
        keys = [_id(i) for i in ids]
        found = self.store.nodes(keys)
        return [self._taxon(found[k]) if k in found else None for k in keys]

    @overload
    def search(self, text: str, rank: str | None = None, match: str = "prefix", limit: int = 10, classes: Sequence[str] | None = None, within: Id | None = None, details: Literal[False] = False) -> list[Taxon]: ...
    @overload
    def search(self, text: str, rank: str | None = None, match: str = "prefix", limit: int = 10, classes: Sequence[str] | None = None, within: Id | None = None, *, details: Literal[True]) -> list[Match]: ...
    def search(self, text, rank=None, match="prefix", limit=10, classes=None, within=None, details=False):
        """Nodes by name, for autocomplete: each once, best first, as taxa (``details=True``: as
        :class:`Match`, with the name that matched and its class).  ``rank`` keeps one rank and ``classes``
        the name classes to look in (a class, or classes); both must be there in the taxonomy (:attr:`ranks`,
        :attr:`name_classes`).  Without ``classes``, an exact match looks in all classes and the others in
        all but ``authority`` (NCBI's "Name Author, 1870": noise for autocomplete).  ``within`` (an id or taxon;
        ``KeyError`` when unknown) keeps the nodes at or below it.  Searching several taxonomies at once is not supported.

        ``text`` is compared as ``omnitax.store.normalize`` makes it: case, diacritics and the whitespace
        kind do not matter, ``_`` ``-`` and brackets are blanks, quotes and apostrophes are dropped
        (``baker's yeast``), ``×`` is ``x``.  Empty text finds nothing; a space at the end ends the last
        word (``escherichia `` finds what follows it).  At most 200 characters.

        What matches, by ``match``, each mode finding what the one before finds first:

        * ``"exact"``: names equal to ``text``, of any class (also authorities);
        * ``"prefix"`` (default): then names that start with it (first those where it ends at a word
          boundary: ``homo`` finds *Homo sapiens* before *Homola*), then names with a word that starts with it
          (``sapiens`` finds *Homo sapiens*), then abbreviated binomials (``e. coli`` finds *Escherichia
          coli*, ``e``, ``e.`` or nothing after the initial);
        * ``"substring"``: then names that contain it (needs a word of three letters or more, and the
          trigram index of a stored taxonomy; otherwise it is ``"prefix"``);
        * ``"fuzzy"``: then names that resemble it, typos included (needs the fuzzy index).

        Within a kind of match the order is: the node's own name, then its synonyms and common names, then
        ``includes`` and the like, then a
        standard rank (:data:`GTDB_RANKS`) before any other, then the shorter name, then alphabetically, then by node id.
        A node is listed once, by its best name.  Prefixes with very many names (a letter, ``esc``) are
        ranked on the best of them; an extremely common word start (``coli``) on the best 5000.
        """
        if match not in MATCHES:
            raise ValueError(f"match is one of {', '.join(MATCHES)}")
        if len(text) > MAX_QUERY:
            raise ValueError(f"search text is at most {MAX_QUERY} characters")
        classes = [classes] if isinstance(classes, str) else classes
        for what, given, known in (("rank", [rank] if rank is not None else [], self.ranks), ("name class", classes or [], self.name_classes)):
            if bad := [g for g in given if g not in known]:
                raise ValueError(f"no {what} {', '.join(map(repr, bad))} in {self!r} (there are: {', '.join(known)})")
        hits = self.store.search(text, rank, match, limit, classes, self[within].id if within is not None else None)
        return [Match(self._taxon(h.rec), h.name, h.name_class) for h in hits] if details else [self._taxon(h.rec) for h in hits]

    def lookup(self, names: Iterable[str]) -> dict[str, list[Taxon]]:
        """The nodes each name names exactly (as ``search(match="exact")``: any class, case and the like do not matter),
        best first, for many names in one batch; a name that names nothing is left out, one that names several nodes
        (homonyms: ``Morus``) has them all."""
        names = list(dict.fromkeys(names))
        return {name: [self._taxon(h.rec) for h in hits] for name, hits in self.store.by_name(names).items()}

    def of_rank(self, rank: str) -> Iterator[Taxon]:
        """Every node of ``rank``, streamed."""
        return (self._taxon(r) for r in self.store.of_rank(rank))

    @property
    def meta(self) -> Mapping[str, object]:
        """Tables about the whole taxonomy.  NCBI: ``divisions`` (``{"0": {"code": "BCT", "name":
        "Bacteria"}}``) and ``genetic_codes`` (``{"11": {"name": ..., "amino_acids": ..., "starts": ...}}``);
        the ids are those in a node's attrs (``division``, ``genetic_code``, ...), as strings."""
        return self.store.meta

    @property
    def ranks(self) -> Mapping[str, int]:
        """The ranks of the nodes, with how many there are of each (most first)."""
        return self.store.ranks

    @property
    def name_classes(self) -> Mapping[str, int]:
        """The classes of the names (``name`` is a node's own), with how many there are of each (NCBI: synonym,
        authority, common name, ...)."""
        return self.store.name_classes

    @property
    def uninformative(self) -> tuple[str, ...]:
        return UNINFORMATIVE.get(self.kind, ())

    # -- links ----------------------------------------------------------------

    @property
    def link_kinds(self) -> tuple[str, ...]:
        """The kinds of keys this taxonomy has links for: those of its link sources, in the order they were built, and its own kind
        last (every taxonomy implicitly carries ``<kind>:<id>`` for its nodes, merged ids reaching their current node)."""
        return (*dict.fromkeys(s.kind for s in self.store.link_sources.values() if s.kind != self.kind), self.kind)

    def _precedence(self, sources: Sources, kind: str | None = None) -> list[str]:
        """The link sources to use, best first: the labels asked for, or all in the order they were built; of one ``kind`` if given."""
        known = list(self.store.link_sources)
        wanted = known if sources is None else [sources] if isinstance(sources, str) else list(sources)
        if bad := [s for s in wanted if s not in known]:
            raise ValueError(f"no link source {', '.join(bad)} in {self!r} (there is: {', '.join(known) or 'none'})")
        return [s for s in wanted if kind is None or self.store.link_sources[s].kind == kind]

    def _match(self, kind: str, keys: Iterable[str], gca_gcf: bool, sources: list[str], first: bool, attrs: bool = True) -> dict[str, list[Link]]:
        """The links each key stands for (:func:`~omnitax.store.match_link`); unknown ones are left out."""
        return dict(self._matches(kind, keys, gca_gcf, sources, first, attrs))

    def _matches(self, kind: str, keys: Iterable[str], gca_gcf: bool, sources: list[str], first: bool, attrs: bool = False) -> Iterator[tuple[str, list[Link]]]:
        """:meth:`_match` lazily, ``MATCH_BATCH`` keys at a time, so that a million keys never have all their links in memory."""
        for chunk in batched(keys, MATCH_BATCH):
            stored = self.store.links(kind, link_bases(kind, chunk, gca_gcf), attrs=attrs)
            for key in chunk:
                if found := match_link(kind, key, stored, gca_gcf, sources, first):
                    yield key, found

    def _own_nodes(self, keys: Iterable[str]) -> dict[str, str]:
        """``{key: node id}`` for the implicit keys of this taxonomy: its own ids, merged ones reaching their current node."""
        found: dict[str, str] = {}
        for chunk in batched(keys, MATCH_BATCH):
            found.update((k, rec.id) for k, rec in self.store.nodes(list(chunk)).items())
        return found

    def _links_under(self, id: str, kinds: Sequence[str], sources: list[str]) -> dict[str, dict[str, str]]:
        """``{kind: {key: node}}`` of the links below ``id``, each key by the first of ``sources`` that links it (a key whose first link lies
        elsewhere is not below ``id``); of this taxonomy's own kind, its nodes' implicit keys."""
        link_sources = self.store.link_sources
        rank = {kind: {s: i for i, s in enumerate(sources) if link_sources[s].kind == kind} for kind in kinds}
        best: dict[str, dict[str, tuple[int, str]]] = {kind: {} for kind in kinds}
        for key, node, source in self.store.links_under(id):
            kind = link_sources[source].kind
            if kind in rank and source in rank[kind] and rank[kind][source] < best[kind].get(key, (len(rank[kind]), ""))[0]:
                best[kind][key] = (rank[kind][source], node)
        for kind in kinds:
            if later := [k for k, (r, _) in best[kind].items() if r > 0]:
                for links in self.store.links(kind, link_bases(kind, later), attrs=False).values():
                    for link in links:
                        if link.key in best[kind] and link.source in rank[kind] and rank[kind][link.source] < best[kind][link.key][0]:
                            del best[kind][link.key]
        under = {kind: {k: node for k, (_, node) in found.items()} for kind, found in best.items()}
        if self.kind in kinds:
            under[self.kind] = {rec.id: rec.id for rec, _ in self.store.subtree(id)}
        return under

    def links(self, keys: Iterable[str], kind: str = GENOME, *, gca_gcf: bool = False, sources: Sources = None) -> dict[str, Linked | list[Link]]:
        """Several links of one ``kind`` at once, keyed by the key as given: what a taxonomy knows of genomes (``kind="genome"``: assembly
        accessions), sequences (``"seq"``: INSDC accessions, with or without a region ``ACC.start.stop``) or the nodes of another taxonomy
        (``"ncbi"``: ``562``).  Each kind has its own matching rule (:func:`omnitax.store.match_link`): a genome accession finds the genome stored under it;
        failing that (``RS_``/``GB_`` prefixes and upper or lower case do not matter) the one stored version of its number if there is exactly one
        (``GCF_000005845.2`` finds ``GCF_000005845.1``, ``GCF_000005845`` finds the only version; ``gca_gcf``: ``GCA_`` and ``GCF_`` of one number
        are one genome, otherwise they are two); a sequence accession without a region stands for its regions, one with a region matches only itself;
        any other key must be the same.  The kind of this taxonomy itself needs no stored links: its ids are its keys (``ncbi.links(["12"], "ncbi")``
        finds the node 562 that 12 was merged into; the ``source`` is :data:`IMPLICIT`).

        ``sources``: the link sources to look in (a label, or labels best first, for the first that has the key); ``None``: all of the kind, which
        must then agree on the node.

        The answer holds a :class:`Linked` for each key that finds one link, the list of the candidate links (:class:`~omnitax.store.Link`, with
        their sources) for each one that is ambiguous (several versions or regions, sources that disagree) and nothing for the unknown."""
        if kind == self.kind:
            found = self._own_nodes(link_key(kind, k) for k in keys)
            taxa = dict(zip(found, self.many(list(found.values())), strict=True))
            return {k: Linked(link_key(kind, k), taxa[link_key(kind, k)], None, IMPLICIT, kind) for k in keys if link_key(kind, k) in found}
        matches = self._match(kind, keys, gca_gcf, self._precedence(sources, kind), first=sources is not None)
        nodes = sorted({m[0].node for m in matches.values() if len(m) == 1})
        taxa = dict(zip(nodes, self.many(nodes), strict=True))
        out: dict[str, Linked | list[Link]] = {}
        for key, found in matches.items():
            if len(found) > 1:
                out[key] = found
            elif taxon := taxa[found[0].node]:
                out[key] = Linked(found[0].key, taxon, found[0].name, found[0].source, kind, found[0].attrs)
        return out

    def link(self, key: str, kind: str = GENOME, *, gca_gcf: bool = False, sources: Sources = None) -> Linked | None:
        """One link by key (see :meth:`links`); ``None`` when unknown or ambiguous."""
        found = self.links([key], kind, gca_gcf=gca_gcf, sources=sources).get(key)
        return found if isinstance(found, Linked) else None

    def genomes(self, accessions: Iterable[str], gca_gcf: bool = False, sources: Sources = None) -> dict[str, Linked | list[Link]]:
        """:meth:`links` of kind ``genome``: several genomes by assembly accession."""
        return self.links(accessions, GENOME, gca_gcf=gca_gcf, sources=sources)

    def genome(self, accession: str, gca_gcf: bool = False, sources: Sources = None) -> Linked | None:
        """:meth:`link` of kind ``genome``: one genome by accession; ``None`` when unknown or ambiguous."""
        return self.link(accession, GENOME, gca_gcf=gca_gcf, sources=sources)

    def _via(self, other: Taxonomy, via: str | Sequence[str] | None) -> list[str]:
        """The kinds of keys a translation to ``other`` goes through: the ``via`` asked for, or every kind the two share.  A kind is shared when one
        has stored links of it and the other has stored links of it or is of that kind itself (its ids are the keys)."""
        mine, theirs = set(self.link_kinds[:-1]), set(other.link_kinds[:-1])
        shared = [k for k in (*self.link_kinds, *other.link_kinds) if (k in mine and (k in theirs or k == other.kind)) or (k in theirs and k == self.kind)]
        shared = list(dict.fromkeys(shared))
        if via is None:
            return shared
        wanted = [via] if isinstance(via, str) else list(via)
        if bad := [k for k in wanted if k not in shared]:
            raise ValueError(f"{self!r} and {other!r} share no links of kind {', '.join(bad)} (they share: {', '.join(shared) or 'none'})")
        return wanted

    # -- consensus ----------------------------------------------------------

    def defaults_for(self, other: Taxonomy) -> Defaults:
        """The ``threshold`` and ``min_informative`` that :meth:`translate` to ``other`` uses unless told otherwise (and whether the
        conversion was ``measured``; ``consensus`` and unmeasured conversions use :data:`FALLBACK`)."""
        return DEFAULTS.get((self.kind, other.kind), FALLBACK)

    def lca(self, nodes: Ids) -> Taxon | None:
        return self.consensus(nodes, threshold=1.0, min_informative=False)

    @overload
    def consensus(self, nodes: Mapping[Id, float] | Ids, threshold: float | None = None, *, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[False] = False) -> Taxon | None: ...
    @overload
    def consensus(self, nodes: Mapping[Id, float] | Ids, threshold: float | None = None, *, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[True]) -> Placement: ...
    def consensus(self, nodes, threshold=None, *, top=None, exclude=(), ranks=None, formal=False, min_informative=None, details=False):
        """The node that best summarizes ``nodes`` (ids, or ``{id: weight}``).

        ``threshold=t`` (default 0.9): the deepest node that strictly more than ``t`` of the
        weight has as ancestor-or-self (``1.0``: the strict LCA).  ``top=p``: the most common
        nodes until they cover ``p`` of the weight, then their LCA.  Giving both is an error.
        Ties are broken the same way everywhere: the deeper node wins, then the smaller id.
        Nodes in or below ``exclude`` and unknown ids do not vote.  ``ranks``/``formal`` lift the
        answer to :meth:`Taxon.closest`, which is ``None`` when nothing at or above the result has
        one of the ``ranks``: the signal to try a larger clade.  ``details=True`` returns a
        :class:`Placement` (the taxon, its support, the weight that counted, the weight that abstained and the votes) instead of the taxon.

        ``min_informative=f`` (default :data:`FALLBACK`, 0.2; ``False``: off; ``top=`` has no abstention) lets votes **abstain**.  A vote on an informal
        species (``specified_species`` false: "Xanthomonadaceae bacterium") is first lifted to its nearest formal ancestor (and with ``ranks``
        to its nearest ancestor of one of them: NCBI files such species under "unclassified X" nodes, which are no taxa); then, when a
        node is judged, the votes on its proper ancestors abstain: they say nothing against it, since they say nothing below
        their own node (votes in other branches still count against).  So 99 genomes only known as the family and one as the genus
        *Arenimonas* would give the genus.  The guard: the weight that did not abstain at a node must be at least ``f`` of all
        the weight, so that the one genome cannot decide alone (``f=0`` has no guard; the 99 and 1 above need ``f`` of at most
        0.01 to give the genus).  A :class:`Placement` has the ``support`` and the informative ``total`` of the answer and the ``abstained`` weight.
        """
        threshold, min_informative = _rule(FALLBACK, threshold, top, min_informative)
        weights = {_id(k): w for k, w in nodes.items()} if isinstance(nodes, Mapping) else Counter(_ids(nodes))
        lineages = self.store.ancestors(list(weights), attrs=formal or details or min_informative is not None)  # only ids vote; attrs tell the informal species (and fill the taxa of a Placement)
        skip = {r.id for r in self.store.nodes(_ids(exclude)).values()}
        votes = _votes(lineages, weights, skip, min_informative is not None, ranks)
        taxon = self._answer(_decide(votes, threshold, top, min_informative), votes, ranks, formal)
        return self._placement(taxon, votes, min_informative is not None) if details else taxon

    def _answer(self, found: str | None, votes: Sequence[tuple[list[Rec], float]], ranks: Sequence[str] | None, formal: bool) -> Taxon | None:
        """The node ``found`` (on the lineage of some vote), lifted to its closest of ``ranks``."""
        if found is None:
            return None
        chain = next(c for c, _ in votes if any(r.id == found for r in c))  # the lineage of any vote below it holds it and its ancestors
        chain = chain[: next(i for i, r in enumerate(chain) if r.id == found) + 1]
        rec = _closest(chain, ranks, formal) if ranks is not None or formal else chain[-1]
        return self.get(rec.id) if rec else None  # fetched again: the lineage may have come without attrs

    def _placement(self, taxon: Taxon | None, votes: Sequence[tuple[list[Rec], float]], abstain: bool = False) -> Placement:
        """The evidence of an answer; the lineages of the votes came with their attributes (``details``), so no fetch.  The
        weights are sums of fractions: rounded to 12 significant digits, which is far above their float noise."""
        support = sum(w for chain, w in votes if taxon and any(r.id == taxon.id for r in chain))
        above: set[str] = set()  # the proper ancestors of the taxon: votes that end there abstain
        if abstain and taxon:
            chain = next(c for c, _ in votes if any(r.id == taxon.id for r in c))
            above = {r.id for r in chain[: next(i for i, r in enumerate(chain) if r.id == taxon.id)]}
        abstained = sum(w for chain, w in votes if chain[-1].id in above)
        ordered = sorted(((self._taxon(chain[-1]), _tidy(w)) for chain, w in votes), key=lambda v: (-v[1], v[0].id))
        return Placement(taxon, _tidy(support), _tidy(sum(w for _, w in votes) - abstained), ordered, _tidy(abstained))

    @overload
    def translate(self, node: Id, other: Taxonomy, *, weight: str = "leaf", cap: bool | Sequence[str] = False, gca_gcf: bool = False, via: str | Sequence[str] | None = None, sources: Sources = None, other_sources: Sources = None, threshold: float | None = None, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[False] = False) -> Taxon | None: ...
    @overload
    def translate(self, node: Id, other: Taxonomy, *, weight: str = "leaf", cap: bool | Sequence[str] = False, gca_gcf: bool = False, via: str | Sequence[str] | None = None, sources: Sources = None, other_sources: Sources = None, threshold: float | None = None, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[True]) -> Placement: ...
    def translate(self, node, other, *, weight="leaf", cap=False, gca_gcf=False, via=None, sources=None, other_sources=None, threshold=None, top=None, exclude=(), ranks=None, formal=False, min_informative=None, details=False):
        """``node`` as a node of ``other``: the consensus (see :meth:`consensus`) of the nodes of
        ``other`` that hold the keys below ``node``.  Needs keys that both taxonomies share, joined as in :meth:`links` (an ambiguous key does
        not vote): genome accessions (NCBI's assemblies, GTDB's metadata), sequence accessions, or the ids of the taxonomy of one side that
        the other has links to (OTT nodes linking ``ncbi:562``).  ``via``: the kinds to use (a kind, or kinds; default: every kind the two share).
        ``gca_gcf`` as in :meth:`links`.  ``sources`` and ``other_sources`` choose the link sources of this taxonomy and of ``other``
        (a label, or labels best first; ``None``: all, in the order they were built).  A key linked
        by several sources votes once, with the node of the first one, whether they agree or not.

        ``weight="leaf"`` (default): every node of the subtree that holds links (the leaves, in
        practice, with genomes) votes with total weight 1, split equally among its keys in ``other``, so a
        heavily sequenced species does not outvote its genus (keys under ``exclude`` do not vote and
        do not share a leaf's weight).  ``"genome"``: every key votes 1.  (With keys that are the ids of the nodes themselves, every node
        holds one: use ``cap`` when an answer finer than ``node`` is unwanted.)
        ``cap=True``: never return something finer than ``node``: both are placed on a ladder of ranks,
        :data:`GTDB_RANKS` or the ranks (coarse to fine) of a sequence given as ``cap`` (a node of another rank by its nearest ancestor on
        the ladder) and a finer result is lifted to its nearest ancestor on the ladder at most
        ``node``'s.  Without a ladder rank in either lineage nothing is capped.  multitax's
        translation is ``weight="genome", cap=True`` with ``top=``.  The rest is as in
        :meth:`consensus` (``threshold`` and ``min_informative`` default to :meth:`defaults_for` the conversion); ``details=True`` returns a
        :class:`Placement` whose ``votes`` are the distribution of the keys over ``other``
        (multitax's ``translate(counts=True)``).
        """
        if weight not in WEIGHTS:
            raise ValueError(f"weight is one of {', '.join(WEIGHTS)}")
        threshold, min_informative = _rule(self.defaults_for(other), threshold, top, min_informative)
        source = self[node]
        pairs = self._voters(other, source.id, self._via(other, via), gca_gcf, sources, other_sources)  # (node of other, node of this holding the key), one per key
        skip = {r.id for r in other.store.nodes(_ids(exclude)).values()}
        lineages = other.store.ancestors(sorted({t for t, _ in pairs}), attrs=formal or details or min_informative is not None)  # one fetch, for the exclusion, the vote and the Placement
        if skip:  # keys of excluded nodes do not vote, nor share a leaf's weight
            excluded = {t for t in {t for t, _ in pairs} if any(r.id in skip for r in lineages.get(t, ()))}  # per node, not per key
            pairs = [(t, s) for t, s in pairs if t not in excluded]
        if weight == "genome":
            counts: Counter[str] = Counter(t for t, _ in pairs)
        else:
            size = Counter(s for _, s in pairs)  # keys with a node in ``other``, per source node
            counts = Counter()
            for target, held in pairs:
                counts[target] += 1 / size[held]
        votes = _votes(lineages, counts, skip, min_informative is not None, ranks)
        taxon = other._answer(_decide(votes, threshold, top, min_informative), votes, ranks, formal)
        if taxon and cap:
            taxon = self._capped(source, taxon, GTDB_RANKS if cap is True else tuple(cap))
        return other._placement(taxon, votes, min_informative is not None) if details else taxon

    def _voters(self, other: Taxonomy, id: str, kinds: Sequence[str], gca_gcf: bool, sources: Sources, other_sources: Sources) -> list[tuple[str, str]]:
        """``(node of other, node of this)`` for each key below ``id`` of the ``kinds`` that finds exactly one node of ``other``."""
        pairs: list[tuple[str, str]] = []
        for kind, keys in self._links_under(id, kinds, self._precedence(sources)).items():
            if kind == other.kind:  # the ids of ``other`` are the keys
                found = other._own_nodes(keys)
            else:
                found = {k: m[0].node for k, m in other._matches(kind, keys, gca_gcf, other._precedence(other_sources, kind), first=True) if len(m) == 1}
            pairs.extend((found[k], keys[k]) for k in found)
        return pairs

    @staticmethod
    def _capped(source: Taxon, result: Taxon, ladder: Sequence[str]) -> Taxon:
        """``result``, or its nearest ancestor on the ``ladder`` of ranks (coarse to fine) no finer than ``source``'s."""
        ranks = {rank: i for i, rank in enumerate(ladder)}
        wanted = next((ranks[r.rank] for r in reversed(source._lineage()) if r.rank in ranks), None)
        lineage = result._lineage()
        have = next((ranks[r.rank] for r in reversed(lineage) if r.rank in ranks), None)
        if wanted is None or have is None or have <= wanted:
            return result
        keep = next((r for r in reversed(lineage) if ranks.get(r.rank, len(ranks)) <= wanted), None)
        return result.taxonomy._taxon(keep) if keep else result

    # -- copies -------------------------------------------------------------

    def subset(self, ids: Ids, descendants: bool = False) -> Taxonomy:
        """The nodes ``ids`` with their ancestors (and with ``descendants`` everything below)."""
        start = self.store.nodes(_ids(ids))
        keep = {r.id for lineage in self.store.ancestors(list(start), attrs=False).values() for r in lineage}
        if descendants:
            keep |= {r.id for r, _ in self._subtrees(start.values())}
        return self._derive(self._filtered(keep))

    def prune(self, ids: Ids, keep: bool = False) -> Taxonomy:
        """Without the nodes ``ids`` and everything below them (``keep``: they stay, as leaves, unless
        another of them lies above).  Links of removed nodes are dropped."""
        start = self.store.nodes(_ids(ids))
        return self._derive(self._filtered({r.id for r, _ in self._subtrees(start.values(), below=keep)}, invert=True))

    def _filtered(self, ids: set[str], invert: bool = False) -> Rows:
        rows = self.store.rows()
        ok = (lambda i: i not in ids) if invert else ids.__contains__
        return Rows(
            (r for r in rows.nodes if ok(r.id)),
            (n for n in rows.names if ok(n[0])),
            ((old, new) for old, new in rows.aliases if new is None or ok(new)),
            (g for g in rows.links if ok(g.node)),
            rows.meta,
        )

    def add(self, id: str | int, parent: Id | None, name: str | None = None, rank: str = "no rank", **attrs: object) -> Taxonomy:
        """With one more node (``parent=None``: a root)."""
        if self.get(id) is not None:
            raise ValueError(f"{id} exists already")
        parent_id = None if parent is None else self[parent].id
        rec = Rec(str(id), parent_id, rank, name if name is not None else str(id), attrs or EMPTY)
        rows = self.store.rows()
        return self._derive(rows._replace(nodes=chain(rows.nodes, [rec])))

    def remove(self, id: Id) -> Taxonomy:
        """Without one node; its children and links move to its parent."""
        gone = self[id]._rec
        rows = self.store.rows()
        return self._derive(
            Rows(
                (r._replace(parent=gone.parent) if r.parent == gone.id else r for r in rows.nodes if r.id != gone.id),
                (n for n in rows.names if n[0] != gone.id),
                ((old, gone.parent if new == gone.id else new) for old, new in rows.aliases),
                (g._replace(node=gone.parent) if g.node == gone.id else g for g in rows.links if g.node != gone.id or gone.parent),
                rows.meta,
            )
        )

    def with_links(self, links: Iterable[tuple], source: str | None = None, kind: str | None = None) -> Taxonomy:
        """With more links, ``(key, node id[, name[, source[, kind]]])``, e.g. GTDB's genome to NCBI taxid links.  ``source`` and ``kind`` label them
        (default: their own, else ``"taxonomy"`` and ``"genome"``).  A source that links a key the taxonomy has from it already is an error, and so
        is a source of two kinds."""
        rows = self.store.rows()
        given = {k: v for k, v in (("source", source), ("kind", kind)) if v is not None}
        return self._derive(rows._replace(links=chain(rows.links, (Link(*g)._replace(**given) for g in links))))

    def save(self, path: str, *, fuzzy: bool = True) -> None:
        """Add this taxonomy to a SQLite file as ``kind:version``, replacing that taxonomy if the
        file has it; all or nothing.  ``fuzzy`` adds the fuzzy-search index.  Progress is logged
        by the ``omnitax`` logger."""
        from .dbwrite import write_taxonomy

        write_taxonomy(path, self.store.rows(), self.kind, self.version, self._whole_provenance(), fuzzy=fuzzy)

    def write_taxdump(
        self,
        directory: str,
        *,
        ids: str = "auto",
        genome_nodes: bool | None = None,
        links: str = GENOME,
        sources: Sources = None,
        rank_names: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Write the taxonomy as an NCBI-style taxdump (``nodes.dmp``, ``names.dmp``, ``merged.dmp``, ``delnodes.dmp``, and ``taxid.map``: the
        keys of the ``links`` kind, of ``sources``, and their taxids) that Kraken2, KMCP, ganon or TaxonKit read; returns the counts.

        ``ids="auto"``: ids that are all numbers (NCBI) stay, others are made as TaxonKit's ``create-taxdump`` makes them, so that
        they are those of the gtdb-taxdump releases (the xxHash64 of the rank and the lower-cased name, 31 bits, the root 1; a collision moves
        to the next number).  ``"keep"`` and ``"hash"`` force one.  ``genome_nodes``: the genomes (links of kind ``genome``) become ``no rank``
        nodes under their species, named by their assembly number, and the map gives their taxids (default: for a GTDB taxonomy).  ``rank_names``:
        the rank names to write (hashed ids: ``domain`` is ``superkingdom``, as TaxonKit writes it; NCBI's own ids keep ``domain``).  Aliases
        become ``merged.dmp`` and ``delnodes.dmp`` when their ids are numbers.  See :mod:`omnitax.taxdump`."""
        from .taxdump import write_taxdump

        return write_taxdump(self, directory, ids=ids, genome_nodes=genome_nodes, links=links, sources=sources, rank_names=rank_names)

    # -- reports ------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        rows, rank_of, parents = self.store.rows(), {}, set()
        for rec in rows.nodes:
            rank_of[rec.id] = rec.rank
            parents.add(rec.parent)
        leaf_ranks = Counter(rank for id, rank in rank_of.items() if id not in parents)
        return {
            "nodes": len(rank_of),
            "leaves": leaf_ranks.total(),
            "ranks": Counter(rank_of.values()),
            "leaf_ranks": leaf_ranks,
            "aliases": sum(1 for _ in rows.aliases),
            "links": sum(1 for _ in rows.links),
        }

    def write(
        self,
        path: str,
        columns: Sequence[str] = ("id", "parent", "rank", "name"),
        *,
        ranks: Sequence[str] | None = None,
        sep: str = "\t",
        sep_multi: str = "|",
    ) -> None:
        """One line per node (``.gz`` paths are compressed).  ``columns``: id, parent, rank,
        name, lineage, name_lineage, rank_lineage (ids, names or ranks from the root down;
        with ``ranks``, one slot per rank and only nodes of those ranks are written),
        lineage_string (:meth:`Taxon.lineage_string`, on ``ranks`` or the standard ones),
        leaves, children (ids)."""
        if bad := [c for c in columns if c not in COLUMNS]:
            raise ValueError(f"unknown columns {bad}; choose from {COLUMNS}")
        join = sep_multi.join
        kids: dict[str, list[str]] = defaultdict(list)
        if "children" in columns or "leaves" in columns:
            for rec in self.store.rows().nodes:
                if rec.parent:
                    kids[rec.parent].append(rec.id)

        @cache
        def leaves(id: str) -> list[str]:
            return [leaf for kid in kids[id] for leaf in leaves(kid)] if id in kids else [id]

        fields: dict[str, Callable[[Rec, list[Rec], list[Rec | None]], str]] = {
            "id": lambda r, lineage, line: r.id,
            "parent": lambda r, lineage, line: r.parent or "",
            "rank": lambda r, lineage, line: r.rank,
            "name": lambda r, lineage, line: r.name,
            "lineage": lambda r, lineage, line: join(x.id if x else "" for x in line),
            "name_lineage": lambda r, lineage, line: join(x.name if x else "" for x in line),
            "rank_lineage": lambda r, lineage, line: join(x.rank if x else "" for x in line),
            "lineage_string": lambda r, lineage, line: _lineage_string(lineage, ranks or GTDB_RANKS, ";", True),
            "children": lambda r, lineage, line: join(kids.get(r.id, ())),
            "leaves": lambda r, lineage, line: join(leaves(r.id)),
        }
        with (gzip.open if str(path).endswith(".gz") else open)(path, "wt") as out:
            nodes = (r for r in self.store.rows().nodes if ranks is None or r.rank in ranks)
            for batch in batched(nodes, 1000):
                lineages = self.store.ancestors([r.id for r in batch], attrs=False) if any("lineage" in c for c in columns) else {}
                for rec in batch:
                    lineage = lineages.get(rec.id, [])
                    line = lineage if ranks is None else _slots(lineage, ranks)
                    out.write(sep.join(fields[c](rec, lineage, line) for c in columns) + "\n")
