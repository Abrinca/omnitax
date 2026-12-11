"""A slow, plain reference for the name searches of a store: the ranking written once more, in Python, over every name of a taxonomy.

``SqliteStore`` answers with three SQL strategies (all names of a small scope in one query, the names of a prefix sorted, the names read in order of rank
through the word index); ``test_stores.py`` checks each against this, which has none of their shortcuts.  Fuzzy search is a different algorithm there and is not compared.
"""

from __future__ import annotations

import heapq
import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from omnitax.names import abbreviated, normalize, query_text
from omnitax.store import GTDB_RANKS, MAX_ALIAS_HOPS, Hit, Rows

END = "\U0010ffff"
CLASS_RANK = {"name": 0, "includes": 2, "in-part": 2, "type material": 2, "authority": 3}  # smaller is better; any other class is 1
NONSTANDARD = 1024


def node_key(node: str) -> tuple[int, int, str]:
    return (0, int(node), "") if node.isascii() and node.isdigit() and len(node) <= 18 else (1, 0, node)


def pref(lc: str, cls: str, rank: str) -> int:
    """How good a name is, whatever the query (smaller is better): its class, then whether the node's rank is a standard one, then the length."""
    return CLASS_RANK.get(cls, 1) * 2 * NONSTANDARD + min(len(lc), NONSTANDARD - 1) + (rank not in GTDB_RANKS) * NONSTANDARD


class Entry(NamedTuple):
    lc: str
    pref: int
    node: str
    order: int
    name: str
    cls: str
    rank: str

    def sort_key(self) -> tuple:
        return (self.pref, self.lc, node_key(self.node), self.order)


class ReferenceSearch:
    """The names of ``rows`` (the nodes' own, then the others), normalised as a file does: a parent that is no node makes a root, names of unknown nodes go."""

    def __init__(self, rows: Rows) -> None:
        nodes = {rec.id: rec for rec in rows.nodes}
        self.nodes = {i: r._replace(parent=None) if not r.parent or r.parent == i or r.parent not in nodes else r for i, r in nodes.items()}
        self.aliases = {old: new for old, new in rows.aliases if old not in nodes}
        pairs = [(r.id, r.name, "name") for r in self.nodes.values() if r.name] + [(i, n, c) for i, n, c in rows.names if i in nodes]
        entries = []
        for order, (node, name, cls) in enumerate(pairs):
            if (lc := normalize(name)) or cls == "name":
                rank = self.nodes[node].rank
                entries.append(Entry(lc, pref(lc, cls, rank), node, order, name, cls, rank))
        self.entries = sorted(entries, key=lambda e: e.lc)
        self.lcs = [e.lc for e in self.entries]
        self.words = sorted((word, i) for i, e in enumerate(self.entries) if e.cls != "authority" for word in set(e.lc.split(" ")[1:]) if word)

    def resolve(self, id: str) -> str | None:
        for _ in range(MAX_ALIAS_HOPS + 1):
            if id in self.nodes:
                return id
            if (id := self.aliases.get(id)) is None:
                return None
        return None

    def subtree(self, id: str) -> set[str]:
        """The node and everything below it (a node in a cycle, or unknown: nothing, as a file says)."""
        up, seen = id, set()
        while up in self.nodes and up not in seen and (parent := self.nodes[up].parent):
            seen.add(up)
            up = parent
        if id not in self.nodes or up in seen:
            return set()
        found, todo = set(), [id]
        while todo and (node := todo.pop()) not in found:
            found.add(node)
            todo += [i for i, r in self.nodes.items() if r.parent == node]
        return found

    def range(self, low: str, high: str) -> list[Entry]:
        return self.entries[bisect_left(self.lcs, low) : bisect_right(self.lcs, high)]

    def after_words(self, after: str) -> list[Entry]:
        first, space, _ = after.partition(" ")
        low, high = bisect_left(self.words, (first,)), bisect_left(self.words, (first + (END if not space else "\0"),))
        return [self.entries[i] for _, i in self.words[low:high]]

    def _inside(self, within: str | Sequence[str] | None) -> set[str] | None:
        ids = [within] if isinstance(within, str) else list(within or ())
        if not ids:
            return None
        inside: set[str] = set()
        for raw in ids:
            inside |= self.subtree(self.resolve(raw) or raw)
        return inside

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | Sequence[str] | None = None) -> list[Hit]:
        query = query_text(text)
        found: dict[str, Hit] = {}
        inside = self._inside(within)

        def take(entries: Iterable[Entry], exact: bool = False) -> None:
            candidates = [e for e in entries if (rank is None or e.rank == rank) and (inside is None or e.node in inside) and (e.cls in classes if classes else exact or e.cls != "authority") and e.node not in found]
            for e in heapq.nsmallest(limit * 20, candidates, key=Entry.sort_key):  # a node's other names crowd each other, hence the margin
                if len(found) < limit:
                    found.setdefault(e.node, Hit(self.nodes[e.node], e.name, e.cls))

        if not query:
            return []
        take(self.range(query, query), exact=True)
        if match != "exact":
            take(self.range(query + " ", query + " " + END))  # the text as whole words first: "homo sapiens" before "homola"
            take(self.range(query, query + END))
            probes = [(query, lambda e: " " + query in e.lc)]
            if initial := abbreviated(query):
                probes.append((initial[1], lambda e: e.lc[0] == initial[0] and e.lc.find(" " + initial[1]) == e.lc.find(" ") >= 0))
            for after, matches in probes:
                take(e for e in self.after_words(after) if matches(e))
        if match == "substring" and any(len(w) >= 3 and w.strip("0123456789") for w in re.findall(r"[^\W_]+", query)):  # (the trigram index has no word of digits only)
            take(e for e in self.entries if query in e.lc and e.cls != "authority")
        return list(found.values())

    def by_name(self, texts: Sequence[str], within: str | Sequence[str] | None = None) -> dict[str, list[Hit]]:
        inside = self._inside(within)
        out: dict[str, list[Hit]] = {}
        for text in texts:
            if query := normalize(text):
                best: dict[str, Entry] = {}
                for e in sorted(self.range(query, query), key=Entry.sort_key):
                    if inside is None or e.node in inside:
                        best.setdefault(e.node, e)
                if best:
                    out[text] = [Hit(self.nodes[e.node], e.name, e.cls) for e in best.values()]
        return out

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        by_node: dict[str, list[tuple[str, str]]] = {}
        for e in sorted(self.entries, key=Entry.sort_key):  # the best first, as a file keeps them
            by_node.setdefault(e.node, []).append((e.name, e.cls))
        return {i: by_node.get(node, []) for i in ids if (node := self.resolve(i))}

