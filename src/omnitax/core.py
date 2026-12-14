"""``Taxonomy`` and ``Taxon``: every question about a taxonomy, written once against a ``Store``.

Nothing here knows whether the nodes sit in a SQLite file or behind a
server; it only calls the batched primitives of :class:`~omnitax.store.Store`.
Taxonomies are read-only: ``subset``, ``prune``, ``apply`` and
``with_links`` return new taxonomies, each in a temporary SQLite file of its own (see :meth:`Taxonomy.build`).
"""

from __future__ import annotations

import ast
import gzip
import math
import os
import shutil
import tempfile
import weakref
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import batched, chain
from pathlib import Path
from typing import Any, Literal, NamedTuple, overload

from .consensus import DEFAULTS, EPSILON, FALLBACK, Defaults, Placement, decide, is_formal, rule_for, tidy, votes_of  # noqa: F401
from .diff import Change
from .links import link_bases, link_key, match_link
from .store import GENOME, GTDB_RANKS, MATCHES, MAX_QUERY, Link, LinkSource, Rec, Rows, Store

MATCH_BATCH = 20_000  # accessions whose links are fetched at a time when translating

#: How ``translate`` weighs the genomes below a node.
WEIGHTS = ("leaf", "genome")

COLUMNS = ("id", "parent", "rank", "name", "lineage", "name_lineage", "rank_lineage", "lineage_string", "leaves", "children")

type Id = str | int | Taxon
type Ids = Id | Iterable[Id]
type Sources = str | Sequence[str] | None


class Match(NamedTuple):
    """A search hit (``details=True``): the ``taxon``, the ``name`` that matched and its class
    (``"name"`` for the node's own, else ``synonym``, ``common name``, ``unique name``, ...)."""

    taxon: Taxon
    name: str
    name_class: str


#: What :meth:`Taxonomy.status` says of an id.
STATUSES = ("current", "merged", "deleted", "not found")


class Status(NamedTuple):
    """The answer of :meth:`Taxonomy.status` for one id: the ``id`` asked, its ``status`` (one of :data:`STATUSES`) and the ``taxon``
    it stands for now (the node itself, or the one it was merged into; ``None`` for a deleted or unknown id)."""

    id: str
    status: str
    taxon: Taxon | None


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


def _call_within(call: Callable[[], Any]) -> Any:
    """Run ``call``, turning a store's ``no node '...' to search within`` ``ValueError`` into ``KeyError`` without an extra ``nodes()`` round-trip."""
    try:
        return call()
    except ValueError as error:
        msg = str(error)
        marker, suffix = "no node ", " to search within"
        if marker in msg and msg.endswith(suffix):
            try:
                bad = ast.literal_eval(msg[msg.index(marker) + len(marker) : -len(suffix)])
            except (ValueError, SyntaxError):
                raise error from None
            if isinstance(bad, str):
                raise KeyError(bad) from None
        raise


def _id(node: Id) -> str:
    if isinstance(node, bool):
        raise TypeError("node id cannot be a bool")
    return node.id if isinstance(node, Taxon) else str(node)


def _ids(nodes: Ids) -> list[str]:
    return [_id(nodes)] if isinstance(nodes, str | int | Taxon) else [_id(n) for n in nodes]


def _slots(lineage: Sequence[Rec], ranks: Sequence[str]) -> list[Rec | None]:
    """The node of each rank in a lineage (nearest to the leaf), ``None`` where there is none."""
    by_rank = {rec.rank: rec for rec in lineage}
    return [by_rank.get(rank) for rank in ranks]


def lineage_text(chain: Sequence[Rec], ranks: Sequence[str], sep: str, prefixes: bool, fill: bool = False) -> str:
    """The names of a lineage on ``ranks``, root first; with ``prefixes`` each carries the first letter of its rank (``g__``) unless it has it already.
    ``fill``: an empty rank before the last named one is ``unclassified NAME RANK``, NAME that of the nearest named rank above it (the first node
    below the root for a gap at the top); ranks after the last named one stay empty.  This is the text of TaxonKit's ``reformat -F -T`` for the
    standard ranks (see :meth:`Taxon.lineage_string` for the exception)."""
    slots = _slots(chain, ranks)
    names = [rec.name if rec else "" for rec in slots]
    if fill and len(chain) > 1:
        above = chain[1].name  # the root is left out, as TaxonKit leaves it out
        last = max((i for i, name in enumerate(names) if name), default=-1)
        for i in range(last):
            if names[i]:
                above = names[i]
            else:
                names[i] = f"unclassified {above} {ranks[i]}"
    if prefixes:
        names = [name if name.startswith(prefix := f"{rank[0]}__") else prefix + name for rank, name in zip(ranks, names, strict=True)]
    return sep.join(names)


