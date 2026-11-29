"""A taxonomy as NCBI-style taxdump files: ``nodes.dmp``, ``names.dmp``, ``merged.dmp``, ``delnodes.dmp`` and a map of link keys to taxids.

Tools such as Kraken2, KMCP, ganon and TaxonKit read taxdumps.  A taxonomy whose ids are numbers (NCBI) is written with its ids; one whose ids
are not (GTDB, SILVA, a custom table) gets the ids of TaxonKit's ``create-taxdump``, so that they are the ones of
https://github.com/shenwei356/gtdb-taxdump and https://github.com/shenwei356/ictv-taxdump: the xxHash64 of the rank and the lower-cased name, 31 bits of it, the root 1, a collision
in one export moving to the next number.  The recipe is ported from ``taxonkit/cmd/create-taxdump.go`` and is order dependent where ids collide,
so the records are fed in the order of the links (a GTDB taxonomy loaded from its files: the order of the lines).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .store import GENOME, Rec

if TYPE_CHECKING:
    from .core import Taxonomy

log = logging.getLogger("omnitax")

try:  # the xxhash package is faster, and optional: pip install omnitax[taxdump]
    from xxhash import xxh64_intdigest as _xxh64
except ImportError:
    _xxh64 = None

_MASK = (1 << 64) - 1
_P1, _P2, _P3, _P4, _P5 = 11400714785074694791, 14029467366897019727, 1609587929392839161, 9650029242287828579, 2870177450012600261


def _rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & _MASK


def _round(acc: int, lane: int) -> int:
    return (_rotl((acc + lane * _P2) & _MASK, 31) * _P1) & _MASK


def xxh64(data: bytes) -> int:
    """The xxHash64 of ``data`` (seed 0), in pure Python: what ``xxhash.xxh64_intdigest`` gives."""
    if _xxh64 is not None:
        return _xxh64(data)
    n, i = len(data), 0
    if n >= 32:
        v = [_P1 + _P2 & _MASK, _P2, 0, (-_P1) & _MASK]
        while i <= n - 32:
            for k in range(4):
                v[k] = _round(v[k], int.from_bytes(data[i : i + 8], "little"))
                i += 8
        h = (_rotl(v[0], 1) + _rotl(v[1], 7) + _rotl(v[2], 12) + _rotl(v[3], 18)) & _MASK
        for k in range(4):
            h = ((h ^ _round(0, v[k])) * _P1 + _P4) & _MASK
    else:
        h = _P5
    h = (h + n) & _MASK
    while i + 8 <= n:
        h = (_rotl(h ^ _round(0, int.from_bytes(data[i : i + 8], "little")), 27) * _P1 + _P4) & _MASK
        i += 8
    if i + 4 <= n:
        h = (_rotl(h ^ (int.from_bytes(data[i : i + 4], "little") * _P1 & _MASK), 23) * _P2 + _P3) & _MASK
        i += 4
    while i < n:
        h = (_rotl(h ^ (data[i] * _P5 & _MASK), 11) * _P1) & _MASK
        i += 1
    h ^= h >> 33
    h = (h * _P2) & _MASK
    h ^= h >> 29
    h = (h * _P3) & _MASK
    return h ^ (h >> 32)


def taxid_hash(rank: str, name: str) -> int:
    """TaxonKit's taxid of a taxon: the xxHash64 of the rank and the lower-cased name, 31 bits (``Escherichia coli``, ``species``: 599451526)."""
    return xxh64((rank + name.lower()).encode()) & 0x7FFFFFFF


class Assigner:
    """TaxonKit's assignment of taxids to the lineages it is fed, one record at a time (a lineage is ``(rank, name)`` from the top).
    A taxid taken by another name moves to the next number, and so does one taken by the same name under another parent."""

    def __init__(self) -> None:
        self.parent: dict[int, int] = {}  # taxid -> parent taxid (1: the root)
        self.rank: dict[int, str] = {}
        self.name: dict[int, str] = {}
        self.collisions = 0
        self._key: dict[int, str] = {}  # taxid -> rank + name as given

    def add(self, lineage: Sequence[tuple[str, str]]) -> list[int]:
        """The taxids of ``lineage``, in order; the nodes are recorded with their parents."""
        taxids = [taxid_hash(rank, name) for rank, name in lineage]
        previous = None
        for i in range(len(lineage) - 1, -1, -1):
            rank, name = lineage[i]
            taxid = 2 if taxids[i] == 1 else taxids[i]
            while True:
                key, reassign = rank + name, False
                if (known := self._key.get(taxid)) is not None:
                    if known != key:  # two names with the same hash
                        reassign = True
                    elif i > 0:  # a taxon with another parent may have the same name
                        parent = taxids[i - 1]
                        reassign = self.parent.get(taxid) != parent and self._key.get(self.parent.get(taxid, 0)) != lineage[i - 1][0] + lineage[i - 1][1]
                else:
                    self._key[taxid], self.name[taxid] = key, name
                self.rank.setdefault(taxid, rank)
                if not reassign:
                    break
                self.collisions += 1
                taxid += 1
                taxids[i] = taxid
            taxids[i] = taxid
            if previous is not None:
                self.parent[taxids[previous]] = taxid
            previous = i
        if previous is not None:
            self.parent[taxids[previous]] = 1
        return taxids


