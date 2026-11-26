"""``MemoryStore``: a taxonomy as dicts, filled from :class:`~omnitax.store.Rows`."""

from __future__ import annotations

import difflib
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator, Sequence
from functools import cached_property

from .store import GenomeRow, Rec, Rows, genome_key

MAX_DEPTH = 10_000


class MemoryStore:
    def __init__(self, rows: Rows) -> None:
        nodes: dict[str, Rec] = {}
        for rec in rows.nodes:
            if not rec.parent or rec.parent == rec.id:
                rec = rec._replace(parent=None)
            nodes[rec.id] = rec
        self._nodes = nodes
        self._names = [(i, n, c) for i, n, c in rows.names if i in nodes]
        self._aliases = {old: new for old, new in rows.aliases if old not in nodes}
        self._genomes: dict[str, str] = {}
        self._organisms: dict[str, str] = {}
        self._meta = dict(rows.meta)
        for accession, node, *organism in rows.genomes:
            if found := self._resolve(node):
                key = genome_key(accession)
                self._genomes[key] = nodes[found].id  # the shared string
                if organism and organism[0]:
                    self._organisms[key] = organism[0]

    def _resolve(self, id: str) -> str | None:
        for _ in range(MAX_DEPTH):  # merged ids may chain
            if id in self._nodes:
                return id
            if self._aliases.get(id) is None:
                return None
            id = self._aliases[id]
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
    def _by_name(self) -> tuple[list[str], list[str]]:
        """Names, lower case and sorted (primary names before synonyms), and their node ids."""
        pairs = [(rec.name.lower(), rec.id) for rec in self._nodes.values() if rec.name]
        pairs += [(name.lower(), i) for i, name, _ in self._names]
        pairs.sort(key=lambda p: p[0])
        return [p[0] for p in pairs], [p[1] for p in pairs]

    def search(self, text: str, rank: str | None, match: str, limit: int) -> list[Rec]:
        names, ids = self._by_name
        text = text.lower().strip()
        found: dict[str, Rec] = {}

        def take(index: int) -> None:
            rec = self._nodes[ids[index]]
            if (rank is None or rec.rank == rank) and len(found) < limit:
                found.setdefault(rec.id, rec)

        def run(prefix: str, exact: bool) -> None:  # the exact matches sort first among the prefix matches
            index = bisect_left(names, prefix)
            while index < len(names) and len(found) < limit and (names[index] == prefix if exact else names[index].startswith(prefix)):
                take(index)
                index += 1

        run(text, exact=True)
        if match != "exact":
            run(text, exact=False)
        if match == "substring" and len(found) < limit:
            for index in sorted((i for i, n in enumerate(names) if text in n), key=lambda i: (len(names[i]), ids[i])):
                take(index)
        if match == "fuzzy":
            for close in difflib.get_close_matches(text, set(names), n=limit, cutoff=0.7):
                run(close, exact=True)
        return list(found.values())[:limit]

    def of_rank(self, rank: str) -> Iterator[Rec]:
        return (rec for rec in self._nodes.values() if rec.rank == rank)

    def meta(self) -> dict:
        return self._meta

    def organisms(self, keys: Sequence[str]) -> dict[str, str]:
        return {k: self._organisms[k] for k in keys if k in self._organisms}

    @cached_property
    def _names_of(self) -> dict[str, list[tuple[str, str]]]:
        names: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for i, name, cls in self._names:
            names[i].append((name, cls))
        return names

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        out = {}
        for i in ids:
            if rec := self._get(i):
                out[i] = [*([(rec.name, "name")] if rec.name else []), *self._names_of.get(rec.id, ())]
        return out

    def genomes(self, keys: Sequence[str]) -> dict[str, str]:
        return {k: self._genomes[k] for k in keys if k in self._genomes}

    @cached_property
    def _genomes_at(self) -> dict[str, list[str]]:
        at: dict[str, list[str]] = defaultdict(list)
        for key, node in self._genomes.items():
            at[node].append(key)
        return at

    def genomes_under(self, id: str) -> dict[str, str]:
        start = self._resolve(id)
        found, stack = {}, [start] if start else []
        while stack:
            node = stack.pop()
            found.update((key, node) for key in self._genomes_at.get(node, ()))
            stack += [c.id for c in self._children.get(node, ())]
        return found

    def close(self) -> None:
        pass

    def rows(self) -> Rows:
        return Rows(
            self._nodes.values(),
            self._names,
            [(old, new) for old, new in self._aliases.items()],
            [GenomeRow(key, node, self._organisms.get(key)) for key, node in self._genomes.items()],
            self._meta,
        )