def _closest(chain: Sequence[Rec], ranks: Sequence[str] | None, formal: bool) -> Rec | None:
    """The last node of a lineage with one of ``ranks`` (any rank when ``None``), skipping informal species when ``formal``."""
    return next((r for r in reversed(chain) if (ranks is None or r.rank in ranks) and (not formal or is_formal(r))), None)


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
    def parent_id(self) -> str | None:
        """The id of :attr:`parent` (``None`` for a root), without fetching it."""
        return self._rec.parent or None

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
        return self.taxonomy._lineage_taxa(chain, ranks)

    def lineage_string(self, ranks: Sequence[str] = GTDB_RANKS, sep: str = ";", prefixes: bool = True, fill: bool = False) -> str:
        """The names of the lineage on ``ranks``, root first: ``d__Bacteria;p__Pseudomonadota;...;s__Escherichia coli``,
        GTDB's format (a missing rank stays empty: ``g__``).  ``prefixes=False``: the bare names.
        The prefix is the first letter of the rank, and a name that has it already (GTDB's) does not get it twice.
        ``fill=True`` (off by default): a missing rank before the last named one is ``unclassified Bacteria phylum`` (the nearest named rank above, and
        the rank; the first node below the root for a gap at the top), the text of TaxonKit's ``reformat -F -T -P`` for the standard ranks (v0.20.0:
        459 of the 461 nodes of ``tests/data/real``).  Ranks after the last named one stay empty (a genus has no species).  Two differences: an empty
        rank keeps its prefix (``g__``; TaxonKit writes nothing), and a node that has no named standard rank but lies below the top of its lineage
        (the realm Riboviria, the kingdom Orthornavirae) gets nothing, where TaxonKit writes ``d__unclassified Viruses domain``.  With other
        ``ranks`` the rule is the same on that ladder: the name above is the nearest named rank *of the ladder* (TaxonKit takes it from its own
        ranks, which differ when ``ranks`` leave out some of the standard ones)."""
        return lineage_text(self._lineage(), ranks, sep, prefixes, fill)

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


def _discard(file: Path, directory: str) -> None:
    """Close a temporary taxonomy's file and remove it."""
    from .sqlite import disconnect

    disconnect(file)
    shutil.rmtree(directory, ignore_errors=True)


