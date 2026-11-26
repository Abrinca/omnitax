"""``Taxonomy`` and ``Taxon``: every question about a taxonomy, written once against a ``Store``.

Nothing here knows whether the nodes sit in a dict, a SQLite file or behind a
server; it only calls the batched primitives of :class:`~omnitax.store.Store`.
Taxonomies are read-only: ``subset``, ``prune``, ``add``, ``remove`` and
``with_genomes`` return new in-memory taxonomies.
"""

from __future__ import annotations

import gzip
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import batched, chain
from typing import Any, NamedTuple

from .memory import MemoryStore
from .store import NO_ATTRS, GenomeRow, Rec, Rows, Store, genome_key

STANDARD_RANKS = ("domain", "phylum", "class", "order", "family", "genus", "species")

#: Ids that carry no taxonomic information and should not vote in a consensus.
UNINFORMATIVE = {"ncbi": ("12908", "28384", "48479")}  # unclassified, other, environmental samples

#: Share of the weight a consensus node must exceed unless told otherwise: the elbow of precision
#: against resolution in benchmarks/README.md.
DEFAULT_THRESHOLD = 0.9

#: Relative slack of weight comparisons, so that sums of fractional weights (1/3 + 1/3 + 1/3) do not
#: turn an exact tie into a coin toss.
EPSILON = 1e-9

#: How ``search`` compares: each mode finds what the one before finds, then more.
MATCHES = ("exact", "prefix", "substring", "fuzzy")

COLUMNS = ("id", "parent", "rank", "name", "lineage", "name_lineage", "rank_lineage", "leaves", "children")

type Ids = str | int | Taxon | Iterable[str | int | Taxon]


class Placement(NamedTuple):
    """A consensus with its evidence (``details=True``): the ``taxon`` (or ``None``), the weight
    ``support`` of the votes at or below it, the ``total`` voting weight, and every vote as
    ``(taxon, weight)``, heaviest first."""

    taxon: Taxon | None
    support: float
    total: float
    votes: list[tuple[Taxon, float]]

    @property
    def share(self) -> float:
        return self.support / self.total if self.total else 0.0


class Genome(NamedTuple):
    """What a taxonomy knows of a genome: its ``taxon`` and (when recorded) its ``organism`` name."""

    taxon: Taxon
    organism: str | None


def _id(node: Any) -> str:
    return node.id if isinstance(node, Taxon) else str(node)


def _ids(nodes: Any) -> list[str]:
    return [_id(nodes)] if isinstance(nodes, (str, int, Taxon)) else [_id(n) for n in nodes]


def _slots(lineage: Sequence[Rec], ranks: Sequence[str]) -> list[Rec | None]:
    """The node of each rank in a lineage (nearest to the leaf), ``None`` where there is none."""
    by_rank = {rec.rank: rec for rec in lineage}
    return [by_rank.get(rank) for rank in ranks]


def _formal(rec: Rec) -> bool:
    """Informal species ("Escherichia sp. X") are marked ``specified_species`` false by NCBI."""
    return not (rec.rank == "species" and rec.attrs.get("specified_species") == 0)


def _closest(chain: Sequence[Rec], ranks: Sequence[str] | None, formal: bool) -> Rec | None:
    """The last node of a lineage with one of ``ranks`` (any rank when ``None``), skipping informal species when ``formal``."""
    return next((r for r in reversed(chain) if (ranks is None or r.rank in ranks) and (not formal or _formal(r))), None)


class Taxon:
    """A node, bound to its taxonomy.  Immutable; equal when taxonomy and id are."""

    __slots__ = ("taxonomy", "_rec")

    def __init__(self, taxonomy: Taxonomy, rec: Rec) -> None:
        self.taxonomy = taxonomy
        self._rec = rec

    id = property(lambda self: self._rec.id)
    name = property(lambda self: self._rec.name)
    rank = property(lambda self: self._rec.rank)
    attrs = property(lambda self: self._rec.attrs)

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

    def lineage(self, ranks: Sequence[str] | None = None, root: Any = None) -> list[Taxon] | list[Taxon | None]:
        """Root to this node; with ``ranks``, one slot per rank (``None`` where missing).  ``root``
        (an id or taxon) starts the lineage at that ancestor instead; it is empty (all slots
        ``None``) when ``root`` is not an ancestor of this node."""
        chain = self._lineage()
        if root is not None:
            start = next((i for i, r in enumerate(chain) if r.id == _id(root)), None)
            chain = chain[start:] if start is not None else []
        recs = chain if ranks is None else _slots(chain, ranks)
        return [self.taxonomy._taxon(r) if r else None for r in recs]  # type: ignore[return-value]

    def at(self, rank: str) -> Taxon | None:
        """This node or its ancestor of ``rank``."""
        return self.lineage([rank])[0]

    def closest(self, ranks: Sequence[str] | None = None, formal: bool = False) -> Taxon | None:
        """The nearest node, this one included, of one of ``ranks`` (any rank when ``None``);
        ``formal`` skips informally named species."""
        rec = _closest(self._lineage(), ranks, formal)
        return self.taxonomy._taxon(rec) if rec else None

    def descendants(self) -> list[Taxon]:
        return [self.taxonomy._taxon(r) for r, _ in self.taxonomy._descend([self._rec]) if r.id != self.id]

    def leaves(self) -> list[Taxon]:
        """The leaves below; this node itself when it has no children."""
        return [self.taxonomy._taxon(r) for r, leaf in self.taxonomy._descend([self._rec]) if leaf]


