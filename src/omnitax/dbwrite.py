"""Writing taxonomies into a SQLite file (read by :mod:`omnitax.sqlite`).

One file holds any number of taxonomies, each addressed by ``kind:version``.  Every table is keyed by the row id of its ``taxonomy``.  **A file is never
modified in place**: every write (a new file, a taxonomy added or replaced, ``save``) copies the file aside (``FILE.PID.RANDOM.part``; nothing for a new file),
writes into the copy in one transaction, flushes it and renames it over ``FILE``.  A file at rest is an ordinary rollback-journal SQLite file, and a reader that
has the old one reads a complete file for as long as it likes.  Writes into one directory take turns; a write that is killed leaves ``FILE`` as it was.
"""

from __future__ import annotations

import contextlib
import fcntl
import glob
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import time
from array import array
from collections.abc import Iterable, Iterator, Mapping
from itertools import batched, count
from pathlib import Path

from . import __version__
from .links import checked_links, split_key
from .names import normalize
from .schema import INDEXES, LAYOUT, TABLES, TRIGRAM_INDEX, WORD_INDEX
from .sqlite import CHUNK, _entries, _open, check_file
from .store import GTDB_RANKS, MAX_ALIAS_HOPS, Link, Rows

log = logging.getLogger("omnitax")  # the library adds no handler; the command line does

#: Name classes the word index leaves out (NCBI's authorities: "Name Author, 1870"), so only exact searches
#: and searches that ask for them by ``classes`` find them.
NOT_INDEXED = ("authority",)

#: How good a name class is (smaller: better; the node's own name is ``name``; any other class is 1).
#: Authorities ("Name Author, 1870") only match exactly: they are noise for autocomplete.
CLASS_RANK = {"name": 0, "includes": 2, "in-part": 2, "type material": 2, "authority": 3}
NONSTANDARD = 1024  # the weight of a rank that is not standard in name_pref: above any length


def name_pref(lc: str, name_class: str, rank: str) -> int:
    """How good a name is, whatever the query (smaller is better): the class (:data:`CLASS_RANK`: a node's own
    name, then synonyms and common names, then ``includes`` and the like), then whether the node has a standard
    rank, then the length.  A file keeps the names of a taxonomy sorted by this, then ``lc``, the node id and the order the names came in."""
    return name_pref_of(lc, name_class) + (rank not in GTDB_RANKS) * NONSTANDARD


def name_pref_of(lc: str, name_class: str) -> int:
    """:func:`name_pref` without the rank (the part a database can add itself: ``NONSTANDARD`` for a rank that is not standard)."""
    return CLASS_RANK.get(name_class, 1) * 2 * NONSTANDARD + min(len(lc), NONSTANDARD - 1)


def number_tree(pairs: Iterable[tuple[str, str | None]]) -> tuple[list[str], array]:
    """Nested intervals for a forest given as ``(id, parent)`` in the order of ``id``: the ids in pre-order
    (children in the order of ``id``), and for each the size of its subtree.  A node's ``left`` is its position
    (1 for the first) and its ``right`` is ``left + size - 1``, so a node is in the subtree of another exactly
    when its ``left`` is between theirs.  A parent that is no node makes a root; nodes that no root reaches (they are in a cycle or below one) are left out."""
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


# the order of node ids that tie: ids of digits (up to 18) by number (``9`` before ``10``), then the others as text
_DIGITS = "(s.node != '' AND s.node NOT GLOB '*[^0-9]*' AND length(s.node) <= 18)"
_NODE_ORDER = f"NOT {_DIGITS}, CASE WHEN {_DIGITS} THEN CAST(s.node AS INTEGER) END, s.node"
_STANDARD = ",".join(f"'{r}'" for r in GTDB_RANKS)
BATCH = 50_000
EXAMPLES = 5  # how many ids a message names


def scratch_name(path: Path) -> Path:
    """A name next to ``path`` for the file that is written aside and then renamed: its own, so that no two builds of one path meet."""
    return path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.part")


