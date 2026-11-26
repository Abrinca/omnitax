"""``MemoryStore``: a taxonomy as dicts, filled from :class:`~omnitax.store.Rows`."""

from __future__ import annotations

import difflib
import heapq
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from typing import NamedTuple

from .store import (
    MAX_ALIAS_HOPS,
    MAX_DEPTH,
    NOT_INDEXED,
    GenomeRow,
    GenomeSource,
    Hit,
    Rec,
    Rows,
    abbreviated,
    genome_key,
    name_pref,
    node_key,
    normalize,
    number_tree,
    query_text,
    split_accession,
)

END = "\U0010ffff"  # sorts after every character: ``lc`` that start with a text are below text + END


class _Entry(NamedTuple):
    """A name of a node; the ones of the same ``lc`` sort by ``sort_key``."""

    lc: str
    pref: int
    node: str
    order: int
    name: str
    cls: str
    rank: str

    def sort_key(self) -> tuple:
        return (self.pref, self.lc, node_key(self.node), self.order)


class MemoryStore:
    """Normalises ``rows`` the way :func:`omnitax.dbwrite.write_taxonomy` does: ``parent == id``
    is a root, names of unknown nodes go, aliases of live nodes go, a genome of a merged id moves
    to its current node and one of an unknown or deleted id goes; of several entries for one id
    or alias the last wins, a genome listed twice by one source is an error."""

    def __init__(self, rows: Rows, genome_provenance: Mapping[str, Mapping] | None = None) -> None:
        nodes: dict[str, Rec] = {}
        for rec in rows.nodes:
            nodes[rec.id] = rec._replace(parent=None) if not rec.parent or rec.parent == rec.id else rec
        for id, rec in nodes.items():
            if rec.parent is not None and rec.parent not in nodes:  # a parent that is no node: a root
                nodes[id] = rec._replace(parent=None)
        self._nodes = nodes
        self._names = [(i, n, c) for i, n, c in rows.names if i in nodes]
        self._aliases = {old: new for old, new in rows.aliases if old not in nodes}
        self.meta = dict(rows.meta)
        self.provenance: dict = {}
        self.ranks = Counter(rec.rank for rec in nodes.values())
        self._genomes: dict[tuple[str, str], GenomeRow] = {}  # (accession, source) -> link
        labels: list[str] = []  # the genome sources, in the order they come
        for accession, node, *more in rows.genomes:
            link = GenomeRow(genome_key(accession), node, *more)
            if link.source not in labels:
                labels.append(link.source)
            if (link.accession, link.source) in self._genomes:
                raise ValueError(f"genome {link.accession} is listed twice by {link.source}")
            if found := self._resolve(node):
                self._genomes[link.accession, link.source] = link._replace(node=nodes[found].id, organism=link.organism or None)  # the shared id string
        links = Counter(link.source for link in self._genomes.values())
        self.genome_sources = {label: GenomeSource(links[label], (genome_provenance or {}).get(label, {})) for label in labels}

    def _resolve(self, id: str) -> str | None:
        for _ in range(MAX_ALIAS_HOPS + 1):  # merged ids may chain
            if id in self._nodes:
                return id
            if (id := self._aliases.get(id)) is None:
                return None
        return None

    def _get(self, id: str) -> Rec | None:
        found = self._resolve(id)
        return self._nodes[found] if found else None

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        return {i: rec for i in ids if (rec := self._get(i))}

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        out: dict[str, list[Rec]] = {}
        for i in ids:
            rec = self._get(i)
            chain: list[Rec] = []
            while rec:
                chain.append(rec)
                if len(chain) > MAX_DEPTH:
                    raise ValueError(f"{i}: the lineage never ends (a cycle?)")
                rec = self._nodes.get(rec.parent) if rec.parent else None
            if chain:
                out[i] = chain[::-1]
        return out

    @cached_property
    def _children(self) -> dict[str, list[Rec]]:
        children: dict[str, list[Rec]] = defaultdict(list)
        for rec in self._nodes.values():
            if rec.parent in self._nodes:
                children[rec.parent].append(rec)
        return children

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        out = {}
        for i in ids:
            rec = self._get(i)
            if rec and rec.id in self._children:
                out[i] = self._children[rec.id]
        return out

    @cached_property
    def _entries(self) -> list[_Entry]:
        """Every name, sorted by its comparable form (``lc``, see :func:`~omnitax.store.normalize`)."""
        pairs = [(rec.id, rec.name, "name") for rec in self._nodes.values() if rec.name] + self._names
        entries = [_Entry(lc, name_pref(lc, cls, self._nodes[node].rank), node, order, name, cls, self._nodes[node].rank) for order, (node, name, cls) in enumerate(pairs) if (lc := normalize(name)) or cls == "name"]
        return sorted(entries, key=lambda e: e.lc)

    @cached_property
    def name_classes(self) -> Counter[str]:
        return Counter(e.cls for e in self._entries)

    @cached_property
    def _lcs(self) -> list[str]:
        return [e.lc for e in self._entries]

    @cached_property
    def _words(self) -> list[tuple[str, int]]:
        """``(word, entry index)`` for every word after the first of a suggested name."""
        return sorted((word, i) for i, e in enumerate(self._entries) if e.cls not in NOT_INDEXED for word in set(e.lc.split(" ")[1:]) if word)

    def _range(self, low: str, high: str) -> list[_Entry]:
        return self._entries[bisect_left(self._lcs, low) : bisect_right(self._lcs, high)]

    def _after_words(self, after: str) -> list[_Entry]:
        """The names with a word that starts ``after`` (several words: begins with it) after the first."""
        first, space, _ = after.partition(" ")
        low, high = bisect_left(self._words, (first,)), bisect_left(self._words, (first + (END if not space else "\0"),))
        return [self._entries[i] for _, i in self._words[low:high]]

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | None) -> list[Hit]:
        query = query_text(text)
        found: dict[str, Hit] = {}
        inside = set(self._subtree_ids(within)) if within else None

        def take(entries: Iterable[_Entry], exact: bool = False) -> None:
            """The best of ``entries`` that are not found yet, a node by its best name."""
            candidates = [e for e in entries if (rank is None or e.rank == rank) and (inside is None or e.node in inside) and (e.cls in classes if classes else exact or e.cls != "authority") and e.node not in found]
            for e in heapq.nsmallest(limit * 20, candidates, key=_Entry.sort_key):  # a node's other names crowd each other, hence the margin
                if len(found) < limit:
                    found.setdefault(e.node, Hit(self._nodes[e.node], e.name, e.cls))

        if not query:
            return []
        take(self._range(query, query), exact=True)
        if match != "exact":
            take(self._range(query + " ", query + " " + END))  # the text as whole words first: "homo sapiens" before "homola"
            take(self._range(query, query + END))
            probes = [(query, lambda e: " " + query in e.lc)]
            if initial := abbreviated(query):
                probes.append((initial[1], lambda e: e.lc[0] == initial[0] and e.lc.find(" " + initial[1]) == e.lc.find(" ") >= 0))
            for after, matches in probes:
                take(e for e in self._after_words(after) if matches(e))
        if match == "substring" and any(len(w) >= 3 for w in re.findall(r"[^\W_]+", query)):
            take(e for e in self._entries if query in e.lc and e.cls not in NOT_INDEXED)
        if match == "fuzzy":
            for close in difflib.get_close_matches(query, set(self._lcs), n=limit, cutoff=0.7):
                take(self._range(close, close))
        return list(found.values())

    def by_name(self, texts: Sequence[str]) -> dict[str, list[Hit]]:
        out: dict[str, list[Hit]] = {}
        for text in texts:
            if query := normalize(text):
                best: dict[str, _Entry] = {}
                for e in sorted(self._range(query, query), key=_Entry.sort_key):
                    best.setdefault(e.node, e)
                if best:
                    out[text] = [Hit(self._nodes[e.node], e.name, e.cls) for e in best.values()]
        return out

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return (rec for rec in self._nodes.values() if rec.rank == rank)

    @cached_property
    def _names_of(self) -> dict[str, list[tuple[str, str]]]:
        names: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for e in sorted(self._entries, key=_Entry.sort_key):  # the best first, as a file keeps them
            names[e.node].append((e.name, e.cls))
        return names

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        return {i: self._names_of.get(rec.id, []) for i in ids if (rec := self._get(i))}

    @cached_property
    def _genomes_by(self) -> tuple[dict[str, list[GenomeRow]], dict[str, list[GenomeRow]]]:
        """The links of each versionless accession, and the links at each node."""
        by_base: dict[str, list[GenomeRow]] = defaultdict(list)
        at: dict[str, list[GenomeRow]] = defaultdict(list)
        for genome in self._genomes.values():
            by_base[split_accession(genome.accession)[0]].append(genome)
            at[genome.node].append(genome)
        return by_base, at

    def genomes(self, bases: Sequence[str]) -> dict[str, list[GenomeRow]]:
        by_base = self._genomes_by[0]
        order = {label: i for i, label in enumerate(self.genome_sources)}
        return {b: sorted(by_base[b], key=lambda g: (g.accession, order[g.source])) for b in bases if b in by_base}  # as the file answers

    @cached_property
    def _tree(self) -> tuple[list[str], dict[str, tuple[int, int]]]:
        """The ids in pre-order and the ``(left, right)`` of each (see :func:`~omnitax.store.number_tree`): a subtree is a slice."""
        order, size = number_tree((id, rec.parent if rec.parent in self._nodes else None) for id, rec in sorted(self._nodes.items()))
        return order, {id: (i + 1, i + size[i]) for i, id in enumerate(order)}

    def _subtree_ids(self, id: str) -> list[str]:
        node = self._resolve(id)
        order, span = self._tree
        return order[span[node][0] - 1 : span[node][1]] if node in span else [node] if node else []

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        span = self._tree[1]
        for node in self._subtree_ids(id):
            yield self._nodes[node], node not in span or span[node][0] == span[node][1]

    def genomes_under(self, id: str, limit: int | None = None) -> list[tuple[str, str, str]]:
        found = [(g.accession, node, g.source) for node in self._subtree_ids(id) for g in self._genomes_by[1].get(node, ())]
        return found if limit is None else found[: limit + 1]

    def close(self) -> None:
        pass

    def rows(self) -> Rows:
        return Rows(
            self._nodes.values(),
            self._names,
            self._aliases.items(),
            self._genomes.values(),
            self.meta,
        )