# nodes.dmp columns after rank and embl code, as TaxonKit writes them (division 0 and genetic code 11 inherited, mitochondrial 0, hidden)
_TAXONKIT = "0\t|\t1\t|\t11\t|\t1\t|\t0\t|\t1\t|\t1\t|\t0\t|\t\t|"
_ROOT_NODE = "1\t|\t1\t|\tno rank\t|\t\t|\t8\t|\t0\t|\t1\t|\t0\t|\t0\t|\t0\t|\t0\t|\t0\t|\t\t|\n"
_ROOT_NAME = "1\t|\troot\t|\t\t|\tscientific name\t|\n"
_NCBI_COLUMNS = (  # nodes.dmp after the rank (new_taxdump layout): the attribute each column came from (the flags of inheritance are not kept)
    "embl_code", "division", None, "genetic_code", None, "mito_genetic_code", None, "hidden", "hidden_subtree_root", "comments",
    "plastid_genetic_code", None, "specified_species", "hydrogenosome_genetic_code", None,
)


def _is_number(id: str) -> bool:
    return id.isascii() and id.isdigit()


class _Made(dict):
    """The taxid of a node of a taxonomy whose ids are numbers: the id made for it when it is not one, else the number itself."""

    def __missing__(self, id: str) -> int:
        return int(id)

    def __contains__(self, id: object) -> bool:
        return super().__contains__(id) or (isinstance(id, str) and _is_number(id))


def _field(value: Any) -> str:
    return str(int(value)) if isinstance(value, bool) else str(value)


def _node_line(taxid: int | str, parent: int | str, rank: str, attrs: Mapping[str, Any]) -> str:
    """A line of nodes.dmp of the new_taxdump layout: what is known of the node, else empty (so that reading it back adds nothing)."""
    return "\t|\t".join([str(taxid), str(parent), rank, *(_field(attrs[a]) if a in attrs else "" for a in _NCBI_COLUMNS)]) + "\t|\n"


def _genome_name(key: str) -> str:
    """TaxonKit's name of a genome node: the assembly number, without ``GCA_``/``GCF_`` (a genome moves from GenBank to RefSeq) and without the version."""
    return found[1] if (found := re.fullmatch(r"GC[AF]_(.+)\.\d+", key)) else key


class Chains:
    """The lineage of a node as a tuple of node ids from the top (a synthetic ``root`` node is left out)."""

    def __init__(self, nodes: Mapping[str, Rec]) -> None:
        self.nodes, self._cache = nodes, {}

    def __call__(self, id: str) -> tuple[str, ...]:
        path: list[str] = []
        while id in self.nodes and id not in self._cache:
            path.append(id)
            id = self.nodes[id].parent or ""
            if len(path) > 10_000:
                raise ValueError("the lineage never ends (a cycle?)")
        chain = self._cache.get(id, ())
        for node in reversed(path):
            chain = self._cache[node] = (*chain, node)
        return chain