class Taxonomy:
    """A read-only taxonomy of any ``kind`` (``ncbi``, ``gtdb``, ``silva``, ``custom``, ...)."""

    def __init__(self, store: Store) -> None:
        self.store, self._owned = store, None  # _owned: what removes the temporary file of a built taxonomy
        self.kind, self.version = store.kind, store.version or None

    @property
    def provenance(self) -> dict[str, Any]:
        """Where the taxonomy came from (live from the store so hot-reloaded files stay current)."""
        return dict(self.store.provenance)

    @classmethod
    def build(cls, rows: Rows, kind: str = "custom", version: str | None = None, provenance: Mapping[str, Any] | None = None, *, path: str | os.PathLike[str] | None = None, fuzzy: bool | None = None) -> Taxonomy:
        """The taxonomy of ``rows``, written to a SQLite file and opened.  ``path``: the file (the taxonomy replaces ``kind:version`` in it and stays
        there, as ``omnitax build`` does).  Without it the file is temporary, in a private directory of ``$OMNITAX_TMPDIR`` (default: the system's
        temporary directory, which may be a RAM disk: NCBI's takes about 1.5 GB) that :meth:`close` removes (also when the taxonomy is garbage collected or the
        program ends).  ``fuzzy``: the fuzzy-search index (default: for a file at ``path``, not for a temporary one).  ``provenance``:
        ``{"files": [...]}`` of the tree and, under ``"link_sources"``, ``{label: {"files": [...]}}`` of each source of links."""
        from .dbwrite import write_taxonomy
        from .sqlite import SqliteStore

        directory = None if path is not None else tempfile.mkdtemp(prefix="omnitax-", dir=os.environ.get("OMNITAX_TMPDIR") or None)
        file = path if directory is None else Path(directory) / "taxonomy.sqlite"
        store = None
        try:
            entry = write_taxonomy(file, rows, kind, version, provenance, fuzzy=path is not None if fuzzy is None else fuzzy)
            store = SqliteStore(file, entry["label"])
        except BaseException:
            if directory:
                shutil.rmtree(directory, ignore_errors=True)
            raise
        taxonomy = cls(store)
        if directory:  # the file lives as long as the store: the taxonomy, its taxa, and the streams of rows() that go on after it
            taxonomy._owned = weakref.finalize(store, _discard, Path(file), directory)
        return taxonomy

    @property
    def link_sources(self) -> Mapping[str, LinkSource]:
        """The sources of the links, by label, in the order they were built: ``LinkSource(kind, links, provenance)``, the
        provenance being the files the links came from (the assembly summaries, GTDB's metadata)."""
        return self.store.link_sources

    def _whole_provenance(self) -> dict[str, Any]:
        return {**self.provenance, "link_sources": {label: dict(g.provenance) for label, g in self.link_sources.items()}}

    def apply(
        self,
        overlay: str | os.PathLike[str] | Any | Sequence[str | os.PathLike[str] | Any] = (),
        *,
        nodes: Iterable[Mapping[str, Any]] = (),
        links: Iterable[Mapping[str, Any]] = (),
        remove: Ids = (),
        uninformative: Ids = (),
    ) -> Taxonomy:
        """The taxonomy with an overlay applied (one rebuild): ``overlay`` is an overlay SQLite file, a JSON overlay file or an
        :class:`~omnitax.overlay.Overlay` (or several in turn); ``nodes``, ``links``, ``remove`` and ``uninformative`` are the same rows as Python data
        (``"parent": None`` makes a root), applied last, so that a script batches its edits.  An overlay says how nodes should be (a
        new id adds, an existing one changes), so it applies again to a newer version of the taxonomy; everything wrong with it is an
        :class:`omnitax.overlay.OverlayError` before anything is built.  The files are recorded in the provenance (``"role": "overlay"``).  See
        :mod:`omnitax.overlay` and the guide *Adding your own taxa*."""
        from .overlay import Overlay, apply_all, apply_overlay, from_data

        kinds = {label: source.kind for label, source in self.link_sources.items()}
        items = [overlay] if isinstance(overlay, str | os.PathLike | Overlay) else list(overlay)
        rows, entries = apply_all(self.store.rows(), items, kinds)
        if nodes or links or remove or uninformative:
            data = from_data(nodes, links, _ids(remove), _ids(uninformative))
            rows = apply_overlay(rows, data, kinds)
        whole = self._whole_provenance()
        return self._derive(rows, {**whole, "files": [*whole.get("files", ()), *entries]})

    def close(self) -> None:
        """Release the file or connection behind the store (a temporary file is removed)."""
        self.store.close()
        if self._owned:
            self._owned()

    def __enter__(self) -> Taxonomy:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Taxonomy({self.kind}:{self.version})" if self.version else f"Taxonomy({self.kind})"

    def _taxon(self, rec: Rec) -> Taxon:
        return Taxon(self, rec)

    def _lineage_taxa(self, chain: Sequence[Rec], ranks: Sequence[str] | None) -> list[Taxon] | list[Taxon | None]:
        recs = chain if ranks is None else _slots(chain, ranks)
        return [self._taxon(r) if r else None for r in recs]  # type: ignore[return-value]

    def _derive(self, rows: Rows, provenance: Mapping[str, Any] | None = None) -> Taxonomy:
        return Taxonomy.build(rows, self.kind, self.version, provenance or self._whole_provenance())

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
        return isinstance(id, str | int | Taxon) and not isinstance(id, bool) and (not isinstance(id, Taxon) or id.taxonomy is self) and self.get(id) is not None

    def get(self, id: Id) -> Taxon | None:
        return self.many([id])[0]

    def many(self, ids: Iterable[Id]) -> list[Taxon | None]:
        """One batched lookup; ``None`` where an id is unknown or deleted."""
        keys = [_id(i) for i in ids]
        found = self.store.nodes(keys)
        return [self._taxon(found[k]) if k in found else None for k in keys]

    def lineages(self, ids: Iterable[Id], ranks: Sequence[str] | None = None) -> list[list[Taxon] | list[Taxon | None] | None]:
        """Lineages for ``ids`` in one batch, root first (with ``ranks``, one slot per rank, ``None`` where missing); ``None`` where an id is unknown or deleted."""
        keys = [_id(i) for i in ids]
        found = self.store.ancestors(list(dict.fromkeys(keys)))
        return [self._lineage_taxa(found[k], ranks) if k in found else None for k in keys]

    def roots(self) -> list[Taxon]:
        """The roots: nodes without a parent.  A taxonomy with one top node has one (NCBI's ``1``, OTT's ``life``); GTDB, SILVA and Greengenes
        get a root of their own above several top nodes.  More than one root means a parent that is no node (logged at the build)."""
        return [self._taxon(r) for r in self.store.roots()]

    def names_of(self, ids: Iterable[Id]) -> list[list[tuple[str, str]] | None]:
        """``(name, class)`` lists for ``ids`` in one batch; ``None`` where an id is unknown or deleted."""
        keys = [_id(i) for i in ids]
        found = self.store.names(list(dict.fromkeys(keys)))
        return [list(found[k]) if k in found else None for k in keys]

    def status(self, ids: Iterable[Id]) -> list[Status]:
        """What each id is, in one batch (two requests at most): ``current`` (a node), ``merged`` (an old id; its ``taxon`` is the node it
        leads to), ``deleted`` (an id the taxonomy lists as deleted, or as merged into something that is gone) or ``not found``.
        A node wins over an alias of the same id, as in :meth:`many` (NCBI reuses ids: see :func:`omnitax.diff`)."""
        keys = [_id(i) for i in ids]
        found = self.store.nodes(keys)
        gone = self.store.aliases([k for k in keys if k not in found]) if len(found) < len(set(keys)) else {}
        return [
            Status(k, "current" if found[k].id == k else "merged", self._taxon(found[k])) if k in found
            else Status(k, "deleted" if k in gone else "not found", None)
            for k in keys
        ]

    def diff(self, new: Taxonomy) -> Iterator[Change]:
        """What changed from this version to ``new`` (another version of the taxonomy), streamed: new, deleted, merged and reused ids, renamed nodes, rank
        and parent changes, as :class:`omnitax.diff.Change` (see :mod:`omnitax.diff` for the exact meaning of each)."""
        from .diff import diff

        return diff(self, new)

    def _raw_within(self, within: Ids | None) -> list[str] | None:
        if within is None:
            return None
        items = [within] if isinstance(within, str | int | Taxon) else list(within)
        if not items:
            return None
        keys: list[str] = []
        for x in items:
            if isinstance(x, Taxon) and x.taxonomy is not self:
                raise ValueError(f"{x!r} belongs to {x.taxonomy!r}, not {self!r}")
            keys.append(_id(x))
        return list(dict.fromkeys(keys))

    def _within_ids(self, within: Ids | None) -> list[str] | None:
        unique = self._raw_within(within)
        if unique is None:
            return None
        non_empty = [k for k in unique if k]
        found = self.store.nodes(non_empty) if non_empty else {}
        if bad := [k for k in unique if k not in found]:
            raise KeyError(bad[0])
        return list(dict.fromkeys(found[k].id for k in unique))

    @overload
    def search(self, text: str, rank: str | None = None, match: str = "prefix", limit: int = 10, classes: Sequence[str] | None = None, within: Ids | None = None, details: Literal[False] = False) -> list[Taxon]: ...
    @overload
    def search(self, text: str, rank: str | None = None, match: str = "prefix", limit: int = 10, classes: Sequence[str] | None = None, within: Ids | None = None, *, details: Literal[True]) -> list[Match]: ...
    def search(self, text, rank=None, match="prefix", limit=10, classes=None, within=None, details=False):
        """Nodes by name, for autocomplete: each once, best first, as taxa (``details=True``: as
        :class:`Match`, with the name that matched and its class).  ``rank`` keeps one rank and ``classes``
        the name classes to look in (a class, or classes); both must be there in the taxonomy (:attr:`ranks`,
        :attr:`name_classes`).  Without ``classes``, an exact match looks in all classes and the others in
        all but ``authority`` (NCBI's "Name Author, 1870": noise for autocomplete); asked for, they are found by an exact match and by the start of the name, not by a word inside it or a substring.  ``within`` (an id, taxon or iterable of them;
        ``KeyError`` when unknown) keeps the nodes at or below them.  Searching several taxonomies at once is not supported.

        ``text`` is compared as ``omnitax.names.normalize`` makes it: case, diacritics and the whitespace
        kind do not matter, ``_`` ``-`` and brackets are blanks, quotes and apostrophes are dropped
        (``baker's yeast``), ``×`` is ``x``.  Empty text finds nothing; a space at the end ends the last
        word (``escherichia `` finds what follows it).  At most 200 characters.

        What matches, by ``match``, each mode finding what the one before finds first:

        * ``"exact"``: names equal to ``text``, of any class (also authorities);
        * ``"prefix"`` (default): then names that start with it (first those where it ends at a word
          boundary: ``homo`` finds *Homo sapiens* before *Homola*), then names with a word that starts with it
          (``sapiens`` finds *Homo sapiens*), then abbreviated binomials (``e. coli`` finds *Escherichia
          coli*, ``e``, ``e.`` or nothing after the initial);
        * ``"substring"``: then names that contain it (needs a word of three letters or more that is not only digits, and the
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
        classes = [classes] if isinstance(classes, str) else list(classes or ()) or None  # no classes is no filter
        for what, given, known in (("rank", [rank] if rank is not None else [], self.ranks), ("name class", classes or [], self.name_classes)):
            if bad := [g for g in given if g not in known]:
                raise ValueError(f"no {what} {', '.join(map(repr, bad))} in {self!r} (there are: {', '.join(known)})")
        scope = self._raw_within(within)
        hits = _call_within(lambda: self.store.search(text, rank, match, limit, classes, scope))
        return [Match(self._taxon(h.rec), h.name, h.name_class) for h in hits] if details else [self._taxon(h.rec) for h in hits]

    def _lookup_scoped(self, names: Iterable[str], scope: Sequence[str] | None) -> dict[str, list[Taxon]]:
        names = list(dict.fromkeys(names))
        found = _call_within(lambda: self.store.by_name(names, scope))
        return {name: [self._taxon(h.rec) for h in hits] for name, hits in found.items()}

    def lookup(self, names: Iterable[str], *, within: Ids | None = None) -> dict[str, list[Taxon]]:
        """The nodes each name names exactly (as ``search(match="exact")``: any class, case and the like do not matter),
        best first, for many names in one batch; ``within`` (an id, taxon or iterable of them; ``KeyError`` when unknown)
        keeps the nodes at or below them; a name that names nothing is left out, one that names several nodes
        (homonyms: ``Morus``) has them all."""
        return self._lookup_scoped(names, self._raw_within(within))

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
        """The ids of the nodes whose members say nothing (NCBI: unclassified, other, environmental samples): the loader's ``meta["uninformative"]``, which an
        overlay can extend (``uninformative``); empty when the taxonomy declares none.  For ``exclude=`` of :meth:`consensus` and :meth:`translate`."""
        return tuple(self.meta.get("uninformative", ()))  # type: ignore[call-overload]

    # -- links ----------------------------------------------------------------

    @property
    def link_kinds(self) -> tuple[str, ...]:
        """The kinds of keys this taxonomy has links for: those of its link sources, in the order they were built, and its own kind
        last (every taxonomy implicitly carries ``<kind>:<id>`` for its nodes, merged ids reaching their current node)."""
        return (*dict.fromkeys(s.kind for s in self.store.link_sources.values() if s.kind != self.kind), self.kind)

    def precedence(self, sources: Sources, kind: str | None = None) -> list[str]:
        """The link sources to use, best first: the labels asked for, or all in the order they were built; of one ``kind`` if given."""
        known = list(self.store.link_sources)
        wanted = known if sources is None else [sources] if isinstance(sources, str) else list(sources)
        if bad := [s for s in wanted if s not in known]:
            raise ValueError(f"no link source {', '.join(bad)} in {self!r} (there is: {', '.join(known) or 'none'})")
        return [s for s in wanted if kind is None or self.store.link_sources[s].kind == kind]

    def _match(self, kind: str, keys: Iterable[str], gca_gcf: bool, sources: list[str], first: bool, attrs: bool = True) -> dict[str, list[Link]]:
        """The links each key stands for (:func:`~omnitax.links.match_link`); unknown ones are left out."""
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
            for chunk in batched([k for k, (r, _) in best[kind].items() if r > 0], MATCH_BATCH):
                for links in self.store.links(kind, link_bases(kind, chunk), attrs=False).values():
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
        (``"ncbi"``: ``562``).  Each kind has its own matching rule (:func:`omnitax.links.match_link`): a genome accession finds the genome stored under it;
        failing that (``RS_``/``GB_`` prefixes and upper or lower case do not matter) the one stored version of its number if there is exactly one
        (``GCF_000005845.2`` finds ``GCF_000005845.1``, ``GCF_000005845`` finds the only version; ``gca_gcf``: ``GCA_`` and ``GCF_`` of one number
        are one genome, otherwise they are two); a sequence accession finds the sequence stored under that key; failing that the one stored region of its accession (an accession
        without a region stands for its regions, and a region finds the only other region stored, as a version finds a genome's: ``AB000278.9.9`` finds
        ``AB000278.1.100``), ambiguous if there are several; any other key must be the same.  The kind of this taxonomy itself needs no stored links: its ids are its keys (``ncbi.links(["12"], "ncbi")``
        finds the node 562 that 12 was merged into; the ``source`` is :data:`IMPLICIT`).

        ``sources``: the link sources to look in (a label, or labels best first, for the first that has the key); ``None``: all of the kind, which
        must then agree on the node.

        The answer holds a :class:`Linked` for each key that finds one link, the list of the candidate links (:class:`~omnitax.store.Link`, with
        their sources) for each one that is ambiguous (several versions or regions, sources that disagree) and nothing for the unknown."""
        if kind == self.kind:
            if sources is not None or gca_gcf:
                raise ValueError(f"the links of this taxonomy's own kind ({kind}) are its ids: there are no sources, and no GCA_/GCF_ to join")
            keys = list(keys)  # (twice read)
            found = self._own_nodes(link_key(kind, k) for k in keys)
            taxa = dict(zip(found, self.many(list(found.values())), strict=True))
            return {k: Linked(link_key(kind, k), taxa[link_key(kind, k)], None, IMPLICIT, kind) for k in keys if link_key(kind, k) in found}
        matches = self._match(kind, keys, gca_gcf, self.precedence(sources, kind), first=sources is not None)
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

    def _shared_kinds(self, other: Taxonomy, via: str | Sequence[str] | None) -> list[str]:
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
        """What :meth:`translate` to ``other`` uses unless told otherwise: ``threshold``, ``min_informative``, ``ranks`` and ``exclude_uninformative``
        (:class:`~omnitax.consensus.Defaults`) and ``cap``.  GTDB → NCBI and one GTDB release into another were measured, and their entries are the measured
        configurations; every other conversion, like :meth:`consensus`, uses :data:`FALLBACK`: threshold 0.9, plain voting, no ranks, nothing
        excluded, no cap."""
        return DEFAULTS.get((self.kind, other.kind), FALLBACK)

    def lca(self, nodes: Ids) -> Taxon | None:
        """The lowest common ancestor of ``nodes`` (ids, or ``{id: weight}``; a weight of 0 is no vote); ``None`` when they have none."""
        return self.consensus(nodes, threshold=1.0, min_informative=False)

    @overload
    def consensus(self, nodes: Mapping[Id, float] | Ids, threshold: float | None = None, *, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[False] = False) -> Taxon | None: ...
    @overload
    def consensus(self, nodes: Mapping[Id, float] | Ids, threshold: float | None = None, *, top: float | None = None, exclude: Ids = (), ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[True]) -> Placement: ...
    def consensus(self, nodes, threshold=None, *, top=None, exclude=(), ranks=None, formal=False, min_informative=None, details=False):
        """The node that best summarizes ``nodes`` (ids, or ``{id: weight}``; weights are not negative, a weight of 0 is no vote, and no weight
        at all gives ``None``).

        ``threshold=t`` (default 0.9, above 0 and at most 1): the deepest node that strictly more than ``t`` of the
        weight has as ancestor-or-self (``1.0``: the strict LCA).  ``top=p`` (above 0, at most 1): the most common
        nodes until they cover ``p`` of the weight, then their LCA.  Giving both is an error.
        Ties are broken the same way everywhere: the deeper node wins, then the heavier, then the smaller id (``top=``: the heavier vote first, then the deeper, then the smaller id).
        Nodes in or below ``exclude`` and unknown ids do not vote.  ``ranks``/``formal`` lift the
        answer to :meth:`Taxon.closest`, which is ``None`` when nothing at or above the result has
        one of the ``ranks``: the signal to try a larger clade.  ``details=True`` returns a
        :class:`Placement` (the taxon, its support, the weight that counted, the weight that abstained or had no node of the ``ranks``, and the votes) instead of the taxon.

        **Plain voting is the default**: every vote counts for or against every node.  ``min_informative=f`` (0 to 1) lets votes **abstain**
        instead (``False`` or ``None``: off; it cannot be combined with ``top=``, which has no abstention; it is *not* measured for ``consensus``,
        only for GTDB → NCBI in :meth:`translate`).  A vote on an informal
        species (``specified_species`` false: "Xanthomonadaceae bacterium") is first lifted to its nearest formal ancestor, and with ``ranks`` every
        vote is lifted to its nearest ancestor of one of them (NCBI files informal species under "unclassified X" nodes, which are no taxa; a vote
        with no node of those ranks says nothing and is the ``unplaced`` weight of the :class:`Placement`); then, when a
        node is judged, the votes on its proper ancestors abstain: they say nothing against it, since they say nothing below
        their own node (votes in other branches still count against).  So 99 genomes only known as the family and one as the genus
        *Arenimonas* would give the genus.  The guard: the weight that did not abstain at a node must be at least ``f`` of all
        the weight, so that the one genome cannot decide alone (``f=0`` has no guard; the 99 and 1 above need ``f`` of at most
        0.01 to give the genus).  A :class:`Placement` has the ``support`` and the informative ``total`` of the answer, the ``abstained`` and the ``unplaced`` weight.
        """
        threshold, min_informative = rule_for(FALLBACK, threshold, top, min_informative)
        weights: Counter[str] = Counter()
        for k, w in nodes.items() if isinstance(nodes, Mapping) else ((i, 1) for i in _ids(nodes)):
            if not 0 <= w < math.inf:  # also nan
                raise ValueError(f"weights are finite numbers from 0 up: {k!r} has {w!r}")
            weights[_id(k)] += w  # one id given in two spellings (562 and "562") votes with both
        ranks = (tuple(ranks) or None) if ranks is not None else None  # no ranks is no ladder
        lineages = self.store.ancestors(list(weights), attrs=formal or details or min_informative is not None)  # only ids vote; attrs tell the informal species (and fill the taxa of a Placement)
        skip = {r.id for r in self.store.nodes(_ids(exclude)).values()}
        votes, unplaced = votes_of(lineages, weights, skip, min_informative is not None, ranks)
        found = decide(votes, threshold, top, min_informative)
        taxon = self._answer(found, votes, ranks, formal)
        return self._placement(taxon, votes, found, min_informative is not None, unplaced) if details else taxon

    def _answer(self, found: str | None, votes: Sequence[tuple[list[Rec], float]], ranks: Sequence[str] | None, formal: bool) -> Taxon | None:
        """The node ``found`` (on the lineage of some vote), lifted to its closest of ``ranks``."""
        if found is None:
            return None
        chain = next(c for c, _ in votes if any(r.id == found for r in c))  # the lineage of any vote below it holds it and its ancestors
        chain = chain[: next(i for i, r in enumerate(chain) if r.id == found) + 1]
        rec = _closest(chain, ranks, formal) if ranks is not None or formal else chain[-1]
        return self.get(rec.id) if rec else None  # fetched again: the lineage may have come without attrs

    def _placement(self, taxon: Taxon | None, votes: Sequence[tuple[list[Rec], float]], found: str | None, abstain: bool = False, unplaced: float = 0.0) -> Placement:
        """The evidence of an answer; the lineages of the votes came with their attributes (``details``), so no fetch.  The
        weights are sums of fractions: rounded to 12 significant digits, which is far above their float noise."""
        support = sum(w for chain, w in votes if taxon and any(r.id == taxon.id for r in chain))
        above: set[str] = set()  # the proper ancestors of the taxon: votes that end there abstain
        if abstain and taxon:
            chain = next(c for c, _ in votes if any(r.id == taxon.id for r in c))
            above = {r.id for r in chain[: next(i for i, r in enumerate(chain) if r.id == taxon.id)]}
        abstained = sum(w for chain, w in votes if chain[-1].id in above)
        ordered = sorted(((self._taxon(chain[-1]), tidy(w)) for chain, w in votes), key=lambda v: (-v[1], v[0].id))
        reason = None if taxon else "no votes" if not votes and not unplaced else "no node of the ranks" if found or not votes else "below threshold"  # found: the consensus, lifted to no node of the ranks
        return Placement(taxon, tidy(support), tidy(sum(w for _, w in votes) - abstained), ordered, tidy(abstained), tidy(unplaced), reason)

    @overload
    def translate(self, node: Id, other: Taxonomy, *, weight: str = "leaf", cap: bool | Sequence[str] | None = None, gca_gcf: bool = False, via: str | Sequence[str] | None = None, sources: Sources = None, other_sources: Sources = None, threshold: float | None = None, top: float | None = None, exclude: Ids | None = None, ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[False] = False) -> Taxon | None: ...
    @overload
    def translate(self, node: Id, other: Taxonomy, *, weight: str = "leaf", cap: bool | Sequence[str] | None = None, gca_gcf: bool = False, via: str | Sequence[str] | None = None, sources: Sources = None, other_sources: Sources = None, threshold: float | None = None, top: float | None = None, exclude: Ids | None = None, ranks: Sequence[str] | None = None, formal: bool = False, min_informative: float | Literal[False] | None = None, details: Literal[True]) -> Placement: ...
    def translate(self, node, other, *, weight="leaf", cap=None, gca_gcf=False, via=None, sources=None, other_sources=None, threshold=None, top=None, exclude=None, ranks=None, formal=False, min_informative=None, details=False):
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
        translation is ``weight="genome", cap=True`` with ``top=``.  ``cap=None`` (default) is the conversion's default, ``False`` turns it off.  The rest is as in
        :meth:`consensus`; ``details=True`` returns a
        :class:`Placement` whose ``votes`` are the distribution of the keys over ``other``
        (multitax's ``translate(counts=True)``).

        **What you do not give is the default of the conversion** (:meth:`defaults_for`): ``threshold``, ``min_informative``, ``ranks``, ``exclude`` and ``cap``.
        For the measured GTDB → NCBI that is 0.9, 0.3, :data:`GTDB_RANKS`, ``other.uninformative`` and ``cap=True``, the configuration of the experiment; for one GTDB release
        into another 0.8, plain voting, no ranks, nothing excluded and ``cap=True``;
        for every other pair 0.9, plain voting, no ranks, nothing excluded and no cap.  Turn a default off with ``min_informative=False``, ``ranks=()``,
        ``exclude=()`` and ``cap=False``.  ``top=`` replaces the threshold and has no abstention (so it cannot be combined with ``min_informative=``), the ranks and
        the exclusion still apply.
        """
        if weight not in WEIGHTS:
            raise ValueError(f"weight is one of {', '.join(WEIGHTS)}")
        defaults = self.defaults_for(other)
        threshold, min_informative = rule_for(defaults, threshold, top, min_informative)
        ranks = defaults.ranks if ranks is None else (tuple(ranks) or None)  # () turns the ladder off
        if cap is None:
            cap = defaults.cap  # False turns it off
        if exclude is None:
            exclude = other.uninformative if defaults.exclude_uninformative else ()
        source = self[node]
        pairs = self._voters(other, source.id, self._shared_kinds(other, via), gca_gcf, sources, other_sources)  # (node of other, node of this holding the key), one per key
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
        votes, unplaced = votes_of(lineages, counts, skip, min_informative is not None, ranks)
        found = decide(votes, threshold, top, min_informative)
        taxon = other._answer(found, votes, ranks, formal)
        if taxon and cap:
            taxon = self._capped(source, taxon, GTDB_RANKS if cap is True else tuple(cap))
        return other._placement(taxon, votes, found, min_informative is not None, unplaced) if details else taxon

    def _voters(self, other: Taxonomy, id: str, kinds: Sequence[str], gca_gcf: bool, sources: Sources, other_sources: Sources) -> list[tuple[str, str]]:
        """``(node of other, node of this)`` for each key below ``id`` of the ``kinds`` that finds exactly one node of ``other``."""
        pairs: list[tuple[str, str]] = []
        for kind, keys in self._links_under(id, kinds, self.precedence(sources)).items():
            if kind == other.kind:  # the ids of ``other`` are the keys
                found = other._own_nodes(keys)
            else:
                found = {k: m[0].node for k, m in other._matches(kind, keys, gca_gcf, other.precedence(other_sources, kind), first=True) if len(m) == 1}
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
        by the ``omnitax`` logger.  A taxonomy that was built into a temporary file (it holds it alone) goes to a new ``path`` by copying the file (and
        adding the fuzzy index to the copy if it has none), which is much faster than a rebuild."""
        from .dbwrite import write_taxonomy

        if self._owned and hasattr(self.store, "copy_to") and (fuzzy or not self.store.fuzzy) and not Path(path).exists():  # type: ignore[attr-defined]
            try:
                return self.store.copy_to(path, fuzzy)  # type: ignore[attr-defined]
            except FileExistsError:  # another build made the file in the meantime: write into it
                pass
        write_taxonomy(path, self.store.rows(), self.kind, self.version, self._whole_provenance(), fuzzy=fuzzy)

    def write_taxdump(
        self,
        directory: str,
        *,
        ids: str = "auto",
        genome_nodes: bool | None = None,
        kind: str = GENOME,
        sources: Sources = None,
        rank_names: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Write the taxonomy as an NCBI-style taxdump (``nodes.dmp``, ``names.dmp``, ``merged.dmp``, ``delnodes.dmp``, and ``taxid.map``: the
        keys of links of this ``kind``, of ``sources``, and their taxids) that Kraken2, KMCP, ganon or TaxonKit read; returns the counts.

        ``ids="auto"``: ids that are all numbers (NCBI) stay, others are made as TaxonKit's ``create-taxdump`` makes them, so that
        they are those of the gtdb-taxdump releases (the xxHash64 of the rank and the lower-cased name, 31 bits, the root 1; a collision moves
        to the next number).  ``"keep"`` and ``"hash"`` force one.  ``genome_nodes``: the genomes (links of kind ``genome``) become ``no rank``
        nodes under their species, named by their assembly number, and the map gives their taxids (default: for a GTDB taxonomy).  ``rank_names``:
        the rank names to write (hashed ids: ``domain`` is ``superkingdom``, as TaxonKit writes it; NCBI's own ids keep ``domain``).  Aliases
        become ``merged.dmp`` and ``delnodes.dmp`` when their ids are numbers.  See :mod:`omnitax.taxdump`."""
        from .taxdump import write_taxdump

        return write_taxdump(self, directory, ids=ids, genome_nodes=genome_nodes, kind=kind, sources=sources, rank_names=rank_names)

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
        fill: bool = False,
    ) -> None:
        """One line per node (``.gz`` paths are compressed).  ``columns``: id, parent, rank,
        name, lineage, name_lineage, rank_lineage (ids, names or ranks from the root down;
        with ``ranks``, one slot per rank and only nodes of those ranks are written),
        lineage_string (:meth:`Taxon.lineage_string`, on ``ranks`` or the standard ones; ``fill`` as there),
        leaves, children (ids)."""
        if bad := [c for c in columns if c not in COLUMNS]:
            raise ValueError(f"unknown columns {bad}; choose from {COLUMNS}")
        join = sep_multi.join
        kids: dict[str, list[str]] = defaultdict(list)
        if "children" in columns or "leaves" in columns:
            for rec in self.store.rows().nodes:
                if rec.parent:
                    kids[rec.parent].append(rec.id)

        def leaves(id: str) -> list[str]:  # nothing is kept: the lists of all the nodes together are far bigger than the taxonomy
            found, todo = [], [id]
            while todo:
                node = todo.pop()
                if node in kids:
                    todo.extend(reversed(kids[node]))
                else:
                    found.append(node)
            return found

        fields: dict[str, Callable[[Rec, list[Rec], list[Rec | None]], str]] = {
            "id": lambda r, lineage, line: r.id,
            "parent": lambda r, lineage, line: r.parent or "",
            "rank": lambda r, lineage, line: r.rank,
            "name": lambda r, lineage, line: r.name,
            "lineage": lambda r, lineage, line: join(x.id if x else "" for x in line),
            "name_lineage": lambda r, lineage, line: join(x.name if x else "" for x in line),
            "rank_lineage": lambda r, lineage, line: join(x.rank if x else "" for x in line),
            "lineage_string": lambda r, lineage, line: lineage_text(lineage, ranks or GTDB_RANKS, ";", True, fill),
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