def _alive(part: Path) -> bool:
    """Whether the process whose PID is in the name of a ``.part`` (``FILE.PID.RANDOM.part``) is running."""
    try:
        os.kill(int(part.name.split(".")[-3]), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, IndexError):
        pass
    return True


def _state(path: Path) -> tuple | None:
    """What identifies the file at ``path`` as it is (``None``: there is none)."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextlib.contextmanager
def aside(path: Path) -> Iterator[Path]:
    """The ``.part`` file to write a new ``path`` into, for as long as the ``with`` lasts.  Writes into one directory take turns (an exclusive ``flock`` on the
    directory, which leaves no file behind and is gone with the process: a second writer says that it waits, waits, and then builds on what the first published;
    where the file system has no ``flock`` the writes are not serialised, and a warning says so).  ``path`` is refused (``StaleFile``) when SQLite would not
    leave it as it is (see :func:`omnitax.sqlite.check_file`), before the part is made and again before the rename, and so is a ``path`` that another program
    changed during the build.  When the block ends without an error the part is flushed, given the mode of the file it replaces and renamed over ``path``;
    after an error (also a kill) ``path`` is as it was.  ``path`` is the real one (the caller resolves a symlink: the rename must replace the file that it points at)."""
    check_file(path)  # (first: a file that is refused is refused in a directory that cannot be written too)
    if not os.access(path.parent, os.W_OK):
        raise PermissionError(f"directory {path.parent} is not writable: a build writes a new file there and renames it over {path.name}")
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        waited = False
        while True:
            try:
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not waited:
                    log.warning("waiting for another omnitax build in %s", path.parent)
                    waited = True
                time.sleep(0.05)
            except OSError as error:  # no flock here (some network file systems)
                log.warning("cannot lock %s (%s): concurrent builds into it are not serialised", path.parent, error)
                break
        for stale in path.parent.glob(glob.escape(path.name) + ".*.part"):  # (the part of a writer that was killed; one of a running writer has its PID in its name)
            if not _alive(stale):
                stale.unlink(missing_ok=True)
        check_file(path)
        before, part = _state(path), scratch_name(path)
        try:
            yield part
            check_file(path)
            if _state(path) != before:
                raise RuntimeError(f"{path} was changed by another program during the build: it is left as it is, and nothing of this build is written")
            descriptor = os.open(part, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            if before:
                part.chmod(stat.S_IMODE(path.stat().st_mode))  # (the owner cannot be given to a file without privileges: it is the writer's)
            os.replace(part, path)
            os.fsync(directory)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
    finally:
        os.close(directory)  # (and with it the lock)


def _examples(ids: Iterable[str]) -> str:
    shown = list(ids)
    return ", ".join(map(repr, shown[:EXAMPLES])) + (f" and {len(shown) - EXAMPLES:,} more" if len(shown) > EXAMPLES else "")


def _run(db: sqlite3.Connection, script: str) -> None:
    """``executescript`` without its implicit COMMIT (we are inside a transaction).  Comments (which may hold a ``;``) are dropped."""
    for statement in re.sub(r"--[^\n]*", "", script).split(";"):
        if statement.strip():
            db.execute(statement)


def _word_index(db: sqlite3.Connection, tid: int) -> None:
    _run(db, WORD_INDEX.format(t=tid, skip=",".join(f"'{c}'" for c in NOT_INDEXED)))


def trigram_index(db: sqlite3.Connection, tid: int) -> None:
    _run(db, TRIGRAM_INDEX.format(t=tid))


def _cycles(rows: list[tuple[str, str | None]], reached: set[str]) -> str:
    """A few of the cycles that keep nodes from the roots, as ``'a' -> 'b' -> 'a'``."""
    parent = dict(rows)
    done: set[str] = set()  # nodes walked already
    found: list[str] = []
    for start in (i for i, _ in rows if i not in reached):
        walk: dict[str, None] = {}
        node = start
        while node not in done and node not in walk:  # an unreached node's parent is a node and is unreached too: the walk ends in a cycle
            walk[node] = None
            node = parent[node]  # type: ignore[assignment]
        if node in walk:
            cycle = [node]
            while (step := parent[cycle[-1]]) != node:
                cycle.append(step)  # type: ignore[arg-type]
            found.append(" -> ".join(map(repr, [*cycle, node])))
        done.update(walk)
        if len(found) == EXAMPLES:
            break
    return "; ".join(found)


#: How many roots a taxonomy of each kind has when it is right: GTDB, SILVA and Greengenes get one above their top nodes, NCBI and OTT one
#: top node.  A build that finds another number warns (an overlay can change it on purpose: that is not refused).  Kinds not listed are not checked.
EXPECTED_ROOTS = {"ncbi": 1, "ott": 1, "gtdb": 1, "silva": 1, "greengenes": 1}


def _number_nodes(db: sqlite3.Connection, tid: int) -> list[str]:
    """The nested intervals of the tree (see :func:`number_tree`) and the roots.  A tree has no cycles, and a parent that is no node makes a
    root (logged): the roots are the nodes without a parent and those."""
    rows = db.execute("SELECT id, parent FROM node WHERE taxonomy = ? ORDER BY id", (tid,)).fetchall()
    order, size = number_tree(rows)
    if len(order) < len(rows):
        reached = set(order)
        raise ValueError(f"the tree has a cycle (parents that never reach a root; {len(rows) - len(order):,} nodes are in one or below one), for example {_cycles(rows, reached)}")
    known = {i for i, _ in rows}
    dangling = [(i, p) for i, p in rows if p is not None and p not in known]
    if dangling:
        log.warning("%s nodes have a parent that is no node and are roots: %s", f"{len(dangling):,}", ", ".join(f"{i!r} (parent {p!r})" for i, p in dangling[:EXAMPLES]))
    for batch in batched(enumerate(order), BATCH):
        db.executemany("UPDATE node SET lft = ?, rgt = ? WHERE taxonomy = ? AND id = ?", [(i + 1, i + size[i], tid, id) for i, id in batch])
    found = {i for i, p in rows if p is None} | {i for i, _ in dangling}
    return [i for i in order if i in found]  # tree order, as Store.roots()


def _check_roots(kind: str, roots: list[str]) -> None:
    expected = EXPECTED_ROOTS.get(kind.lower())
    if expected is not None and len(roots) != expected:
        log.warning("%s has %d roots, expected %d: %s", kind, len(roots), expected, ", ".join(repr(r) for r in roots[:EXAMPLES]))


def _drop(db: sqlite3.Connection, tid: int) -> None:
    for table in ("link", "link_source", "alias", "name", "name_class", "node", "attrs"):
        db.execute(f"DELETE FROM {table} WHERE taxonomy = ?", (tid,))
    for table in (f"ft{tid}", f"fg{tid}", f"fw{tid}", f"fv{tid}"):
        db.execute(f"DROP TABLE IF EXISTS {table}")
    db.execute("DELETE FROM taxonomy WHERE id = ?", (tid,))


def _replace(db: sqlite3.Connection, kind: str, version: str) -> bool:
    """Drop the taxonomy ``kind:version`` if the file has it, and say so (a warning when it had links, which only what the new rows bring replaces)."""
    found = db.execute("SELECT id FROM taxonomy WHERE kind = ? AND version = ?", (kind, version)).fetchall()
    for (old,) in found:
        had = db.execute("SELECT label, links FROM link_source WHERE taxonomy = ? ORDER BY id", (old,)).fetchall()
        what = f" (it had the links of {', '.join(f'{label}: {count:,}' for label, count in had)}; only what the new rows have is kept)" if had else ""
        log.log(logging.WARNING if had else logging.INFO, "replacing %s:%s%s (the file stays as it was if the write fails)", kind, version, what)
        _drop(db, old)
    return bool(found)


class _Attrs:
    """The attribute sets of nodes and links, one JSON document per distinct set (a row of ``attrs``, shared by whoever has it)."""

    def __init__(self) -> None:
        self.documents: dict[str, int] = {}
        self._known: dict[int, tuple[object, int]] = {}  # id(attrs) -> (attrs, row id): nodes share their dicts, so this skips the dump

    def of_node(self, attrs: Mapping[str, object]) -> int | None:
        if not attrs:
            return None
        if id(attrs) not in self._known:
            self._known[id(attrs)] = (attrs, self.of_link(attrs))
        return self._known[id(attrs)][1]

    def of_link(self, attrs: Mapping[str, object] | None) -> int | None:
        """The row id of a set (links have a dict each: found by its text, none kept)."""
        if not attrs:
            return None
        return self.documents.setdefault(json.dumps(dict(attrs), sort_keys=True), len(self.documents) + 1)

    def write(self, db: sqlite3.Connection, tid: int) -> None:
        db.executemany("INSERT INTO attrs VALUES (?,?,?)", [(tid, i, text) for text, i in self.documents.items()])


def _put(db: sqlite3.Connection, staged: list[tuple[tuple, tuple | None]]) -> None:
    db.executemany("INSERT INTO node (taxonomy, id, parent, rank, attrs) VALUES (?,?,?,?,?)", [row for row, _ in staged])
    db.executemany("INSERT INTO name_stage (taxonomy, node, name, class, lc, pref, rank) VALUES (?,?,?,?,?,?,?)", [name for _, name in staged if name])


def _repeats(db: sqlite3.Connection, tid: int, staged: list[tuple[tuple, tuple | None]]) -> list[tuple[tuple, tuple | None]]:
    """What of a batch of ``(node row, name row)`` is still to insert after one of its ids was found in the table.  A node may repeat as the
    same row (tables made of lineages list their ancestors again and again) and is inserted once; a repeat that differs is an error."""
    first: dict[str, tuple] = {}
    keep: list[tuple[tuple, tuple | None]] = []
    differ: list[str] = []
    for row, name in staged:
        key = (*row[2:], name[2] if name else None)  # parent, rank, attributes, name
        if row[1] not in first:
            first[row[1]] = key
            keep.append((row, name))
        elif first[row[1]] != key:
            differ.append(row[1])
    earlier: set[str] = set()  # the ids of the batches before
    for chunk in batched(first, CHUNK):
        marks = ",".join("?" * len(chunk))
        names = dict(db.execute(f"SELECT node, name FROM name_stage WHERE taxonomy = ? AND class = 'name' AND node IN ({marks})", [tid, *chunk]))
        for ident, parent, rank, attrs in db.execute(f"SELECT id, parent, rank, attrs FROM node WHERE taxonomy = ? AND id IN ({marks})", [tid, *chunk]):
            earlier.add(ident)
            if (parent, rank, attrs, names.get(ident)) != first[ident]:
                differ.append(ident)
    if differ:
        raise ValueError(f"node ids that appear twice with another parent, rank, name or attributes: {_examples(sorted(set(differ)))} (a node may repeat only as the same row)")
    return [(row, name) for row, name in keep if row[1] not in earlier]


def _insert_nodes(db: sqlite3.Connection, tid: int, rows: Rows, attrs: _Attrs) -> None:
    """Nodes in, and their own names staged (the nodes get them when the names are in)."""
    for batch in batched(rows.nodes, BATCH):
        staged: list[tuple[tuple, tuple | None]] = []
        for rec in batch:
            parent = rec.parent if rec.parent and rec.parent != rec.id else None
            name_row = None
            if rec.name:  # a node's own name is a row of name even when it has nothing to compare (the row is where the node gets its name)
                lc = normalize(rec.name)
                name_row = (tid, rec.id, rec.name, "name", lc, name_pref(lc, "name", rec.rank), rec.rank)
            staged.append(((tid, rec.id, parent, rec.rank, attrs.of_node(rec.attrs)), name_row))
        db.execute("SAVEPOINT batch")
        try:
            _put(db, staged)
        except sqlite3.IntegrityError:  # an id that is in the table already
            db.execute("ROLLBACK TO batch")
            _put(db, _repeats(db, tid, staged))
        db.execute("RELEASE batch")


def _sort_names(db: sqlite3.Connection, tid: int) -> None:
    """The names, staged in the order they came, into ``name`` in the order of their rank (the id is the rank), and
    the nodes to their own names.  Dangling parents become none: a node whose parent is no node is a root."""
    db.execute("INSERT INTO name_class (taxonomy, name, count) SELECT taxonomy, class, count(*) FROM name_stage WHERE taxonomy = ? GROUP BY class ORDER BY count(*) DESC", (tid,))
    db.execute(
        "INSERT INTO name (taxonomy, node, name, class, lc, rank) SELECT s.taxonomy, s.node, s.name, c.id, s.lc, s.rank FROM name_stage s "
        f"JOIN name_class c ON c.taxonomy = s.taxonomy AND c.name = s.class WHERE s.taxonomy = ? ORDER BY s.pref, s.lc, {_NODE_ORDER}, s.seq",
        (tid,),
    )
    db.execute("DELETE FROM name_stage WHERE taxonomy = ?", (tid,))
    _run(db, INDEXES["name"])  # a new file gets its indexes now that the names are in, the update below needs one
    db.execute(
        "UPDATE node SET name = (SELECT m.id FROM name m JOIN name_class c ON c.id = m.class AND c.name = 'name' WHERE m.taxonomy = node.taxonomy AND m.node = node.id) WHERE taxonomy = ?",
        (tid,),
    )
    db.execute("UPDATE node SET parent = NULL WHERE taxonomy = ? AND parent IS NOT NULL AND NOT EXISTS (SELECT 1 FROM node p WHERE p.taxonomy = node.taxonomy AND p.id = node.parent)", (tid,))


def _insert_links(db: sqlite3.Connection, tid: int, rows: Rows, attrs: _Attrs) -> dict[str, int]:
    """Links in, each source a row of ``link_source`` as it first appears; returns the ids by label, in that order."""
    ids: dict[str, int] = {}

    def source(link: Link) -> int:
        if link.source not in ids:
            ids[link.source] = db.execute("INSERT INTO link_source (taxonomy, label, kind) VALUES (?, ?, ?)", (tid, link.source, link.kind)).lastrowid
        return ids[link.source]

    seq = count()
    for batch in batched(checked_links(rows.links), BATCH):
        try:
            db.executemany("INSERT INTO link VALUES (?,?,?,?,?,?,?,?)", [(tid, g.key, source(g), split_key(g.kind, g.key)[0], g.node, g.name or None, attrs.of_link(g.attrs), next(seq)) for g in batch])
        except sqlite3.IntegrityError as error:
            raise ValueError("a source lists a key twice (every key may appear once per source)") from error
    for _ in range(MAX_ALIAS_HOPS):  # merged ids move to their replacement, a hop at a time (they may chain)
        moved = db.execute(
            "UPDATE link SET node = (SELECT new FROM alias WHERE alias.taxonomy = link.taxonomy AND alias.old = link.node) "
            "WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = link.taxonomy AND node.id = link.node) "
            "AND EXISTS (SELECT 1 FROM alias WHERE alias.taxonomy = link.taxonomy AND alias.old = link.node AND alias.new IS NOT NULL)",
            (tid,),
        ).rowcount
        if not moved:
            break
    db.execute("DELETE FROM link WHERE taxonomy = ? AND NOT EXISTS (SELECT 1 FROM node WHERE node.taxonomy = link.taxonomy AND node.id = link.node)", (tid,))  # unknown and deleted ids
    return ids


def _report_links(db: sqlite3.Connection, tid: int, ids: dict[str, int], provenance: Mapping[str, Mapping]) -> None:
    """The links of each source counted and its files recorded; the counts logged, and a warning for keys the sources
    put on different nodes."""
    counts = dict(db.execute("SELECT source, count(*) FROM link WHERE taxonomy = ? GROUP BY source", (tid,)).fetchall())
    for label, ident in ids.items():
        log.info("links from %s: %s", label, f"{counts.get(ident, 0):,}")
        db.execute("UPDATE link_source SET links = ?, provenance = ? WHERE id = ?", (counts.get(ident, 0), json.dumps(provenance.get(label, {})), ident))
    if len(ids) > 1:
        disagree = db.execute(
            "SELECT l.key, s.kind FROM link l JOIN link_source s ON s.id = l.source WHERE l.taxonomy = ? GROUP BY l.key, s.kind HAVING count(DISTINCT l.node) > 1", (tid,)
        ).fetchall()
        if disagree:
            log.warning("the sources disagree on the node of %s links (the first source wins in translations)", f"{len(disagree):,}")
            labels = {ident: label for label, ident in ids.items()}
            for key, kind in disagree[: 5 if log.isEnabledFor(logging.DEBUG) else 0]:
                rows = db.execute("SELECT l.source, l.node FROM link l JOIN link_source s ON s.id = l.source WHERE l.taxonomy = ? AND l.key = ? AND s.kind = ? ORDER BY l.source", (tid, key, kind))
                log.debug("disagreement: %s %s", key, ", ".join(f"{labels[source]}={node}" for source, node in rows))


def _summarize(db: sqlite3.Connection, tid: int, provenance: Mapping[str, object] | None) -> None:
    """What the taxonomy's row says about the rest: counts, ranks, the range of its names, its provenance."""
    counts = [db.execute(f"SELECT count(*) FROM {t} WHERE taxonomy = ?", (tid,)).fetchone()[0] for t in ("node", "name", "alias", "link")]
    ranks = dict(db.execute("SELECT rank, count(*) FROM node WHERE taxonomy = ? GROUP BY rank ORDER BY count(*) DESC", (tid,)).fetchall())
    first, last = db.execute("SELECT min(id), max(id) FROM name WHERE taxonomy = ?", (tid,)).fetchone()
    db.execute(
        "UPDATE taxonomy SET nodes=?, names=?, aliases=?, links=?, ranks=?, name_from=?, name_to=?, provenance=? WHERE id=?",
        (*counts, json.dumps(ranks), first, last, json.dumps({**{k: v for k, v in (provenance or {}).items() if k != "link_sources"}, "omnitax": __version__}), tid),  # the provenance now: streamed sources add their files as they end
    )