def write_taxdump(
    taxonomy: Taxonomy,
    directory: str | os.PathLike[str],
    *,
    ids: str = "auto",
    genome_nodes: bool | None = None,
    kind: str = GENOME,
    sources: str | Sequence[str] | None = None,
    rank_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Write ``taxonomy`` into ``directory``; see :meth:`omnitax.core.Taxonomy.write_taxdump`."""
    if ids not in ("auto", "keep", "hash"):
        raise ValueError("ids is auto, keep or hash")
    if ids != "hash":  # one pass: NCBI has three million nodes, so they are not kept
        total = numbers = 0
        blocked = False  # a node 1 that is no root: the root of a taxdump is 1, so the ids cannot stay
        for rec in taxonomy.store.rows().nodes:
            total, numbers = total + 1, numbers + _is_number(rec.id)
            blocked |= rec.id == "1" and rec.parent not in (None, "1")
    keep = ids != "hash" and 2 * numbers > total and not blocked  # the ids are numbers (NCBI), maybe with a few of an overlay's, which get ids of their own
    if ids == "auto" and blocked:
        log.warning("the node 1 is not the root, and 1 is the root of a taxdump: the ids are made as TaxonKit does, not kept")
    if ids == "keep" and blocked:
        raise ValueError("ids='keep' cannot be: the node 1 has a parent, and 1 is the root of a taxdump; ids='hash' makes ids as TaxonKit does")
    if ids == "keep" and not keep:
        raise ValueError("the ids are not numbers: ids='hash' makes them, as TaxonKit does")
    genome_nodes = taxonomy.kind == "gtdb" and kind == GENOME if genome_nodes is None else genome_nodes
    if keep and genome_nodes:
        raise ValueError("genome nodes need ids='hash' (they have no id of their own)")
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    chosen = taxonomy.precedence(sources, kind)

    def selected() -> Iterator[Any]:
        return (link for link in taxonomy.store.rows().links if link.source in chosen)

    if keep:
        made = _made_ids(taxonomy, rank_names or {})
        summary, taxid_of, genome_taxid = _write_kept(taxonomy, target, rank_names or {}, made), (made or None), {}
    else:
        summary, taxid_of, genome_taxid = _write_hashed(taxonomy, selected(), target, {"domain": "superkingdom", **(rank_names or {})}, genome_nodes)
    summary["ids"] = "keep" if keep else "hash"
    summary |= _write_aliases(taxonomy, target, taxid_of)
    if chosen:
        summary["map"] = _write_map(target, selected(), taxid_of, genome_taxid)
    log.info("taxdump of %s in %s: %s", taxonomy, target, summary)
    return summary


def _taxids_of(link: Any, taxid_of: Mapping[str, int] | None, genome_taxid: Mapping[str, Sequence[int]]) -> Sequence[int | str]:
    """The taxids of a link's key: those of its genome nodes, else its node's (the one made for it, when ids were made); none when the node has none."""
    if nodes := genome_taxid.get(link.key):
        return nodes
    if taxid_of is None:
        return [link.node]
    return [taxid_of[link.node]] if link.node in taxid_of else []


def _write_map(target: Path, link_rows: Iterable[Any], taxid_of: Mapping[str, int] | None, genome_taxid: Mapping[str, Sequence[int]]) -> int:
    """``taxid.map``: each link key and the taxids of its nodes (a genome node's, when the genomes are nodes), comma separated, in the order of first appearance."""
    found: dict[str, set[int | str]] = {}  # key -> its taxids: the sources may disagree
    for link in link_rows:
        if taxids := _taxids_of(link, taxid_of, genome_taxid):
            found.setdefault(link.key, set()).update(taxids)
    with open(target / "taxid.map", "w") as out:
        for key, taxids in found.items():
            out.write(f"{key}\t{','.join(map(str, sorted(taxids, key=int)))}\n")
    return len(found)


def _write_aliases(taxonomy: Taxonomy, target: Path, taxid_of: Mapping[str, int] | None) -> dict[str, int]:
    """``merged.dmp`` and ``delnodes.dmp`` from the aliases; ids that are not numbers cannot be written (a hashed taxid has no name to come from)."""
    merged, deleted, skipped = [], [], 0
    for old, new in taxonomy.store.rows().aliases:
        if not (old.isascii() and old.isdigit()):
            skipped += 1
        elif new is None:
            deleted.append(int(old))
        elif taxid_of is None or new in taxid_of:
            merged.append((int(old), new if taxid_of is None else taxid_of[new]))
        else:
            skipped += 1
    with open(target / "merged.dmp", "w") as out:
        out.writelines(f"{old}\t|\t{new}\t|\n" for old, new in sorted(merged, key=lambda m: m[0]))
    with open(target / "delnodes.dmp", "w") as out:
        out.writelines(f"{old}\t|\n" for old in sorted(deleted, reverse=True))
    if skipped:
        log.warning("%s aliases were not written: their ids are not numbers", f"{skipped:,}")
    return {"merged": len(merged), "deleted": len(deleted)}


def _made_ids(taxonomy: Taxonomy, rank_names: Mapping[str, str]) -> _Made:
    """Taxids for the nodes whose ids are not numbers (an overlay's: ``abrinca:mag7``): TaxonKit's hash of rank and name, the next number when
    it is taken by any id of the export, in the order of the nodes.  Empty (and nothing is read twice) when every id is a number."""
    others = [rec for rec in taxonomy.store.rows().nodes if not _is_number(rec.id)]
    made = _Made()
    if others:
        taken = {int(rec.id) for rec in taxonomy.store.rows().nodes if _is_number(rec.id)} | {1}
        for rec in others:
            taxid = taxid_hash(rank_names.get(rec.rank, rec.rank), rec.name or rec.id)
            while taxid in taken:
                taxid += 1
            taken.add(taxid)
            made[rec.id] = taxid
    return made


def _write_kept(taxonomy: Taxonomy, target: Path, rank_names: Mapping[str, str], made: Mapping[str, int]) -> dict[str, Any]:
    """The ids as they are (NCBI), streamed, and ``made`` for the ones that are not numbers: every top node is a child of the root 1, made when there is none."""
    count = root = 0
    with open(target / "nodes.dmp", "w") as out:
        for rec in taxonomy.store.rows().nodes:
            root |= rec.id == "1"
            count += 1
            out.write(_node_line(made.get(rec.id, rec.id), made.get(rec.parent, rec.parent) if rec.parent else 1, rank_names.get(rec.rank, rec.rank), rec.attrs))
        if not root:
            out.write(_ROOT_NODE)
    rows = taxonomy.store.rows()
    unique = {made.get(node, node): name for node, name, cls in rows.names if cls == "unique name"}
    others = 0
    with open(target / "names.dmp", "w") as out:
        for rec in taxonomy.store.rows().nodes:
            out.write(f"{made.get(rec.id, rec.id)}\t|\t{rec.name}\t|\t{unique.get(made.get(rec.id, rec.id), '')}\t|\tscientific name\t|\n")
        if not root:
            out.write(_ROOT_NAME)
        for node, name, cls in taxonomy.store.rows().names:
            if cls != "unique name":
                out.write(f"{made.get(node, node)}\t|\t{name}\t|\t\t|\t{cls}\t|\n")
                others += 1
    return {"nodes": count + (not root), "names": count + (not root) + others}


def _write_hashed(
    taxonomy: Taxonomy, link_rows: Iterable[Any], target: Path, rank_names: Mapping[str, str], genome_nodes: bool
) -> tuple[dict[str, Any], dict[str, int], dict[str, list[int]]]:
    """TaxonKit's ids: the lineages are fed in the order of the links (then the nodes no link reaches), the genomes as ``no rank`` nodes under their species."""
    nodes = {rec.id: rec for rec in taxonomy.store.rows().nodes}
    top = next((i for i, r in nodes.items() if r.parent is None and ((r.id, r.rank) == ("root", "root") or (r.id, r.name) == ("1", "root"))), None)  # a synthetic top, or NCBI's root, is the root 1
    chain = Chains({i: r for i, r in nodes.items() if i != top})
    assigner, taxid_of = Assigner(), {}
    genome_taxid: dict[str, list[int]] = {}

    def feed(node: str, genome: str | None = None) -> None:
        items = [(rank_names.get(nodes[i].rank, nodes[i].rank), nodes[i].name or i) for i in chain(node)]
        taxids = assigner.add(items + ([("no rank", _genome_name(genome))] if genome else []))
        taxid_of.update(zip(chain(node), taxids, strict=False))
        if genome:
            genome_taxid.setdefault(genome, []).append(taxids[-1])

    for link in link_rows:
        if link.node in nodes:
            feed(link.node, link.key if genome_nodes else None)
    for node in nodes:
        if node not in taxid_of and node != top:
            feed(node)
    taxids = sorted(assigner.name)
    with open(target / "nodes.dmp", "w") as out:
        out.write(_ROOT_NODE)
        out.writelines(f"{t}\t|\t{assigner.parent[t]}\t|\t{assigner.rank[t]}\t|\tXX\t|\t{_TAXONKIT}\n" for t in taxids)
    if top is not None:
        taxid_of[top] = 1
    names = [(taxid_of[node], name, cls) for node, name, cls in taxonomy.store.rows().names if node in taxid_of]  # the synonyms and the like (GTDB has none)
    unique = {t: name for t, name, cls in names if cls == "unique name"}
    others = [n for n in names if n[2] != "unique name"]
    with open(target / "names.dmp", "w") as out:
        out.write(_ROOT_NAME)
        out.writelines(f"{t}\t|\t{assigner.name[t]}\t|\t{unique.get(t, '')}\t|\tscientific name\t|\n" for t in taxids)
        out.writelines(f"{t}\t|\t{name}\t|\t\t|\t{cls}\t|\n" for t, name, cls in others)
    return {"nodes": len(taxids) + 1, "names": len(taxids) + 1 + len(others), "collisions": assigner.collisions}, taxid_of, genome_taxid
