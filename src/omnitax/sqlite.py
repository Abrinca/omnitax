"""``SqliteStore``: a taxonomy of a file written by :mod:`omnitax.dbwrite`.

Thread safe: every thread has its own read-only connection (reopened when the file is
replaced).  The fuzzy search is the word and trigram index of the first omnitax,
one per taxonomy: each query word is corrected against the vocabulary of all names,
then the names with those words are ranked by similarity to the whole query.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from itertools import batched
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .names import abbreviated, normalize, query_text
from .schema import LAYOUT
from .store import EMPTY, MAX_ALIAS_HOPS, MAX_DEPTH, Hit, Link, LinkSource, Rec, Rows

CHUNK = 500  # ids per IN (...)
CACHED_NODES = 100_000  # records a store keeps for the next lineage that passes through them (the file is read-only; a replaced one makes a new store)
CAP_STARTS = 3000  # names that start with a text up to which they are all sorted (more: read in order of rank)
SMALL = 20_000  # nodes of a rank, or names of some classes, up to which searches within them read all of them
END = "\U0010ffff"  # sorts after every character
_SELECT = "SELECT n.id, n.parent, n.rank, o.name, n.attrs, m.name, m.class"
_OWN = "LEFT JOIN name o ON o.id = n.name"  # the node's own name
_HIT = f"{_SELECT} FROM name m JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node {_OWN}"

FUZZY_CANDIDATES = 600  # names re-ranked per query
FUZZY_WORDS = 1000  # vocabulary words weighed per query word
FUZZY_WORD_CUTOFF = 0.7  # lowest similarity of a corrected word
FUZZY_CUTOFF = 0.7  # lowest similarity of a hit
FUZZY_SHORT = 6  # words up to this length also try every single-character edit
SUBSTRING_WORDS = 2000  # vocabulary words a substring search may expand a word to
_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"

class LayoutError(ValueError):
    """A file that is not an omnitax file of this version: ``path``, the ``layout`` found (``None``: not an omnitax file at all)
    and the layout ``expected``."""

    def __init__(self, path: str | os.PathLike[str], layout: int | None, expected: int = LAYOUT) -> None:
        layout = layout or None  # 0 is no layout: SQLite's default for any file that is not ours
        super().__init__(f"{path} is not an omnitax file of this version (layout {layout}, expected {expected})")
        self.path, self.layout, self.expected = Path(path), layout, expected


_local = threading.local()


def connect(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """This thread's read-only connection to ``path``."""
    path = Path(path)
    try:
        identity = path.stat().st_ino
    except OSError as error:
        raise FileNotFoundError(f"taxonomy file {path} not found") from error
    if not path.is_file():
        raise IsADirectoryError(f"{path} is not a file: a taxonomy file made by `omnitax build` is expected")
    connections = _local.__dict__.setdefault("connections", {})
    if (entry := connections.get(path)) and entry[0] == identity:
        return entry[1]
    if entry:
        entry[1].close()
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=60, check_same_thread=False)
    db.execute("PRAGMA query_only = ON")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        db.execute("SELECT 1 FROM taxonomy LIMIT 1")
    except sqlite3.Error:
        version = None
    if version != LAYOUT:
        db.close()
        raise LayoutError(path, version)
    connections[path] = (identity, db)
    return db


def disconnect(path: str | os.PathLike[str]) -> None:
    """Close this thread's connection to ``path``, if it has one."""
    if entry := _local.__dict__.setdefault("connections", {}).pop(Path(path), None):
        entry[1].close()


_COLUMNS = ("id", "kind", "version", "provenance", "built", "fuzzy", "nodes", "names", "aliases", "links", "ranks", "name_from", "name_to")


