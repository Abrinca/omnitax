"""What a taxonomy is made of, and what a storage backend must answer.

``Rec`` is one node, ``Rows`` is a whole taxonomy as four streams (loaders
produce them, stores take them in and give them out again).  ``Store`` is the
protocol the algorithms in :mod:`omnitax.core` are written against: a few
batched primitives, so a remote store costs one round trip per batch.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import NamedTuple, Protocol

NO_ATTRS: Mapping[str, object] = MappingProxyType({})


class Rec(NamedTuple):
    """One node.  ``parent`` is ``None`` for a root; ``attrs`` are taxonomy specific."""

    id: str
    parent: str | None
    rank: str
    name: str
    attrs: Mapping[str, object] = NO_ATTRS


class Rows(NamedTuple):
    """A taxonomy as streams (any iterable, usually a lazy generator).

    ``names``: ``(node, name, class)`` for names beyond ``Rec.name`` (synonyms, ...).
    ``aliases``: ``(old id, current id | None)``; ``None`` is a deleted id.
    ``genomes``: ``(accession, node)``.
    """

    nodes: Iterable[Rec]
    names: Iterable[tuple[str, str, str]] = ()
    aliases: Iterable[tuple[str, str | None]] = ()
    genomes: Iterable[tuple[str, str]] = ()


_ACCESSION = re.compile(r"GC[AF]_(\d+)")


def genome_key(accession: str) -> str:
    """The identity of a genome (stores keep only these keys; the public methods that take
    accessions, ``Taxonomy.genome``, ``with_genomes``, ``save``, normalise them with this): ``GCF_000005845.2``, ``GCA_000005845.1``, ``RS_GCF_000005845.2``
    and ``000005845`` are the same genome.  Other accessions lose only a ``.version``."""
    match = _ACCESSION.search(accession)
    return match[1] if match else re.sub(r"\.\d+$", "", accession)


class Store(Protocol):
    """Batched primitives.  Unknown ids are left out of the answers; ids that are
    aliases (merged, renamed) are answered with the current node, under the id asked."""

    def nodes(self, ids: Sequence[str]) -> dict[str, Rec]: ...

    def ancestors(self, ids: Sequence[str], attrs: bool = True) -> dict[str, list[Rec]]:
        """Lineage of each id, root first, the node itself last.  ``attrs=False`` says the
        caller will not read ``Rec.attrs``, so a remote store may leave them out of the answer."""
        ...

    def children(self, ids: Sequence[str]) -> dict[str, list[Rec]]:
        """Children of each id (ids without children are left out)."""
        ...

    def search(self, text: str, rank: str | None, fuzzy: bool, limit: int) -> list[Rec]:
        """Nodes whose name or synonym equals ``text`` (any case), then starts with it,
        then (``fuzzy``) resembles it."""
        ...

    def names(self, ids: Sequence[str]) -> dict[str, list[tuple[str, str]]]:
        """``(name, class)`` of each id: its own name first (class ``"name"``), then synonyms etc."""
        ...

    def genomes(self, keys: Sequence[str]) -> dict[str, str]:
        """Node id of each genome key (see :func:`genome_key`)."""
        ...

    def genomes_under(self, id: str) -> dict[str, str]:
        """``{genome key: node id}`` of the genomes at ``id`` and everything below."""
        ...

    def rows(self) -> Rows:
        """Everything, for export and copying edits."""
        ...

    def close(self) -> None: ...


def _version_key(version: str) -> tuple:
    return tuple(int(part) if part.isdigit() else -1 for part in re.split(r"[._-]", version))


def pick(entries: Sequence[Mapping], label: str | None, where: str = "here") -> Mapping:
    """The entry (``kind``, ``version``) that ``label`` names: ``kind:version``, a bare ``kind``
    for its newest version (the highest number, else the last added), or no label when there is just one taxonomy."""
    kind, _, version = (label or "").partition(":")
    found = [e for e in entries if kind in ("", e["kind"]) and version in ("", e["version"])]
    if not found:
        have = ", ".join(e["label"] for e in entries) or "none"
        raise KeyError(f"no taxonomy {label!r} {where} (there is: {have})")
    if len(found) > 1 and not kind:
        raise KeyError(f"several taxonomies {where}, name one: " + ", ".join(e["label"] for e in found))
    return max(found, key=lambda e: (_version_key(e["version"]), e["id"]))  # ties: the one added last
