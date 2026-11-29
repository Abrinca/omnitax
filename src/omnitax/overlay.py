"""Overlays: changes to a taxonomy, kept as data and applied again to every new version of it.

An overlay says how nodes *should be*, not what to do: a new id adds a node, an existing id changes it, so applying it twice, or its rows in
another order, gives the same taxonomy.  It is the format of the ``custom`` loader, in up to three tab-separated files with a header line
(blank lines and lines starting with ``#`` are ignored):

``nodes.tsv``
    ``id`` and ``parent`` (required), ``rank``, ``name``, ``parent_name`` (optional: the name the parent had when you wrote the row; a different one
    is an error, as when a taxid was reused) and any other column, which is an attribute of the node.  A blank cell of an existing node leaves
    it as it is; a new node is ``no rank`` and named by its id when the cells are blank, and needs a parent.
``links.tsv``
    ``key`` and ``node`` (required), ``kind`` (default ``genome``), ``name``, ``source`` (default ``overlay``, ``overlay/<kind>`` for another kind) and
    other columns as attributes.  A link of the same key and source in the taxonomy is replaced.
``remove.tsv``
    one id per line (an optional header ``id``).

See ``docs/guides/overlays.md``.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple

from .links import link_id, link_key
from .store import EMPTY, GENOME, MAX_ALIAS_HOPS, Link, Rec, Rows

log = logging.getLogger("omnitax")

NODES, LINKS, REMOVE, UNINFORMATIVE = "nodes.tsv", "links.tsv", "remove.tsv", "uninformative.tsv"
_MAX_PROBLEMS = 20


class OverlayError(ValueError):
    """An overlay that cannot be applied: every problem found, with the file and line of the row."""


class OverlayNode(NamedTuple):
    id: str
    parent: str | None  # "": not given; None: a root (data only)
    rank: str
    name: str
    parent_name: str
    attrs: dict[str, Any]
    where: str


class OverlayLink(NamedTuple):
    key: str
    node: str
    kind: str
    name: str
    source: str
    attrs: dict[str, Any]
    where: str


class Overlay(NamedTuple):
    nodes: tuple[OverlayNode, ...]
    links: tuple[OverlayLink, ...]
    remove: tuple[tuple[str, str], ...]  # (id, where)
    uninformative: tuple[tuple[str, str], ...]  # (id, where): nodes whose members say nothing, added to the taxonomy's own (``meta["uninformative"]``)
    files: tuple[Path, ...]


def _not_a_number(constant: str) -> float:
    raise ValueError(constant)


def _value(text: str) -> Any:
    """An attribute value: a JSON scalar when it is one (``11``, ``true``, ``2.5``), else the text (``NaN`` and ``Infinity`` are text)."""
    try:
        value = json.loads(text, parse_constant=_not_a_number)
    except ValueError:
        return text
    if isinstance(value, float) and not math.isfinite(value):  # 1e999
        return text
    return value if isinstance(value, bool | int | float | str) else text


def _read(path: Path) -> list[str]:
    """The lines of an overlay file (UTF-8, a byte order mark is ignored)."""
    try:
        return path.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError as error:
        raise OverlayError(f"{path} is not UTF-8 text: {error}") from error


def _table(path: Path, required: Sequence[str]) -> list[tuple[dict[str, str], str]]:
    """The rows of an overlay file, each as ``{column: cell}`` with where it is; blank cells are left out."""
    lines = [(n, line.rstrip("\r\n")) for n, line in enumerate(_read(path), 1)]
    lines = [(n, line) for n, line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return []
    header = [h.strip() for h in lines[0][1].split("\t")]
    if missing := [c for c in required if c not in header]:
        raise OverlayError(f"{path}: the header needs the columns {', '.join(required)} (no {', '.join(missing)}); it has {', '.join(header)}")
    return [({h: c.strip() for h, c in zip(header, line.split("\t"), strict=False) if c.strip()}, f"{path.name}:{n}") for n, line in lines[1:]]


def _files(paths: str | os.PathLike[str] | Sequence[str | os.PathLike[str]]) -> list[Path]:
    """The overlay files of ``paths``: a directory has ``nodes.tsv``, ``links.tsv`` and ``remove.tsv`` (the ones it has), a file is named like one (or ends so)."""
    found: list[Path] = []
    for given in [paths] if isinstance(paths, str | os.PathLike) else paths:
        path = Path(given)
        if path.is_dir():
            found += [path / name for name in (NODES, LINKS, REMOVE, UNINFORMATIVE) if (path / name).is_file()]
            if not any(f.parent == path for f in found):
                raise OverlayError(f"{path} has none of {NODES}, {LINKS}, {REMOVE}, {UNINFORMATIVE}")
        elif path.is_file() and path.name.endswith((NODES, LINKS, REMOVE, UNINFORMATIVE)):
            found.append(path)
        else:
            raise OverlayError(f"{path} is no overlay: a directory with {NODES}, {LINKS}, {REMOVE} or {UNINFORMATIVE}, or a file named so")
    return found


_NODE_KEYS = ("id", "parent", "rank", "name", "parent_name")
_LINK_KEYS = ("key", "node", "kind", "name", "source")


def _node(row: Mapping[str, Any], where: str, value: Callable[[Any], Any] = lambda v: v) -> OverlayNode:
    """A node of ``{column: cell}``; a ``parent`` of ``None`` (data only: a file's blank cell leaves the parent as it is) makes a root."""
    if row.get("id") is None or not str(row["id"]).strip():
        raise OverlayError(f"{where}: no id")
    parent = row.get("parent", "")
    return OverlayNode(str(row["id"]), parent if parent is None else str(parent), row.get("rank", ""), row.get("name", ""), row.get("parent_name", ""), {k: value(v) for k, v in row.items() if k not in _NODE_KEYS}, where)


def _link(row: Mapping[str, Any], where: str, value: Callable[[Any], Any] = lambda v: v) -> OverlayLink:
    if any(row.get(k) is None or not str(row[k]).strip() for k in ("key", "node")):
        raise OverlayError(f"{where}: a link needs a key and a node")
    kind = row.get("kind", GENOME)
    return OverlayLink(str(row["key"]), str(row["node"]), kind, row.get("name", ""), row.get("source", "overlay" if kind == GENOME else f"overlay/{kind}"), {k: value(v) for k, v in row.items() if k not in _LINK_KEYS}, where)


def _overlay(nodes: list[OverlayNode], links: list[OverlayLink], remove: list[tuple[str, str]], uninformative: list[tuple[str, str]], files: Sequence[Path]) -> Overlay:
    for what, ids in (("a node", [n.id for n in nodes]), ("a link", [(link_key(link.kind, link.key), link.source) for link in links]), ("a removal", [i for i, _ in remove]), ("an uninformative node", [i for i, _ in uninformative])):
        if twice := sorted(str(i) for i, n in Counter(ids).items() if n > 1):
            raise OverlayError(f"{what} is listed twice in the overlay: {', '.join(twice[:5])}")
    if both := sorted({n.id for n in nodes} & {i for i, _ in remove}):
        raise OverlayError(f"a node is both in {NODES} and removed: {', '.join(both[:5])} (an overlay says how nodes should be: either they are, or they are not)")
    return Overlay(tuple(nodes), tuple(links), tuple(remove), tuple(uninformative), tuple(files))


def from_data(nodes: Iterable[Mapping[str, Any]] = (), links: Iterable[Mapping[str, Any]] = (), remove: Iterable[str] = (), uninformative: Iterable[str] = ()) -> Overlay:
    """An overlay of Python data: the rows of ``nodes.tsv`` and ``links.tsv`` as mappings (attributes are the other keys, and keep their types), the ids to remove."""
    return _overlay([_node(r, f"nodes[{i}]") for i, r in enumerate(nodes)], [_link(r, f"links[{i}]") for i, r in enumerate(links)], [(str(i), f"remove[{n}]") for n, i in enumerate(remove)], [(str(i), f"uninformative[{n}]") for n, i in enumerate(uninformative)], ())


def read_overlay(paths: str | os.PathLike[str] | Sequence[str | os.PathLike[str]]) -> Overlay:
    """The overlay of a directory, or of files named ``nodes.tsv``, ``links.tsv``, ``remove.tsv`` (or ending so)."""
    nodes: list[OverlayNode] = []
    links: list[OverlayLink] = []
    remove: list[tuple[str, str]] = []
    uninformative: list[tuple[str, str]] = []
    files = _files(paths)
    for path in files:
        if path.name.endswith(NODES):
            nodes += [_node(r, where, _value) for r, where in _table(path, ("id", "parent"))]
        elif path.name.endswith(LINKS):
            links += [_link(r, where, _value) for r, where in _table(path, ("key", "node"))]
        else:  # one id per line: the nodes to remove, or the uninformative ones
            into = uninformative if path.name.endswith(UNINFORMATIVE) else remove
            lines = [(n, line.split("\t")[0].strip()) for n, line in enumerate(_read(path), 1)]
            lines = [(n, id) for n, id in lines if id and not id.startswith("#")]
            into += [(id, f"{path.name}:{n}") for i, (n, id) in enumerate(lines) if not (i == 0 and id == "id")]  # the first line may be the header
    return _overlay(nodes, links, remove, uninformative, files)


class _Check:
    """What is wrong with an overlay, found before anything is built."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def add(self, where: str, text: str) -> None:
        self.problems.append(f"{where}: {text}")

    def raise_any(self) -> None:
        if self.problems:
            more = len(self.problems) - _MAX_PROBLEMS
            raise OverlayError("the overlay cannot be applied:\n  " + "\n  ".join(self.problems[:_MAX_PROBLEMS]) + (f"\n  ... and {more} more" if more > 0 else ""))


def _followed(id: str, is_node: Callable[[str], bool], aliases: Mapping[str, str | None]) -> str | None:
    """``id`` itself if it is a node, else the node it was merged into (through merges), else ``None``."""
    for _ in range(MAX_ALIAS_HOPS + 1):
        if is_node(id):
            return id
        if aliases.get(id) is None:
            return None
        id = aliases[id]  # type: ignore[assignment]
    return None


class _Apply:
    """One overlay on the nodes and aliases of a taxonomy: stages every change, checks them all, and only then lets them through."""

    def __init__(self, rows: Rows, overlay: Overlay, kinds: Mapping[str, str] = {}) -> None:
        self.rows, self.overlay, self.check = rows, overlay, _Check()
        self.kinds = dict(kinds)  # the kind of the keys of each link source the base has
        self.nodes = {rec.id: rec for rec in rows.nodes}
        self.aliases = list(rows.aliases)
        self.alias_of = dict(self.aliases)
        self.numbers = 2 * sum(i.isascii() and i.isdigit() for i in self.nodes) > len(self.nodes)  # the ids of this taxonomy are numbers (NCBI): new ones are not
        self.removed: set[str] = set()
        self.changed: list[tuple[str, str, str]] = []  # (where, id, what) of the nodes of the taxonomy the overlay changes
        for id, where in overlay.remove:
            if id in self.nodes:
                self.removed.add(id)
            else:
                log.warning("%s: %s is no node (removed already?)", where, id)
        self.new = {n.id for n in overlay.nodes if n.id not in self.nodes}
        self.added = {n.id: n.name or n.id for n in overlay.nodes if n.id in self.new}

    def parent(self, row: OverlayNode) -> str | None:
        """The node ``row`` hangs from: its parent, or the node the parent was merged into; ``None`` (and a problem) when there is none."""
        nodes, parent = self.nodes, row.parent
        if parent in self.removed:
            self.check.add(row.where, f"the parent {parent} is removed by the overlay")
            return None
        if parent in nodes or parent in self.new:
            found = parent
        elif (found := _followed(parent, lambda i: i in nodes or i in self.new, self.alias_of)) is not None and parent in self.alias_of:
            log.info("%s: the parent %s was merged into %s", row.where, parent, found)
        else:
            self.check.add(row.where, f"the parent {parent} is {'deleted' if parent in self.alias_of else 'unknown'}")
            return None
        called = self.added[found] if found in self.new else nodes[found].name  # (a node added by the overlay is called what its row says)
        if row.parent_name and called != row.parent_name:
            self.check.add(row.where, f"the parent {found} is called {called!r} here, not {row.parent_name!r} (was the id reused?)")
        return found

    def add(self, row: OverlayNode) -> Rec:
        if row.id in self.alias_of:
            self.check.add(row.where, f"the id {row.id} is a {'merged' if self.alias_of[row.id] else 'deleted'} id of this taxonomy")
        elif self.numbers and row.id.isascii() and row.id.isdigit():
            self.check.add(row.where, f"the new id {row.id} is a number, which are NCBI's: use an id of your own such as <slug>:{row.id}")
        if row.parent == "":
            self.check.add(row.where, f"the new node {row.id} needs a parent")
        return Rec(row.id, self.parent(row) if row.parent else None, row.rank or "no rank", row.name or row.id, row.attrs or EMPTY)

    def change(self, row: OverlayNode, old: Rec) -> Rec:
        before = None if old.parent in (None, old.id) else old.parent
        parent = self.parent(row) if row.parent else before if row.parent == "" else None
        rec = Rec(row.id, parent, row.rank or old.rank, row.name or old.name, {**old.attrs, **row.attrs} if row.attrs else old.attrs)
        changes = [f"{what} {a!r} -> {b!r}" for what, a, b in (("parent", before, parent), ("rank", old.rank, rec.rank), ("name", old.name, rec.name)) if a != b]
        changes += [f"{k} {old.attrs.get(k)!r} -> {v!r}" for k, v in row.attrs.items() if old.attrs.get(k) != v]
        if changes:
            self.changed.append((row.where, row.id, "; ".join(changes)))
        return rec

    def cycles(self, staged: Iterable[str]) -> None:
        """No node the overlay added or changed may be its own ancestor."""
        for id in staged:
            seen, at = set(), id
            while at in self.nodes and at not in self.removed and self.nodes[at].parent not in (None, at):  # a root is its own parent in NCBI's files
                if at in seen:
                    self.check.add(next(n.where for n in self.overlay.nodes if n.id == id), f"{id} would be its own ancestor")
                    break
                seen.add(at)
                at = self.nodes[at].parent  # type: ignore[assignment]

    def orphans(self) -> None:
        """A node that is removed must not leave children behind: they are removed too, or given another parent (nothing moves silently)."""
        left = [rec.id for rec in self.nodes.values() if rec.parent in self.removed and rec.id not in self.removed]
        if left:
            more = "..." if len(left) > 5 else ""
            self.check.add(self.overlay.remove[0][1], f"removing a node leaves its children without a parent: {', '.join(left[:5])}{more} (remove them too, or give them another parent in {NODES})")

    def links(self) -> list[Link]:
        found: list[Link] = []
        kinds = self.kinds
        for link in self.overlay.links:
            node = _followed(link.node, self.nodes.__contains__, self.alias_of)
            if node is None:
                why = "removed" if link.node in self.removed else "deleted" if link.node in self.alias_of else "unknown"
                self.check.add(link.where, f"the node {link.node} of the link {link.key} is {why}")
            else:
                if node != link.node:
                    log.info("%s: the node %s of the link %s was merged into %s", link.where, link.node, link.key, node)
                found.append(Link(link.key, node, link.name or None, link.source, link.kind, link.attrs or None))
            if kinds.setdefault(link.source, link.kind) != link.kind:
                self.check.add(link.where, f"the source {link.source} has links of two kinds ({kinds[link.source]}, {link.kind}): give them a source each")
        return found

    def report_changes(self) -> None:
        """One warning for all the nodes of the taxonomy the overlay changes (a few examples; every one at DEBUG)."""
        if self.changed:
            examples = "; ".join(f"{id}: {what}" for _, id, what in self.changed[:3])
            log.warning("the overlay changes %s of the taxonomy's own nodes (%s%s)", f"{len(self.changed):,}", examples, ", ..." if len(self.changed) > 3 else "")
            for where, id, what in self.changed:
                log.debug("%s: the overlay changes the node %s of the taxonomy: %s", where, id, what)

    def meta(self) -> Mapping[str, object]:
        """The taxonomy's metadata with the overlay's uninformative nodes added to its own (they must be nodes, merged ids are followed)."""
        if not self.overlay.uninformative and not self.removed:
            return self.rows.meta
        found = [i for i in self.rows.meta.get("uninformative", ()) if i in self.nodes]  # type: ignore[attr-defined]
        for id, where in self.overlay.uninformative:
            node = _followed(id, lambda i: i in self.nodes, self.alias_of)
            if node is None:
                self.check.add(where, f"the uninformative node {id} is {'deleted' if id in self.alias_of else 'unknown'}")
            elif node not in found:
                found.append(node)
        return {**self.rows.meta, "uninformative": found} if found or "uninformative" in self.rows.meta else self.rows.meta

    def run(self) -> Rows:
        staged = {row.id: self.add(row) if row.id in self.new else self.change(row, self.nodes[row.id]) for row in self.overlay.nodes}
        self.nodes.update(staged)
        self.cycles(staged)
        self.orphans()
        for id in self.removed:
            del self.nodes[id]
        links = self.links()
        meta = self.meta()
        self.check.raise_any()
        self.report_changes()
        replaced = {link_id(link) for link in links}
        base = self.rows.links if not replaced else (row for row in self.rows.links if link_id(row) not in replaced)
        names = self.rows.names if not self.removed else (n for n in self.rows.names if n[0] not in self.removed)
        aliases = [(old, None if new in self.removed else new) for old, new in self.aliases]  # the merged ids of a removed node are deleted
        return Rows(list(self.nodes.values()), names, aliases, chain(base, links), meta)


def apply_overlay(rows: Rows, overlay: Overlay, kinds: Mapping[str, str] = {}) -> Rows:
    """``rows`` with the ``overlay`` applied.  Everything that can be wrong (see :class:`OverlayError`) is found first, with the base's nodes
    and aliases in memory; the names and links of the base stay streams.  Changes to nodes the base has are logged as warnings.  ``kinds``: the
    kind of the keys of each link source of the base, when known (a link of another kind under such a source is an error)."""
    return _Apply(rows, overlay, kinds).run()


def overlay_entries(overlay: Overlay) -> list[dict]:
    """The files of an overlay as entries of ``Taxonomy.provenance["files"]``, told from the source files by ``"role": "overlay"``."""
    from ._download import hash_file

    entries = []
    for path in overlay.files:
        size, sha, _ = hash_file(path)
        entries.append({"source": str(path.resolve()), "size": size, "sha256": sha, "verified": None, "role": "overlay"})
    return entries


def apply_all(rows: Rows, overlays: Iterable[str | os.PathLike[str] | Sequence[str | os.PathLike[str]]], kinds: dict[str, str] | None = None) -> tuple[Rows, list[dict]]:
    """``rows`` with each of ``overlays`` applied in turn (a directory, or files, each), and the entries for their files; ``kinds`` as for :func:`apply_overlay` (a ``dict``: the sources of the overlays are added to it)."""
    entries: list[dict] = []
    kinds = {} if kinds is None else kinds
    for item in overlays:
        overlay = read_overlay(item)
        rows = apply_overlay(rows, overlay, kinds)
        kinds.update((link.source, link.kind) for link in overlay.links)
        entries += overlay_entries(overlay)
    return rows, entries