class Taxonomy:
    """A read-only taxonomy of any ``kind`` (``ncbi``, ``gtdb``, ``silva``, ``custom``, ...)."""

    def __init__(
        self, store: Store, kind: str = "custom", version: str | None = None, sources: Sequence[str] = ()
    ) -> None:
        self.store, self.kind, self.version, self.sources = store, kind, version, tuple(sources)

    @classmethod
    def from_rows(cls, rows: Rows, kind: str = "custom", version: str | None = None, sources=()) -> Taxonomy:
        return cls(MemoryStore(rows), kind, version, sources)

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
        return Taxonomy.from_rows(rows, self.kind, self.version, self.sources)

    def _descend(self, recs: Sequence[Rec]) -> Iterator[tuple[Rec, bool]]:
        """``recs`` and everything below them, level by level, with whether each is a leaf."""
        level = list(recs)
        while level:
            kids = self.store.children([r.id for r in level])
            for rec in level:
                yield rec, rec.id not in kids
            level = [child for r in level for child in kids.get(r.id, ())]

    # -- lookup -------------------------------------------------------------

    def __getitem__(self, id: str | int | Taxon) -> Taxon:
        if (taxon := self.get(id)) is None:
            raise KeyError(_id(id))
        return taxon

    def __contains__(self, id: object) -> bool:
        return self.get(id) is not None  # type: ignore[arg-type]

    def get(self, id: str | int | Taxon) -> Taxon | None:
        return self.many([id])[0]

    def many(self, ids: Iterable[str | int | Taxon]) -> list[Taxon | None]:
        """One batched lookup; ``None`` where an id is unknown or deleted."""
        keys = [_id(i) for i in ids]
        found = self.store.nodes(keys)
        return [self._taxon(found[k]) if k in found else None for k in keys]

    def search(self, text: str, rank: str | None = None, match: str = "prefix", limit: int = 10) -> list[Taxon]:
        """Nodes with a name or synonym (any case) equal to ``text``, then, by ``match``:
        ``"exact"`` nothing more; ``"prefix"`` (default) names that start with it;
        ``"substring"`` names that contain it; ``"fuzzy"`` names that resemble it (typos).  Each
        node once, best match first."""
        if match not in MATCHES:
            raise ValueError(f"match is one of {', '.join(MATCHES)}")
        return [self._taxon(r) for r in self.store.search(text, rank, match, limit)]

    def of_rank(self, rank: str) -> Iterator[Taxon]:
        """Every node of ``rank``, streamed."""
        return (self._taxon(r) for r in self.store.of_rank(rank))

    @property
    def meta(self) -> Mapping[str, object]:
        """Tables about the whole taxonomy.  NCBI: ``divisions`` (``{"0": {"code": "BCT", "name":
        "Bacteria"}}``) and ``genetic_codes`` (``{"11": {"name": ..., "amino_acids": ..., "starts": ...}}``);
        the ids are those in a node's attrs (``division``, ``genetic_code``, ...), as strings."""
        return self.store.meta()

    def genome(self, accession: str) -> Taxon | None:
        """The node of a genome, by any accession: ``GCF_000005845.2``, ``GCA_000005845`` and
        ``RS_GCF_000005845.1`` are one genome (see :func:`omnitax.store.genome_key`)."""
        node = self.store.genomes([genome_key(accession)]).get(genome_key(accession))
        return self.get(node) if node else None

    def genomes(self, accessions: Iterable[str]) -> dict[str, Genome]:
        """Several genomes at once, keyed by the accession as given: their taxon and organism
        name.  Unknown accessions are left out."""
        accessions = list(accessions)
        keys = [genome_key(a) for a in accessions]
        nodes, organisms = self.store.genomes(keys), self.store.organisms(keys)
        taxa = dict(zip(nodes.values(), self.many(nodes.values())))
        return {a: Genome(taxa[nodes[k]], organisms.get(k)) for a, k in zip(accessions, keys) if k in nodes and taxa[nodes[k]]}

    @property
    def uninformative(self) -> tuple[str, ...]:
        return UNINFORMATIVE.get(self.kind, ())

    # -- consensus ----------------------------------------------------------

    def lca(self, nodes: Ids) -> Taxon | None:
        return self.consensus(_ids(nodes), threshold=1.0)

    def consensus(
        self,
        nodes: Mapping[Any, float] | Iterable[Any],
        threshold: float | None = None,
        *,
        top: float | None = None,
        exclude: Ids = (),
        ranks: Sequence[str] | None = None,
        formal: bool = False,
        details: bool = False,
    ) -> Taxon | Placement | None:
        """The node that best summarizes ``nodes`` (ids, or ``{id: weight}``).

        ``threshold=t`` (default 0.9): the deepest node that strictly more than ``t`` of the
        weight has as ancestor-or-self (``1.0``: the strict LCA).  ``top=p``: the most common
        nodes (ties: the deeper, then the smaller id) until they cover ``p`` of the weight, then
        their LCA.  Giving both is an error.  Nodes in or below ``exclude`` and unknown ids do
        not vote.  ``ranks``/``formal`` lift the answer to :meth:`Taxon.closest`, which is
        ``None`` when nothing at or above the result has one of the ``ranks``: the signal to
        try a larger clade.  ``details=True`` returns a :class:`Placement` (the taxon, its
        support, the voting weight and the votes) instead of the taxon.
        """
        taxon, votes = self._consensus(nodes, threshold, top, exclude, ranks, formal)
        return self._placement(taxon, votes) if details else taxon

    def _consensus(self, nodes, threshold, top, exclude, ranks, formal, finish=None, lineages=None, skip=None):
        """``(taxon, votes)``: the answer, and every vote as ``(lineage ids, weight)``.  ``finish``
        may still move the answer (translate's cap); ``lineages`` (fetched with ``attrs=formal``)
        and ``skip`` (the ids under ``exclude``) save translate a second round trip for what it
        already knows."""
        if threshold is not None and top is not None:
            raise ValueError("give threshold or top, not both")
        threshold = DEFAULT_THRESHOLD if threshold is None else threshold
        if isinstance(nodes, Mapping):
            weights: Mapping[str, float] = {_id(k): w for k, w in nodes.items()}
        else:
            weights = Counter(_ids(nodes))
        if lineages is None:
            lineages = self.store.ancestors(list(weights), attrs=formal)  # only ids vote; attrs tell the informal species
        if skip is None:
            skip = {r.id for r in self.store.nodes(_ids(exclude)).values()}
        voting: dict[str, tuple[list[str], float]] = {}  # leaf id -> lineage ids, weight
        chains: dict[str, list[Rec]] = {}
        for key, weight in weights.items():
            if key in lineages and not any(r.id in skip for r in lineages[key]):
                ids = [r.id for r in lineages[key]]
                voting[ids[-1]] = (ids, voting.get(ids[-1], (ids, 0))[1] + weight)
                chains[ids[-1]] = lineages[key]
        votes = list(voting.values())
        chosen = votes
        if top is not None:
            total, chosen, covered = sum(w for _, w in votes), [], 0.0
            for ids, weight in sorted(votes, key=lambda v: (-round(v[1], 9), -len(v[0]), v[0][-1])):
                chosen.append((ids, weight))
                covered += weight
                if covered >= top * total * (1 - EPSILON):
                    break
            threshold = 1.0
        found = self._vote(chosen, threshold)
        taxon = None
        if found:  # the lineage of any vote below it holds it and its ancestors
            chain = next(chains[ids[-1]] for ids, _ in votes if found in ids)
            chain = chain[: next(i for i, r in enumerate(chain) if r.id == found) + 1]
            rec = _closest(chain, ranks, formal) if ranks is not None or formal else chain[-1]
            taxon = self.get(rec.id) if rec else None
        if taxon and finish:
            taxon = finish(taxon)
        return taxon, votes

    def _placement(self, taxon: Taxon | None, votes: list[tuple[list[str], float]]) -> Placement:
        support = sum(w for ids, w in votes if taxon and taxon.id in ids)
        taxa = dict(zip((ids[-1] for ids, _ in votes), self.many([ids[-1] for ids, _ in votes])))
        ordered = sorted(((taxa[ids[-1]], w) for ids, w in votes), key=lambda v: (-v[1], v[0].id))
        return Placement(taxon, support, sum(w for _, w in votes), ordered)

    @staticmethod
    def _vote(votes: Sequence[tuple[list[str], float]], threshold: float) -> str | None:
        if not votes:
            return None
        if threshold >= 1.0:  # strict LCA: the longest common prefix of the lineages
            common = votes[0][0]
            for ids, _ in votes[1:]:
                size = next((i for i, (a, b) in enumerate(zip(common, ids)) if a != b), min(len(common), len(ids)))
                common = common[:size]
            return common[-1] if common else None
        total = sum(w for _, w in votes)
        counts: Counter[str] = Counter()
        for ids, weight in votes:
            for id in ids:
                counts[id] += weight
        best = max(  # deepest first, then heaviest
            ((depth, counts[id], id) for ids, _ in votes for depth, id in enumerate(ids) if counts[id] > threshold * total * (1 + EPSILON)),
            default=None,
        )
        return best[2] if best else None

    def translate(
        self,
        node: str | int | Taxon,
        other: Taxonomy,
        *,
        weight: str = "leaf",
        cap: bool = False,
        threshold: float | None = None,
        top: float | None = None,
        exclude: Ids = (),
        ranks: Sequence[str] | None = None,
        formal: bool = False,
        details: bool = False,
    ) -> Taxon | Placement | None:
        """``node`` as a node of ``other``: the consensus (see :meth:`consensus`) of the nodes of
        ``other`` that hold the genomes below ``node``.  Needs genomes in both taxonomies.

        ``weight="leaf"`` (default): every node of the subtree that holds genomes (the leaves, in
        practice) votes with total weight 1, split equally among its genomes in ``other``, so a
        heavily sequenced species does not outvote its genus (genomes under ``exclude`` do not vote and
        do not share a leaf's weight).  ``"genome"``: every genome votes 1.
        ``cap=True``: never return something finer than ``node``: both are placed on
        :data:`STANDARD_RANKS` (a node of another rank by its nearest ancestor with a standard
        one) and a finer result is lifted to its nearest ancestor of a standard rank at most
        ``node``'s.  Without a standard rank in either lineage nothing is capped.  multitax's
        translation is ``weight="genome", cap=True`` with ``top=``.  The rest is as in
        :meth:`consensus` (``threshold`` defaults to 0.9); ``details=True`` returns a
        :class:`Placement` whose ``votes`` are the distribution of the genomes over ``other``
        (multitax's ``translate(counts=True)``).
        """
        if weight not in ("leaf", "genome"):
            raise ValueError("weight is 'leaf' or 'genome'")
        source = self[node]
        mapped = other.store.genomes(list((under := self.store.genomes_under(source.id))))
        skip = {r.id for r in other.store.nodes(_ids(exclude)).values()}
        lineages = other.store.ancestors(sorted(set(mapped.values())), attrs=formal)  # one fetch, for the exclusion and the vote
        if skip:  # genomes of excluded nodes do not vote, nor share a leaf's weight
            mapped = {k: n for k, n in mapped.items() if not any(r.id in skip for r in lineages.get(n, ()))}
        if weight == "genome":
            counts: Counter[str] = Counter(mapped.values())
        else:
            size = Counter(under[key] for key in mapped)  # genomes with a node in ``other``, per source node
            counts = Counter()
            for key, target in mapped.items():
                counts[target] += 1 / size[under[key]]
        taxon, votes = other._consensus(counts, threshold, top, exclude, ranks, formal, (lambda t: self._capped(source, t)) if cap else None, lineages, skip)
        return other._placement(taxon, votes) if details else taxon

    @staticmethod
    def _capped(source: Taxon, result: Taxon) -> Taxon:
        """``result``, or its nearest ancestor of a standard rank no finer than ``source``'s."""
        ranks = {rank: i for i, rank in enumerate(STANDARD_RANKS)}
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
        keep = {r.id for chain_ in self.store.ancestors(list(start), attrs=False).values() for r in chain_}
        if descendants:
            keep |= {r.id for r, _ in self._descend(list(start.values()))}
        return self._derive(self._filtered(keep))

    def prune(self, ids: Ids, keep: bool = False) -> Taxonomy:
        """Without the nodes ``ids`` and everything below them (``keep``: they stay, as leaves).
        Genomes of removed nodes are dropped."""
        start = self.store.nodes(_ids(ids))
        drop = {r.id for r, _ in self._descend(list(start.values()))}
        if keep:
            drop -= {r.id for r in start.values()}
        return self._derive(self._filtered(drop, invert=True))

    def _filtered(self, ids: set[str], invert: bool = False) -> Rows:
        rows = self.store.rows()
        ok = (lambda i: i not in ids) if invert else ids.__contains__
        return Rows(
            (r for r in rows.nodes if ok(r.id)),
            (n for n in rows.names if ok(n[0])),
            ((old, new) for old, new in rows.aliases if new is None or ok(new)),
            (g for g in rows.genomes if ok(g.node)),
            rows.meta,
        )

    def add(self, id: str | int, parent: str | int | Taxon | None, name: str | None = None, rank: str = "no rank", **attrs: object) -> Taxonomy:
        """With one more node (``parent=None``: a root)."""
        if self.get(id) is not None:
            raise ValueError(f"{id} exists already")
        parent_id = None if parent is None else self[parent].id
        rec = Rec(str(id), parent_id, rank, name if name is not None else str(id), attrs or NO_ATTRS)
        rows = self.store.rows()
        return self._derive(rows._replace(nodes=chain(rows.nodes, [rec])))

    def remove(self, id: str | int | Taxon) -> Taxonomy:
        """Without one node; its children and genomes move to its parent."""
        gone = self[id]._rec
        rows = self.store.rows()
        return self._derive(
            Rows(
                (r._replace(parent=gone.parent) if r.parent == gone.id else r for r in rows.nodes if r.id != gone.id),
                (n for n in rows.names if n[0] != gone.id),
                ((old, gone.parent if new == gone.id else new) for old, new in rows.aliases),
                (g._replace(node=gone.parent) if g.node == gone.id else g for g in rows.genomes if g.node != gone.id or gone.parent),
                rows.meta,
            )
        )

    def with_genomes(self, genomes: Iterable[tuple]) -> Taxonomy:
        """With more genomes, ``(accession, node id)`` or ``(accession, node id, organism)``, e.g.
        GTDB's genome to NCBI taxid links."""
        rows = self.store.rows()
        return self._derive(rows._replace(genomes=chain(rows.genomes, (GenomeRow(*g) for g in genomes))))

    def save(self, path: str, *, fuzzy: bool = True, log: Callable[[str], None] | None = None) -> None:
        """Add this taxonomy to a SQLite file as ``kind:version``, replacing that taxonomy if the
        file has it; all or nothing.  ``fuzzy`` adds the fuzzy-search index."""
        from .dbwrite import write_taxonomy

        write_taxonomy(path, self.store.rows(), self.kind, self.version, self.sources, fuzzy=fuzzy, log=log)

    # -- reports ------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        rows, ranks, parents = self.store.rows(), Counter(), set()
        for rec in rows.nodes:
            ranks[rec.rank] += 1
            parents.add(rec.parent)
        leaves = [r.rank for r in self.store.rows().nodes if r.id not in parents]
        return {
            "nodes": sum(ranks.values()),
            "leaves": len(leaves),
            "ranks": ranks,
            "leaf_ranks": Counter(leaves),
            "aliases": sum(1 for _ in rows.aliases),
            "genomes": sum(1 for _ in rows.genomes),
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
        leaves, children (ids)."""
        if bad := [c for c in columns if c not in COLUMNS]:
            raise ValueError(f"unknown columns {bad}; choose from {COLUMNS}")
        join = lambda items: sep_multi.join(items)  # noqa: E731
        with (gzip.open if str(path).endswith(".gz") else open)(path, "wt") as out:
            nodes = (r for r in self.store.rows().nodes if ranks is None or r.rank in ranks)
            for batch in batched(nodes, 1000):
                ids = [r.id for r in batch]
                lineages = self.store.ancestors(ids, attrs=False) if any("lineage" in c for c in columns) else {}
                kids = self.store.children(ids) if "children" in columns else {}
                for rec in batch:
                    line = lineages.get(rec.id, [])
                    line = line if ranks is None else _slots(line, ranks)
                    fields = {
                        "id": lambda: rec.id,
                        "parent": lambda: rec.parent or "",
                        "rank": lambda: rec.rank,
                        "name": lambda: rec.name,
                        "lineage": lambda: join(r.id if r else "" for r in line),
                        "name_lineage": lambda: join(r.name if r else "" for r in line),
                        "rank_lineage": lambda: join(r.rank if r else "" for r in line),
                        "children": lambda: join(c.id for c in kids.get(rec.id, ())),
                        "leaves": lambda: join(t.id for t in self._taxon(rec).leaves()),
                    }
                    out.write(sep.join(fields[c]() for c in columns) + "\n")