def _copy_of(path: Path, part: Path) -> None:
    """``part`` as a copy of the omnitax file ``path`` (``LayoutError`` for another file, ``StaleFile`` for one that is not at rest)."""
    _open(path).close()
    shutil.copyfile(path, part)


def write_taxonomy(
    path: str | os.PathLike[str],
    rows: Rows,
    kind: str,
    version: str | None = None,
    provenance: Mapping[str, object] | None = None,
    *,
    fuzzy: bool = True,
    seed: str | os.PathLike[str] | bool | None = None,
) -> dict:
    """Add ``rows`` to the file ``path`` as ``kind:version`` (replacing that taxonomy if it is
    there) and return its entry of :func:`omnitax.sqlite.list_taxonomies`.  ``provenance``: where the rows came from (the
    files, see :mod:`omnitax.loaders`); the version of omnitax that wrote the file is added.  ``fuzzy`` adds
    the trigram index of fuzzy and substring search (about a third of the size of a taxonomy of names).  ``seed``:
    ``None`` copies ``path`` if it exists; ``False`` writes a fresh file; a path copies that file into the part first
    (preserving its other taxonomies) before replacing ``kind:version`` and atomically renaming over ``path``.  A key listed
    twice by one source is a ``ValueError``, and so is a source of links of two kinds.  Progress goes to the ``omnitax`` logger (INFO)."""
    version = version or ""
    path = Path(path).resolve()  # (a symlink keeps pointing at the file that is replaced)
    if path.is_dir():
        raise IsADirectoryError(f"{path} is a directory: give the SQLite file to write")
    path.parent.mkdir(parents=True, exist_ok=True)
    with aside(path) as part:
        if seed is False:
            existing = False
        elif seed is not None and seed is not True:
            _copy_of(Path(seed).resolve(), part)
            existing = True
        else:
            existing = path.exists() and path.stat().st_size > 0  # (an empty file is a new one)
            if existing:
                _copy_of(path, part)
        db = sqlite3.connect(part, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous = OFF")  # nobody reads the part and a failure throws it away: no syncs
            db.execute("PRAGMA cache_size = -400000")
            if os.environ.get("OMNITAX_FOREIGN_KEYS"):  # the tests enforce the declared foreign keys; a build has no need to pay for it
                db.execute("PRAGMA foreign_keys = ON")
            if existing:  # the old taxonomy goes first and without a journal (which would keep all its pages in memory: NCBI is 1.2 GB)
                db.execute("PRAGMA journal_mode = OFF")
                db.execute("BEGIN")
                _replace(db, kind, version)
                db.execute("COMMIT")
            db.execute("PRAGMA journal_mode = MEMORY")  # (a rollback to a savepoint needs one)
            db.execute("BEGIN")
            _run(db, TABLES)
            db.execute("CREATE TEMP TABLE IF NOT EXISTS name_stage (seq INTEGER PRIMARY KEY, taxonomy INTEGER, node TEXT, name TEXT, class TEXT, lc TEXT, pref INTEGER, rank TEXT)")
            db.execute(f"PRAGMA user_version = {LAYOUT}")
            tid = db.execute(
                "INSERT INTO taxonomy (kind, version, built, fuzzy, meta) VALUES (?,?,?,?,?)",
                (kind, version, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), int(fuzzy), json.dumps(dict(rows.meta))),
            ).lastrowid
            log.info("nodes")
            attrs = _Attrs()
            _insert_nodes(db, tid, rows, attrs)
            log.info("tree")
            _check_roots(kind, _number_nodes(db, tid))
            _run(db, INDEXES["node"])
            log.info("names, aliases")
            for batch in batched(rows.names, BATCH):  # the names of nodes there are; the node tells the rank
                db.executemany(
                    "INSERT INTO name_stage (taxonomy, node, name, class, lc, pref, rank) "
                    f"SELECT ?, id, ?, ?, ?, ? + (rank NOT IN ({_STANDARD})) * {NONSTANDARD}, rank FROM node WHERE taxonomy = ? AND id = ?",
                    [(tid, name, cls, lc, name_pref_of(lc, cls), tid, n) for n, name, cls in batch if (lc := normalize(name))],
                )
            for batch in batched(rows.aliases, BATCH):
                db.executemany("INSERT OR REPLACE INTO alias VALUES (?,?,?)", [(tid, old, current) for old, current in batch])
            live = "EXISTS (SELECT 1 FROM node WHERE node.taxonomy = {t}.taxonomy AND node.id = {t}.{c})"
            db.execute(f"DELETE FROM alias WHERE taxonomy = ? AND {live.format(t='alias', c='old')}", (tid,))
            _sort_names(db, tid)
            log.info("links")
            _report_links(db, tid, _insert_links(db, tid, rows, attrs), (provenance or {}).get("link_sources", {}))
            _run(db, INDEXES["link"])
            attrs.write(db, tid)
            log.info("word index")
            _word_index(db, tid)
            if fuzzy:
                log.info("trigram index")
                trigram_index(db, tid)
            _summarize(db, tid, provenance)
            db.execute("COMMIT")
            (entry,) = _entries(db, kind, version)
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()
    log.info("wrote %s to %s: %s nodes, %s names, %s links", entry["label"], path, f"{entry['nodes']:,}", f"{entry['names']:,}", f"{entry['links']:,}")
    return entry