def list_taxonomies(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """The taxonomies of a file: id, label, kind, version, provenance (the omnitax that built it and the files its tree came
    from), built, fuzzy, nodes, names, aliases, links, ranks (``{rank: nodes}``), name_classes (``{class: names}``)
    and link_sources (``{label: {"kind", "links", "provenance"}}``, in the order they were built)."""
    db = connect(path)
    sources: dict[int, dict] = {}
    for tid, label, kind, links, provenance in db.execute("SELECT taxonomy, label, kind, links, provenance FROM link_source ORDER BY id"):
        sources.setdefault(tid, {})[label] = {"kind": kind, "links": links, "provenance": json.loads(provenance)}
    classes: dict[int, dict] = {}
    for tid, name, count in db.execute("SELECT taxonomy, name, count FROM name_class ORDER BY count DESC, id"):
        classes.setdefault(tid, {})[name] = count
    return [
        {**dict(zip(_COLUMNS, r, strict=True)), "label": f"{r[1]}:{r[2]}" if r[2] else r[1], "provenance": json.loads(r[3]), "fuzzy": bool(r[5]), "ranks": json.loads(r[10]), "link_sources": sources.get(r[0], {}), "name_classes": classes.get(r[0], {})}
        for r in db.execute(f"SELECT {', '.join(_COLUMNS)} FROM taxonomy ORDER BY kind, id").fetchall()
    ]


def _version_key(version: str) -> tuple:
    return tuple(int(part) if part.isdigit() else -1 for part in re.split(r"[._-]", version))


def pick(entries: Sequence[Mapping], label: str | None, where: str = "here") -> Mapping:
    """The entry (``kind``, ``version``) that ``label`` names: ``kind:version``, a bare ``kind``
    for its newest version (the highest number, else the last added), or no label when there is
    just one taxonomy."""
    kind, _, version = (label or "").partition(":")
    found = [e for e in entries if kind in ("", e["kind"]) and version in ("", e["version"])]
    if not found:
        have = ", ".join(e["label"] for e in entries) or "none"
        raise KeyError(f"no taxonomy {label!r} {where} (there is: {have})")
    if len(found) > 1 and not kind:
        raise KeyError(f"several taxonomies {where}, name one: " + ", ".join(e["label"] for e in found))
    return max(found, key=lambda e: (_version_key(e["version"]), e["id"]))  # ties: the one added last


def _word_hits(tid: int) -> str:
    """:data:`_HIT` starting from the word index, which yields the names in order of rank: ``CROSS JOIN`` keeps SQLite from
    starting at the names instead and matching the index once for each."""
    return _HIT.replace("name m", f"ft{tid} f CROSS JOIN name m ON m.id = f.rowid", 1).replace("JOIN node", "CROSS JOIN node")


class SqliteStore:
    def __init__(self, path: str | os.PathLike[str], taxonomy: str | None = None) -> None:
        self.path = Path(path)
        entry = pick(list_taxonomies(self.path), taxonomy, f"in {self.path}")
        self.id, self.kind, self.version, self.provenance, self.fuzzy = (entry[k] for k in ("id", "kind", "version", "provenance", "fuzzy"))
        self.link_sources = {label: LinkSource(g["kind"], g["links"], g["provenance"]) for label, g in entry["link_sources"].items()}
        self.ranks: dict[str, int] = entry["ranks"]
        self.name_classes: dict[str, int] = entry["name_classes"]
        db = self._db
        self._source_label = {i: label for i, label in db.execute("SELECT id, label FROM link_source WHERE taxonomy = ?", (self.id,))}
        self._source_ids = {label: i for i, label in self._source_label.items()}
        self._class_id = {name: i for i, name in db.execute("SELECT id, name FROM name_class WHERE taxonomy = ?", (self.id,))}
        self._class_name = {i: name for name, i in self._class_id.items()}
        self._recs: dict[str, Rec] = {}
        self._name_ids = (entry["name_from"], entry["name_to"])  # the names of this taxonomy are these ids, in order of rank

    @property
    def _db(self) -> sqlite3.Connection:
        return connect(self.path)

    def close(self) -> None:
        """Close the calling thread's connection (other threads keep theirs)."""
        disconnect(self.path)

    def copy_to(self, path: str | os.PathLike[str], fuzzy: bool = False) -> None:
        """The file of a taxonomy that is alone in it, copied to a new ``path`` page by page (``VACUUM INTO``), aside and then renamed.  ``fuzzy``
        adds the trigram index to the copy when the taxonomy has none: it is made of the word index's vocabulary, which every file has."""
        from .dbwrite import trigram_index
        target = Path(path)
        part = target.with_name(target.name + ".part")
        target.parent.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            db.execute("VACUUM INTO ?", (str(part),))
        finally:
            db.close()
        if fuzzy and not self.fuzzy:
            db = sqlite3.connect(part, isolation_level=None)
            try:
                db.execute("BEGIN")
                trigram_index(db, self.id)
                db.execute("UPDATE taxonomy SET fuzzy = 1 WHERE id = ?", (self.id,))
                db.execute("COMMIT")
            finally:
                db.close()
        os.replace(part, target)

    @cached_property
    def _attrs(self) -> dict[int, Any]:
        """The attribute sets, each read when a record first needs it (NCBI has 24 000: reading them all costs
        60 ms, which the first search of a server would pay)."""

        class Sets(dict):
            def __missing__(sets, key: int) -> Any:
                row = self._db.execute("SELECT json FROM attrs WHERE taxonomy = ? AND id = ?", (self.id, key)).fetchone()
                sets[key] = value = MappingProxyType(json.loads(row[0]))
                return value

        return Sets()

    @cached_property
    def meta(self) -> Mapping[str, object]:
        return json.loads(self._db.execute("SELECT meta FROM taxonomy WHERE id = ?", (self.id,)).fetchone()[0])

    def _rec(self, row: Sequence[Any]) -> Rec:
        return Rec(row[0], row[1], row[2], row[3] or "", self._attrs[row[4]] if row[4] else EMPTY)

    def _in(self, sql: str, keys: Iterable[Any]) -> Iterator[tuple]:
        """The rows of ``sql`` (``... WHERE taxonomy = ? AND col IN ({marks})``) for ``keys``, a chunk at a time."""
        for chunk in batched(keys, CHUNK):
            yield from self._db.execute(sql.format(marks=",".join("?" * len(chunk))), [self.id, *chunk])

    _NODE = "SELECT n.id, n.parent, n.rank, o.name, n.attrs FROM node n LEFT JOIN name o ON o.id = n.name"

    def _fetch(self, ids: Iterable[str]) -> dict[str, Rec]:
        """The records of ``ids`` (current ids): those fetched before come from the cache, which keeps the upper levels that every lineage passes through."""
        wanted = set(ids)
        found = {i: self._recs[i] for i in wanted if i in self._recs}
        if wanted - found.keys():
            fetched = {row[0]: self._rec(row) for row in self._in(f"{self._NODE} WHERE n.taxonomy = ? AND n.id IN ({{marks}})", wanted - found.keys())}
            if len(self._recs) > CACHED_NODES:
                self._recs.clear()
            self._recs.update(fetched)
            found |= fetched
        return found

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]:
        found: dict[str, Rec] = {}
        pending = {i: i for i in ids}  # asked -> id to look for (aliases are followed)
        for _ in range(MAX_ALIAS_HOPS + 1):
            recs = self._fetch(set(pending.values()))
            found.update((asked, recs[current]) for asked, current in pending.items() if current in recs)
            pending = {asked: current for asked, current in pending.items() if current not in recs}
            moved = dict(self._in("SELECT old, new FROM alias WHERE taxonomy = ? AND new IS NOT NULL AND old IN ({marks})", set(pending.values())))
            pending = {asked: moved[current] for asked, current in pending.items() if current in moved}
            if not pending:
                break
        return found

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        start = self.nodes(ids)
        known = {rec.id: rec for rec in start.values()}
        frontier = {r.parent for r in known.values() if r.parent} - known.keys()
        while frontier:  # one query per level of the tree, for all ids at once
            recs = self._fetch(frontier)
            known.update(recs)
            frontier = {r.parent for r in recs.values() if r.parent} - known.keys()
        out = {}
        for asked, rec in start.items():
            chain = [rec]
            while chain[-1].parent in known:
                chain.append(known[chain[-1].parent])
                if len(chain) > MAX_DEPTH:
                    raise ValueError(f"{asked}: the lineage never ends (a cycle?)")
            out[asked] = chain[::-1]
        return out

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        start = self.nodes(ids)
        kids: dict[str, list[Rec]] = {}
        sql = "SELECT n.parent, n.id, n.parent, n.rank, o.name, n.attrs FROM node n INDEXED BY node_by_parent LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ? AND n.parent IN ({marks})"
        for row in self._in(sql, sorted({rec.id for rec in start.values()})):
            kids.setdefault(row[0], []).append(self._rec(row[1:]))
        return {asked: kids[rec.id] for asked, rec in start.items() if rec.id in kids}

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        start = self.nodes(ids)
        names: dict[str, list[tuple[str, str]]] = {}
        for node, name, cls in self._in("SELECT node, name, class FROM name WHERE taxonomy = ? AND node IN ({marks}) ORDER BY id", sorted({rec.id for rec in start.values()})):
            names.setdefault(node, []).append((name, self._class_name[cls]))
        return {asked: names.get(rec.id, []) for asked, rec in start.items()}

    _LINK_ATTRS = "(SELECT json FROM attrs a WHERE a.taxonomy = link.taxonomy AND a.id = link.attrs)"

    def links(self, kind: str, bases: Sequence[str], attrs: bool = True) -> dict[str, list[Link]]:
        ids = [self._source_ids[label] for label, s in self.link_sources.items() if s.kind == kind]
        found: dict[str, list[Link]] = {}
        sql = f"SELECT base, key, source, node, name, {self._LINK_ATTRS if attrs else 'NULL'} FROM link INDEXED BY link_by_base WHERE taxonomy = ? AND base IN ({{marks}}) AND source IN ({','.join(map(str, ids))}) ORDER BY key, source"
        for base, key, source, node, name, document in self._in(sql, bases) if ids else ():
            found.setdefault(base, []).append(Link(key, node, name, self._source_label[source], kind, json.loads(document) if document else None))
        return found

    def by_name(self, texts: Sequence[str]) -> dict[str, list[Hit]]:
        by_lc: dict[str, list[str]] = {}
        for text in texts:
            if lc := normalize(text):
                by_lc.setdefault(lc, []).append(text)
        sql = _HIT.replace("m.class", "m.class, m.lc", 1).replace("name m", "name m INDEXED BY name_by_lc", 1) + " WHERE m.taxonomy = ? AND m.lc IN ({marks}) ORDER BY m.id"
        found: dict[str, dict[str, Hit]] = {}
        for row in self._in(sql, by_lc):
            found.setdefault(row[7], {}).setdefault(row[0], Hit(self._rec(row), row[5], self._class_name[row[6]]))
        return {text: list(found[lc].values()) for lc, asked in by_lc.items() if lc in found for text in asked}

    def of_rank(self, rank: str) -> Iterator[Rec]:
        for row in self._db.execute(f"{self._NODE} WHERE n.taxonomy = ? AND n.rank = ?", (self.id, rank)):
            yield self._rec(row)

    def _span(self, id: str) -> tuple[int, int] | None:
        """``(lft, rgt)`` of a node (a current id): its subtree is the nodes with ``lft`` between them."""
        row = self._db.execute("SELECT lft, rgt FROM node WHERE taxonomy = ? AND id = ?", (self.id, id)).fetchone()
        return row if row and row[0] is not None else None

    def subtree(self, id: str) -> Iterator[tuple[Rec, bool]]:
        if not (start := self.nodes([id])):
            return
        if span := self._span(start[id].id):
            sql = "SELECT n.id, n.parent, n.rank, o.name, n.attrs, n.rgt = n.lft FROM node n INDEXED BY node_by_lft LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ? ORDER BY n.lft"
            for row in self._db.execute(sql, (self.id, *span)):
                yield self._rec(row), bool(row[5])
        else:  # a node in a cycle has no subtree
            yield start[id], True

    def links_under(self, id: str) -> Iterator[tuple[str, str, str]]:
        if not (start := self.nodes([id])) or not (span := self._span(start[id].id)):
            return
        sql = (
            "SELECT g.key, g.node, g.source FROM node n INDEXED BY node_by_lft CROSS JOIN link g INDEXED BY link_by_node ON g.taxonomy = n.taxonomy AND g.node = n.id "
            "WHERE n.taxonomy = ? AND n.lft BETWEEN ? AND ?"
        )
        for accession, node, source in self._db.execute(sql, (self.id, *span)):
            yield accession, node, self._source_label[source]

    # -- search -------------------------------------------------------------

    def search(self, text: str, rank: str | None, match: str, limit: int, classes: Sequence[str] | None, within: str | None) -> list[Hit]:
        query = query_text(text)
        found: dict[str, Hit] = {}
        span = self._span(within) if within else None
        if within and not span:  # unknown, or in a cycle: only itself, which is not worth a subtree
            return []
        by_rank = ("AND m.rank = ?", [rank]) if rank else ("", [])
        if span:
            by_rank = (f"{by_rank[0]} AND n.lft BETWEEN ? AND ?", [*by_rank[1], *span])  # (the rank and the subtree restrict the nodes, whatever the classes)
        by_class = (f"AND m.class IN ({','.join('?' * len(classes))})", [self._class_id.get(c, -1) for c in classes]) if classes else ("AND m.class != ?", [self._class_id.get("authority", -1)])
        scope = (f"{by_rank[0]} {by_class[0]}", [*by_rank[1], *by_class[1]])  # what every kind of match looks at
        exact = scope if classes else by_rank  # an exact match looks in all classes unless some are asked for

        def take(sql: str | None, *params: Any) -> None:
            """The rows of ``sql`` (:data:`_HIT` columns, in the order of rank), a node by its best name."""
            for row in self._db.execute(sql, params) if sql and len(found) < limit else ():
                found.setdefault(row[0], Hit(self._rec(row), row[5], self._class_name[row[6]]))
                if len(found) >= limit:
                    return

        if not query:
            return []
        if match != "fuzzy" and (small := self._small(rank, classes, span)):  # a few names to choose from: read them all, in one query
            take(*self._among(query, small, scope, exact, match))
            return list(found.values())
        take(f"{_HIT.replace('name m', 'name m INDEXED BY name_by_lc', 1)} WHERE m.taxonomy = ? AND m.lc = ? {exact[0]} ORDER BY m.id", self.id, query, *exact[1])
        if match != "exact" and len(found) < limit:
            if not query.endswith(" "):  # the text as whole words first: "homo sapiens" before "homola"
                take(*self._starts(query + " ", scope, rank))
            take(*self._starts(query, scope, rank))
            take(*self._through_words(query, "instr(m.lc, ?) > 0", [" " + query], scope))
            if initial := abbreviated(query):  # "e. coli": the second word starts "coli", the first with "e"
                take(*self._through_words(initial[1], "substr(m.lc, 1, 1) = ? AND instr(m.lc, ?) = instr(m.lc, ' ')", [initial[0], " " + initial[1]], scope))
        if match == "substring" and len(found) < limit:
            take(*self._substring(query, scope, limit))
        if match == "fuzzy" and len(found) < limit:
            for hit in self._fuzzy(query, scope, limit):
                found.setdefault(hit.rec.id, hit)
        return list(found.values())[:limit]

    def _small(self, rank: str | None, classes: Sequence[str] | None, span: tuple[int, int] | None) -> tuple[str, str, list] | None:
        """``(from, condition, params)`` that read all the names of a subtree, of a rank, or of classes, when they are few: a
        search in a kingdom or among acronyms must not walk millions of names to find them."""
        if span and span[1] - span[0] < SMALL:
            return "node n INDEXED BY node_by_lft CROSS JOIN name m INDEXED BY name_by_node ON m.taxonomy = n.taxonomy AND m.node = n.id", "n.lft BETWEEN ? AND ?", list(span)
        names = "name m INDEXED BY {} CROSS JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node"
        if rank and self.ranks.get(rank, 0) <= SMALL:
            return names.format("name_by_rank"), "m.rank = ?", [rank]
        if classes and sum(self.name_classes.get(c, 0) for c in classes) <= SMALL:
            return names.format("name_by_class"), f"m.class IN ({','.join('?' * len(classes))})", [self._class_id.get(c, -1) for c in classes]
        return None

    def _among(self, query: str, small: tuple[str, str, list], scope: tuple[str, list], exact: tuple[str, list], match: str) -> tuple:
        """All kinds of match in one query over the names ``small`` reads: each name gets the number of the first kind
        it matches (equal, starts with, has a word that starts with, is an abbreviation, contains) and they are sorted by it."""
        source, driver, driver_params = small
        kinds = [("m.lc = ?", [query], exact), ("m.lc >= ? AND m.lc <= ?", [query + " ", query + " " + END], scope), ("m.lc >= ? AND m.lc <= ?", [query, query + END], scope), ("instr(m.lc, ?) > 0", [" " + query], scope)]
        if match == "exact":
            kinds = kinds[:1]
        elif initial := abbreviated(query):
            kinds.append(("substr(m.lc, 1, 1) = ? AND instr(m.lc, ?) = instr(m.lc, ' ') AND instr(m.lc, ' ') > 0", [initial[0], " " + initial[1]], scope))
        if match == "substring" and self.fuzzy and any(len(w) >= 3 for w in re.findall(r"[^\W_]+", query)):
            kinds.append(("instr(m.lc, ?) > 0", [query], scope))
        case = " ".join(f"WHEN {cond} {scoped[0]} THEN {i}" for i, (cond, _, scoped) in enumerate(kinds))
        params = [p for _, ps, scoped in kinds for p in (*ps, *scoped[1])]
        select = _SELECT.replace("m.class", f"m.class, m.id AS nid, CASE {case} END AS kind", 1)
        return f"SELECT * FROM ({select} FROM {source} {_OWN} WHERE n.taxonomy = ? AND m.taxonomy = ? AND {driver}) WHERE kind IS NOT NULL ORDER BY kind, nid", *params, self.id, self.id, *driver_params

    def _through_words(self, text: str, condition: str, params: list, scope: tuple[str, list]) -> tuple:
        """``(sql, params)``: the names that have all the words of ``text`` (the last only started, when ``text`` does not end
        in a space or punctuation) and meet ``condition``, in the order of rank, through the word index.  It yields them in
        order and the caller stops at the ``limit``: nothing is sorted.  """
        tokens = re.findall(r"[^\W_]+", text)
        if not tokens:
            return (None,)
        t = self.id
        terms = [f'"{token}"' for token in tokens]
        if text[-1].isalnum():  # the last word is unfinished: its start is a term, unless it is short and others narrow the names (a short start matches thousands of terms)
            if len(tokens) == 1 or len(tokens[-1]) >= 3:
                terms[-1] += "*"
            else:
                terms.pop()
        return f"{_word_hits(t)} WHERE ft{t} MATCH ? AND m.taxonomy = ? AND {condition} {scope[0]} ORDER BY f.rowid", " AND ".join(terms), t, *params, *scope[1]

    def _starts(self, query: str, scope: tuple[str, list], rank: str | None) -> tuple:
        """The names that start with ``query`` in the order of rank.  A few (fewer than ``CAP_STARTS``) are sorted.
        For more, nothing is sorted, the names are read in order of rank and checked until the ``limit``
        is reached: through the word index when a word has three letters or more (``escherichia c`` reads
        the names with the word ``escherichia``), else through all names (``e``: the better names of a letter
        are common among the best names), or those of the ``rank`` asked for (``name_by_rank``)."""
        span = "m.lc >= ? AND m.lc <= ?"
        (count,) = self._db.execute(f"SELECT count(*) FROM (SELECT 1 FROM name m INDEXED BY name_by_lc WHERE m.taxonomy = ? AND {span} LIMIT {CAP_STARTS})", (self.id, query, query + END)).fetchone()
        if count < CAP_STARTS:
            return f"{_HIT.replace('name m', 'name m INDEXED BY name_by_lc', 1)} WHERE m.taxonomy = ? AND {span} {scope[0]} ORDER BY m.id", self.id, query, query + END, *scope[1]
        if max(map(len, re.findall(r"[^\W_]+", query)), default=0) >= 3:
            return self._through_words(query, span, [query, query + END], scope)
        order, bounds = ("INDEXED BY name_by_rank", ()) if rank else ("NOT INDEXED", self._name_ids)
        return f"{_HIT.replace('name m', f'name m {order}', 1).replace('JOIN node', 'CROSS JOIN node')} WHERE m.taxonomy = ? AND {span} {scope[0]} {'' if rank else 'AND m.id BETWEEN ? AND ?'} ORDER BY m.id", self.id, query, query + END, *scope[1], *bounds

    def _substring(self, query: str, scope: tuple[str, list], limit: int) -> tuple:
        """Names that contain ``query``, through the trigram index of the vocabulary (the words that contain
        its longest word) and the word index (the names with those words), checked on the whole text.
        Without a word of three letters or more, or without the index, there is nothing to narrow
        the names by and nothing is scanned."""
        t = self.id
        words = [w for w in re.findall(r"[^\W_]+", query) if len(w) >= 3]
        if not words or not self.fuzzy:
            return (None,)
        found = [w for (w,) in self._db.execute(f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ? LIMIT {SUBSTRING_WORDS})", (_phrases([max(words, key=len)]),))]
        if not found:
            return (None,)
        return f"{_word_hits(t)} WHERE ft{t} MATCH ? AND m.taxonomy = ? AND instr(m.lc, ?) > 0 {scope[0]} ORDER BY f.rowid", _phrases(found), t, query, *scope[1]

    def _similar_words(self, word: str) -> list[str]:
        """The vocabulary words closest to ``word`` (itself first when it exists).  Candidates are
        the words sharing many trigrams, and those containing its left or right half whole
        (a single typo spoils at most one half); they are re-ranked by similarity."""
        db, n = self._db, len(word)
        exact = db.execute(f"SELECT w FROM fw{self.id} WHERE w = ?", (word,)).fetchone()
        grams = sorted({word[i : i + 3] for i in range(n - 2)})
        halves = {word[: (n + 1) // 2 + 1], word[max(0, n // 2 - 1) :]}
        t = self.id
        candidates = {
            w
            for (w,) in db.execute(f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ? ORDER BY rank LIMIT ?)", (_phrases(grams), FUZZY_WORDS))
        }
        candidates.update(
            w
            for (w,) in db.execute(
                f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ?) ORDER BY abs(length(w) - ?) LIMIT ?", (_phrases(halves), n, FUZZY_WORDS)
            )
        )
        if n <= FUZZY_SHORT:  # too few trigrams to find a typo in a short word: try every single edit
            for chunk in batched(_edits(word), CHUNK):
                candidates.update(w for (w,) in db.execute(f"SELECT w FROM fw{t} WHERE w IN ({','.join('?' * len(chunk))})", chunk))
        candidates.discard(word)
        scored = sorted(((difflib.SequenceMatcher(None, word, w).ratio(), w) for w in candidates), reverse=True)
        close = [w for score, w in scored if score >= FUZZY_WORD_CUTOFF]
        return ([word] if exact else []) + close[: 4 if exact else 5]  # a typo's correction needs room next to the exact word

    def _fuzzy(self, text: str, scope: tuple[str, list], limit: int) -> list[Hit]:
        if not self.fuzzy:
            raise ValueError("this taxonomy has no fuzzy-search index; save it with fuzzy=True")
        words = re.findall(r"[^\W_]+", text)
        groups = [(self._similar_words(w) if len(w) >= 3 else []) or [w] for w in words]
        if not groups:
            return []
        t, rows = self.id, []
        for joiner in (" AND ", " OR "):  # all words first; if that finds nothing, any of them
            expression = joiner.join(f"({_phrases(group)})" for group in groups)
            sql = (
                "SELECT n.id, n.parent, n.rank, o.name, n.attrs, m.name, m.class, m.lc "
                f"FROM (SELECT rowid FROM ft{t} WHERE ft{t} MATCH ?) f JOIN name m ON m.id = f.rowid "
                f"JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node {_OWN} WHERE 1 {scope[0]} ORDER BY abs(length(m.lc) - ?) LIMIT ?"
            )
            rows = self._db.execute(sql, [expression, *scope[1], len(text), FUZZY_CANDIDATES]).fetchall()
            if rows or len(groups) == 1:
                break
        ordered = " ".join(sorted(words))
        scored: dict[str, tuple[float, Hit]] = {}
        for row in rows:
            lc = row[7]
            score = max(  # the same words in another order count as well
                difflib.SequenceMatcher(None, text, lc).ratio(),
                difflib.SequenceMatcher(None, ordered, " ".join(sorted(re.findall(r"[^\W_]+", lc)))).ratio(),
            )
            if score >= FUZZY_CUTOFF and score > scored.get(row[0], (0, None))[0]:
                scored[row[0]] = (score, Hit(self._rec(row), row[5], self._class_name[row[6]]))
        return [hit for _, hit in sorted(scored.values(), key=lambda s: -s[0])][:limit]

    # -- export -------------------------------------------------------------

    def rows(self) -> Rows:
        def query(sql: str) -> Iterator[Any]:
            yield from self._db.execute(sql, (self.id,))

        return Rows(
            (self._rec(r) for r in query("SELECT n.id, n.parent, n.rank, o.name, n.attrs FROM node n LEFT JOIN name o ON o.id = n.name WHERE n.taxonomy = ?")),
            ((node, name, self._class_name[cls]) for node, name, cls in query(f"SELECT node, name, class FROM name WHERE taxonomy = ? AND class != {self._class_id.get('name', -1)} ORDER BY id")),
            query("SELECT old, new FROM alias WHERE taxonomy = ?"),
            (Link(k, n, o, self._source_label[s], self.link_sources[self._source_label[s]].kind, json.loads(d) if d else None) for k, n, o, s, d in query(f"SELECT key, node, name, source, {self._LINK_ATTRS} FROM link WHERE taxonomy = ? ORDER BY seq")),
            self.meta,
        )


def _phrases(words: Iterable[str]) -> str:
    """An FTS5 query for any of ``words``, each quoted as a phrase."""
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words)


def _edits(word: str) -> list[str]:
    """Every string one deletion, substitution, insertion or swap away from ``word``."""
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    edits = {a + b[1:] for a, b in splits if b}
    edits |= {a + c + b[1:] for a, b in splits if b for c in _LETTERS}
    edits |= {a + c + b for a, b in splits for c in _LETTERS}
    edits |= {a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1}
    edits.discard(word)
    return sorted(edits)
