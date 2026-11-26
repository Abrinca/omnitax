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

from .store import EMPTY, MAX_ALIAS_HOPS, MAX_DEPTH, GenomeRow, Rec, Rows

#: ``PRAGMA user_version`` of the layout; other files are refused.
SCHEMA_VERSION = 4

CHUNK = 500  # ids per IN (...)

FUZZY_CANDIDATES = 600  # names re-ranked per query
FUZZY_WORDS = 1000  # vocabulary words weighed per query word
FUZZY_WORD_CUTOFF = 0.7  # lowest similarity of a corrected word
FUZZY_CUTOFF = 0.7  # lowest similarity of a hit
FUZZY_SHORT = 6  # words up to this length also try every single-character edit
SUBSTRING_WORDS = 2000  # vocabulary words a substring search may expand a word to
_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"

_local = threading.local()


def connect(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """This thread's read-only connection to ``path``."""
    path = Path(path)
    try:
        identity = path.stat().st_ino
    except OSError as error:
        raise FileNotFoundError(f"taxonomy file {path} not found") from error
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
    if version != SCHEMA_VERSION:
        db.close()
        raise ValueError(f"{path} is not an omnitax file of this version (layout {version}, expected {SCHEMA_VERSION})")
    connections[path] = (identity, db)
    return db


_COLUMNS = ("id", "kind", "version", "sources", "built", "fuzzy", "nodes", "names", "aliases", "genomes")


def list_taxonomies(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """The taxonomies of a file: id, label, kind, version, sources, built, fuzzy, nodes, names,
    aliases, genomes."""
    rows = connect(path).execute(f"SELECT {', '.join(_COLUMNS)} FROM taxonomy ORDER BY kind, id").fetchall()
    return [
        {**dict(zip(_COLUMNS, r, strict=True)), "label": f"{r[1]}:{r[2]}" if r[2] else r[1], "sources": json.loads(r[3]), "fuzzy": bool(r[5])}
        for r in rows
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


class SqliteStore:
    def __init__(self, path: str | os.PathLike[str], taxonomy: str | None = None) -> None:
        self.path = Path(path)
        entry = pick(list_taxonomies(self.path), taxonomy, f"in {self.path}")
        self.id, self.kind, self.version, self.sources, self.fuzzy = (entry[k] for k in ("id", "kind", "version", "sources", "fuzzy"))

    @property
    def _db(self) -> sqlite3.Connection:
        return connect(self.path)

    def close(self) -> None:
        """Close the calling thread's connection (other threads keep theirs)."""
        if entry := _local.__dict__.setdefault("connections", {}).pop(self.path, None):
            entry[1].close()

    @cached_property
    def _attrs(self) -> dict[int, Any]:
        rows = self._db.execute("SELECT id, json FROM attrs WHERE taxonomy = ?", (self.id,))
        return {i: MappingProxyType(json.loads(text)) for i, text in rows}

    @cached_property
    def meta(self) -> Mapping[str, object]:
        return json.loads(self._db.execute("SELECT meta FROM taxonomy WHERE id = ?", (self.id,)).fetchone()[0])

    def _rec(self, row: Sequence[Any]) -> Rec:
        return Rec(row[0], row[1], row[2], row[3], self._attrs[row[4]] if row[4] else EMPTY)

    def _in(self, sql: str, keys: Iterable[Any]) -> Iterator[tuple]:
        """The rows of ``sql`` (``... WHERE taxonomy = ? AND col IN ({marks})``) for ``keys``, a chunk at a time."""
        for chunk in batched(keys, CHUNK):
            yield from self._db.execute(sql.format(marks=",".join("?" * len(chunk))), [self.id, *chunk])

    _NODE = "SELECT n.id, n.parent, n.rank, n.name, n.attrs FROM node n"

    def _fetch(self, ids: Iterable[str]) -> dict[str, Rec]:
        return {row[0]: self._rec(row) for row in self._in(f"{self._NODE} WHERE n.taxonomy = ? AND n.id IN ({{marks}})", ids)}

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
        sql = "SELECT n.parent, n.id, n.parent, n.rank, n.name, n.attrs FROM node n INDEXED BY node_by_parent WHERE n.taxonomy = ? AND n.parent IN ({marks})"
        for row in self._in(sql, sorted({rec.id for rec in start.values()})):
            kids.setdefault(row[0], []).append(self._rec(row[1:]))
        return {asked: kids[rec.id] for asked, rec in start.items() if rec.id in kids}

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        start = self.nodes(ids)
        names: dict[str, list[tuple[str, str]]] = {}
        for node, name, cls in self._in("SELECT node, name, class FROM name WHERE taxonomy = ? AND node IN ({marks}) ORDER BY id", sorted({rec.id for rec in start.values()})):
            names.setdefault(node, []).append((name, cls))
        return {asked: names.get(rec.id, []) for asked, rec in start.items()}

    def genomes(self, bases: Sequence[str]) -> dict[str, list[GenomeRow]]:
        found: dict[str, list[GenomeRow]] = {}
        for base, *row in self._in("SELECT base, accession, node, organism FROM genome WHERE taxonomy = ? AND base IN ({marks}) ORDER BY accession", bases):
            found.setdefault(base, []).append(GenomeRow(*row))
        return found

    def of_rank(self, rank: str) -> Iterator[Rec]:
        for row in self._db.execute(f"{self._NODE} WHERE n.taxonomy = ? AND n.rank = ?", (self.id, rank)):
            yield self._rec(row)

    def genomes_under(self, id: str, limit: int | None = None) -> dict[str, str]:
        """``limit``: stop at the first level of the subtree that makes more genomes than that."""
        if not (start := self.nodes([id])):
            return {}
        keys, level = {}, [start[id].id]
        while level and (limit is None or len(keys) <= limit):  # one query per level: the planner is not trusted with a recursive join
            keys.update(self._in("SELECT accession, node FROM genome WHERE taxonomy = ? AND node IN ({marks})", level))
            level = [i for (i,) in self._in("SELECT id FROM node INDEXED BY node_by_parent WHERE taxonomy = ? AND parent IN ({marks})", level)]
        return keys

    # -- search -------------------------------------------------------------

    def search(self, text: str, rank: str | None, match: str, limit: int) -> list[Rec]:
        text = text.lower().strip()
        select = self._NODE.replace("FROM node n", "FROM name m JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node")
        where = "WHERE m.taxonomy = ?" + (" AND n.rank = ?" if rank else "")
        extra = [self.id, *([rank] if rank else [])]
        if match == "exact":
            sql, params = f"{select} {where} AND m.lc = ? ORDER BY m.id", [*extra, text]
        else:  # names that start with the text; the exact ones come first among them
            upper = [text[:-1] + chr(ord(text[-1]) + 1)] if text else []
            sql = f"{select} {where} AND m.lc >= ?" + (" AND m.lc < ?" if text else "") + " ORDER BY m.lc, m.id"
            params = [*extra, text, *upper]
        found: dict[str, Rec] = {}
        for row in self._db.execute(sql, params):
            found.setdefault(row[0], self._rec(row))
            if len(found) >= limit:
                break
        if match == "substring" and len(found) < limit:
            for rec in self._substring(text, rank, limit * 5):
                found.setdefault(rec.id, rec)
        if match == "fuzzy" and len(found) < limit:
            for rec in self._fuzzy(text, rank, limit):
                found.setdefault(rec.id, rec)
        return list(found.values())[:limit]

    def _substring(self, text: str, rank: str | None, limit: int) -> list[Rec]:
        """Names that contain ``text``, shortest first.  The longest word of three letters or more narrows
        the candidates through the trigram index of the vocabulary (the words that contain it) and
        the word index (the names with those words); the whole text is then checked on the names (a
        scan, when no word is long enough or there is no index)."""
        t = self.id
        select = self._NODE.replace("FROM node n", "FROM name m JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node")
        words = [w for w in re.findall(r"[^\W_]+", text) if len(w) >= 3]
        sql, params = f"{select} WHERE m.taxonomy = ? AND instr(m.lc, ?) > 0" + (" AND n.rank = ?" if rank else ""), [t, text, *([rank] if rank else [])]
        if words and self.fuzzy:  # the longest word is the most selective; the check on the whole text follows
            word = max(words, key=len)
            found = [w for (w,) in self._db.execute(f"SELECT w FROM fw{t} WHERE id IN (SELECT rowid FROM fg{t} WHERE fg{t} MATCH ? LIMIT {SUBSTRING_WORDS})", (_phrases([word]),))]
            if not found:
                return []
            sql = f"{select} JOIN (SELECT rowid FROM ft{t} WHERE ft{t} MATCH ?) f ON f.rowid = m.id" + sql[len(select) :]
            params = [_phrases(found), *params]
        sql += " ORDER BY length(m.lc), n.id LIMIT ?"
        return [self._rec(r) for r in self._db.execute(sql, [*params, limit])]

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

    def _fuzzy(self, text: str, rank: str | None, limit: int) -> list[Rec]:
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
                "SELECT n.id, n.parent, n.rank, n.name, n.attrs, m.lc "
                f"FROM (SELECT rowid FROM ft{t} WHERE ft{t} MATCH ?) f JOIN name m ON m.id = f.rowid "
                "JOIN node n ON n.taxonomy = m.taxonomy AND n.id = m.node WHERE 1 " + ("AND n.rank = ? " if rank else "") + "ORDER BY abs(length(m.lc) - ?) LIMIT ?"
            )
            rows = self._db.execute(sql, [expression, *([rank] if rank else []), len(text), FUZZY_CANDIDATES]).fetchall()
            if rows or len(groups) == 1:
                break
        ordered = " ".join(sorted(words))
        scored: dict[str, tuple[float, Rec]] = {}
        for row in rows:
            lc = row[5]
            score = max(  # the same words in another order count as well
                difflib.SequenceMatcher(None, text, lc).ratio(),
                difflib.SequenceMatcher(None, ordered, " ".join(sorted(re.findall(r"[^\W_]+", lc)))).ratio(),
            )
            if score >= FUZZY_CUTOFF and score > scored.get(row[0], (0, None))[0]:
                scored[row[0]] = (score, self._rec(row))
        return [rec for _, rec in sorted(scored.values(), key=lambda s: -s[0])][:limit]

    # -- export -------------------------------------------------------------

    def rows(self) -> Rows:
        def query(sql: str) -> Iterator[Any]:
            yield from self._db.execute(sql, (self.id,))

        return Rows(
            (self._rec(r) for r in query("SELECT id, parent, rank, name, attrs FROM node WHERE taxonomy = ?")),
            query("SELECT node, name, class FROM name WHERE taxonomy = ? AND class != 'name' ORDER BY id"),
            query("SELECT old, new FROM alias WHERE taxonomy = ?"),
            (GenomeRow(*r) for r in query("SELECT accession, node, organism FROM genome WHERE taxonomy = ?")),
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
