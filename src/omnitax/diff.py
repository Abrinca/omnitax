"""``diff``: what changed between two versions of a taxonomy, streamed.

Both versions are read as the streams of nodes that :meth:`Store.rows <omnitax.store.Store.rows>` gives, in the order of their ids, and merged
like two sorted files: nothing of either is kept, whatever its size and wherever it lives (a file or a server).  Only the ids that are
in one version and not in the other, and the nodes whose parent changed, are collected, a batch at a time, to ask the *other* version what
they were (merged, deleted, an old alias, a merged parent): one :meth:`~omnitax.store.Store.nodes` or :meth:`~omnitax.store.Store.aliases`
request per batch.

The changes, one :class:`Change` each (a node can have several):

``new``
    an id that is a node in NEW and neither a node nor an alias in OLD.
``deleted``
    a node of OLD that is not a node in NEW and that NEW does not merge into another.  (A version that lists no deleted ids, such as
    GTDB's, shows every removed node so.)
``merged``
    a node of OLD that is not a node in NEW but an alias of one (``into``: the id it leads to in NEW, through chains of merges).
``renamed``, ``rank``
    a node of both with another scientific name, or another rank.
``parent``
    a node of both with another direct parent.  Only the direct parent: when a whole family moves, its own line says so, and not the line of every
    descendant whose lineage changed with it.  A parent that was merged in NEW into the new parent is no change.
``reused_merged``, ``reused_deleted``
    a **reused** id: one that is not a node in OLD but an alias there (merged into another node, or deleted), and a node in NEW.  The
    ``old`` of a ``reused_merged`` is the node it was merged into in OLD (named by ``into``), what the id *meant* in OLD; a deleted
    id has no recorded meaning, so ``reused_deleted`` does not say that it is another taxon (the taxid-changelog's author found
    that deleted NCBI ids usually came back for the same one).  This is NCBI's ``REUSE_MER`` and ``REUSE_DEL`` of the
    taxid-changelog, seen across two versions.  An id that was reused *between* the two versions and is a node in both, with a
    different name, is a ``renamed`` one: two versions cannot tell the difference.

Names are compared as they are, ranks and parents as the files have them (a loader has already read NCBI's ``superkingdom`` as ``domain``).
``attrs`` are not compared.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, NamedTuple

from .store import Rec

if TYPE_CHECKING:
    from .core import Taxonomy

BATCH = 5_000  # ids that wait for an answer of the other version at a time
CHANGES = ("new", "deleted", "merged", "renamed", "rank", "parent", "reused_merged", "reused_deleted")
COLUMNS = ("change", "id", "old_name", "new_name", "old_rank", "new_rank", "old_parent", "new_parent", "into")


class Change(NamedTuple):
    """One change: its kind (one of :data:`CHANGES`), the ``id``, the node as it was (``old``) and as it is (``new``; ``None`` where there is none)
    and, for the merges, the id merged ``into``."""

    change: str
    id: str
    old: Rec | None = None
    new: Rec | None = None
    into: str | None = None

    def row(self) -> list[str]:
        """The line of the table: :data:`COLUMNS`, empty where there is nothing."""
        old, new = self.old, self.new
        return [self.change, self.id, *(v or "" for v in (
            old and old.name, new and new.name, old and old.rank, new and new.rank, old and old.parent, new and new.parent, self.into))]


def _ordered(recs: Iterable[Rec], what: str) -> Iterator[Rec]:
    last = ""
    for rec in recs:
        if rec.id <= last:
            raise ValueError(f"the nodes of {what} do not come in the order of their ids ({rec.id!r} after {last!r}) or an id is repeated")
        last = rec.id
        yield rec


def _join(old: Iterable[Rec], new: Iterable[Rec]) -> Iterator[tuple[Rec | None, Rec | None]]:
    """``(old, new)`` of every id of either, ``None`` where it is in the other only; both streams by id."""
    a, b = iter(old), iter(new)
    x, y = next(a, None), next(b, None)
    while x is not None or y is not None:
        if y is None or (x is not None and x.id < y.id):
            yield x, None
            x = next(a, None)
        elif x is None or y.id < x.id:
            yield None, y
            y = next(b, None)
        else:
            yield x, y
            x, y = next(a, None), next(b, None)


def _removed(new: Taxonomy, recs: list[Rec]) -> Iterator[Change]:
    found = new.store.nodes([r.id for r in recs])  # an id that is not a node leads, through aliases, to the node it was merged into
    for rec in recs:
        yield Change("merged", rec.id, rec, found[rec.id], found[rec.id].id) if rec.id in found else Change("deleted", rec.id, rec)


def _added(old: Taxonomy, recs: list[Rec]) -> Iterator[Change]:
    for rec, state in zip(recs, old.status([r.id for r in recs]), strict=True):
        match state.status:
            case "merged":
                yield Change("reused_merged", rec.id, state.taxon._rec, rec, state.taxon.id)  # type: ignore[union-attr]
            case "deleted":
                yield Change("reused_deleted", rec.id, None, rec)
            case _:
                yield Change("new", rec.id, None, rec)


def _moved(new: Taxonomy, pairs: list[tuple[Rec, Rec]]) -> Iterator[Change]:
    parents = new.store.nodes([x.parent for x, _ in pairs if x.parent])  # an old parent that NEW merged into the new parent has not moved
    for x, y in pairs:
        if x.parent is None or x.parent not in parents or parents[x.parent].id != y.parent:
            yield Change("parent", x.id, x, y)


def diff(old: Taxonomy, new: Taxonomy, batch: int = BATCH) -> Iterator[Change]:
    """The changes from ``old`` to ``new`` (two versions of one taxonomy, from one file or server or two), streamed; the module's text says which.
    Memory does not grow with the size of the taxonomies, only with ``batch`` and with how much changed between them.

    The lines come as they are found: the renamed and the changed ranks at once, the others a batch at a time, so they are **not sorted** by id
    (``sort`` gives an order).  Raises ``ValueError`` at once, before the first change, when the taxonomies are of different kinds, and
    :class:`~omnitax.store.Unsupported` when ``old`` is on a server too old to list the aliases that a diff asks it about."""
    if old.kind != new.kind:
        raise ValueError(f"cannot compare a taxonomy of kind {old.kind!r} with one of kind {new.kind!r}: diff compares two versions of one kind")
    old.store.aliases(["0"])  # what `new` is asked is nodes only; `old` is asked for its aliases (reused ids): a server without them says so now, not partway
    return _changes(old, new, batch)


def _changes(old: Taxonomy, new: Taxonomy, batch: int) -> Iterator[Change]:
    queues: dict[str, list] = {"removed": [], "added": [], "moved": []}
    handlers: dict[str, Callable[[Taxonomy, list], Iterator[Change]]] = {"removed": _removed, "added": _added, "moved": _moved}
    targets = {"removed": new, "added": old, "moved": new}
    for x, y in _join(_ordered(old.store.rows().nodes, "the old version"), _ordered(new.store.rows().nodes, "the new version")):
        if y is None:
            queues["removed"].append(x)
        elif x is None:
            queues["added"].append(y)
        else:
            if x.name != y.name:
                yield Change("renamed", x.id, x, y)
            if x.rank != y.rank:
                yield Change("rank", x.id, x, y)
            if x.parent != y.parent:
                queues["moved"].append((x, y))
        for kind, queue in queues.items():
            if len(queue) >= batch:
                yield from handlers[kind](targets[kind], queue)
                queue.clear()
    for kind, queue in queues.items():
        if queue:
            yield from handlers[kind](targets[kind], queue)
