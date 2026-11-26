"""Loaders: source files (downloaded or local) to :class:`~omnitax.store.Rows`.

A loader knows file formats and nothing about storage: ``parse`` functions take a
:class:`Files` bundle and return ``Rows`` (lazy generators where the files are big).
:func:`load` adds the default versions and URLs, downloads (or takes local ``files``) and
fills a :class:`~omnitax.core.Taxonomy`.

URLs, versions and file formats follow multitax (https://github.com/pirovc/multitax, MIT).
``httpx`` is imported only when something is downloaded.
"""

from __future__ import annotations

import gzip
import io
import re
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from itertools import chain
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

from .core import Taxonomy
from .store import STANDARD_RANKS, GenomeRow, Rec, Rows

ROOT = Rec("root", None, "root", "root")  # taxonomies with several top nodes get this one on top


# -- files ------------------------------------------------------------------


class Files:
    """Local files by name: plain, ``.gz`` or inside a tarball (members found by their base name)."""

    def __init__(self, paths: Iterable[str | Path]) -> None:
        self._items: dict[str, tuple[Path, str | None]] = {}
        for given in map(Path, paths):
            for path in sorted(given.iterdir()) if given.is_dir() else [given]:
                if tarfile.is_tarfile(path):
                    with tarfile.open(path) as tar:
                        for member in tar.getmembers():
                            if member.isfile():
                                self._items[Path(member.name).name] = (path, member.name)
                else:
                    self._items[path.name.removesuffix(".gz")] = (path, None)

    def names(self) -> list[str]:
        return list(self._items)

    def __contains__(self, name: str) -> bool:
        return name in self._items

    def lines(self, name: str) -> Iterator[str]:
        path, member = self._items[name]
        if member:
            with tarfile.open(path) as tar, tar.extractfile(member) as raw:  # type: ignore[union-attr]
                yield from io.TextIOWrapper(raw, encoding="utf-8")
        else:
            with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8") as handle:
                yield from handle

    def rows(self, name: str, sep: str = "\t", skip: int = 0) -> Iterator[list[str]]:
        for number, line in enumerate(self.lines(name)):
            if number >= skip:
                yield line.rstrip("\r\n").split(sep)


def _dmp(files: Files, name: str, skip: int = 0) -> Iterator[list[str]]:
    """Rows of NCBI/OTT ``.dmp``-style files: fields separated by ``\\t|\\t``."""
    for number, line in enumerate(files.lines(name)):
        if number >= skip:
            yield re.sub(r"\t\|\t?$", "", line.rstrip("\r\n")).split("\t|\t")


def _fetch(url: str, directory: str | Path, progress: Callable | None) -> Path:
    from ._download import download

    destination = Path(directory) / url.rsplit("/", 1)[1]
    return destination if destination.exists() else download(url, destination, progress)  # a cache_dir: delete the file to refresh it


def _stream_lines(url: str) -> Iterator[str]:
    """Lines of a big plain-text file, streamed and not kept (a truncated body is an error)."""
    import httpx

    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(None, connect=30)) as response:
        response.raise_for_status()
        yield from response.iter_lines()


def _download_all(urls: Sequence[str], cache_dir: str | Path | None, progress: Callable | None, tmp: str) -> list[Path]:
    return [_fetch(url, cache_dir or tmp, progress) for url in urls]


# -- NCBI -------------------------------------------------------------------

NCBI_TAXDUMP = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/new_taxdump/new_taxdump.tar.gz"
NCBI_ASSEMBLIES = (
    "https://ftp.ncbi.nlm.nih.gov/genomes/refseq/assembly_summary_refseq.txt",
    "https://ftp.ncbi.nlm.nih.gov/genomes/genbank/assembly_summary_genbank.txt",
)
_NCBI_RANKS = {"superkingdom": "domain"}

# nodes.dmp column -> attribute (the first 13 columns are in the old taxdump, the rest only in new_taxdump)
_NCBI_ATTRS = (
    (3, "embl_code", str),
    (4, "division", int),
    (6, "genetic_code", int),
    (8, "mito_genetic_code", int),
    (13, "plastid_genetic_code", int),
    (16, "hydrogenosome_genetic_code", int),
    (10, "hidden", bool),
    (11, "hidden_subtree_root", bool),
    (15, "specified_species", bool),
    (12, "comments", str),
)


def _ncbi_nodes(files: Files) -> Iterator[Rec]:
    names = {f[0]: f[1] for f in _dmp(files, "names.dmp") if f[3].startswith("scientific name")}
    shared: dict[tuple, Any] = {}  # most nodes have the same attributes: one dict for all of them
    for f in _dmp(files, "nodes.dmp"):
        key = tuple(f[i].strip() if i < len(f) else "" for i, _, _ in _NCBI_ATTRS)
        if key not in shared:
            shared[key] = MappingProxyType(
                {name: kind(int(v)) if kind is bool else kind(v) for v, (_, name, kind) in zip(key, _NCBI_ATTRS) if v}
            )
        rank = sys.intern(f[2])
        yield Rec(sys.intern(f[0]), sys.intern(f[1]), _NCBI_RANKS.get(rank, rank), names.get(f[0], ""), shared[key])


def ncbi_assemblies(cache_dir: str | Path | None = None) -> Iterator[GenomeRow]:
    """The genome links of every RefSeq and GenBank assembly (streamed, ~1 GB): ``(accession, taxid,
    organism name)``, source ``ncbi-assemblies``."""
    for url in NCBI_ASSEMBLIES:
        lines = Files([_fetch(url, cache_dir, None)]).lines(url.rsplit("/", 1)[1]) if cache_dir else _stream_lines(url)
        for line in lines:
            if not line.startswith("#"):
                fields = line.split("\t", 8)
                yield GenomeRow(fields[0], fields[5], fields[7], "ncbi-assemblies")


def _ncbi_aliases(files: Files) -> Iterator[tuple[str, str | None]]:
    if "merged.dmp" in files:
        yield from ((f[0], f[1]) for f in _dmp(files, "merged.dmp"))
    if "delnodes.dmp" in files:
        yield from ((f[0], None) for f in _dmp(files, "delnodes.dmp"))


def _ncbi_meta(files: Files) -> dict:
    """The division and genetic code tables of the taxdump (ids as strings, like the JSON they are kept in)."""
    meta: dict = {}
    if "division.dmp" in files:
        meta["divisions"] = {f[0]: {"code": f[1], "name": f[2]} for f in _dmp(files, "division.dmp")}
    if "gencode.dmp" in files:
        meta["genetic_codes"] = {f[0]: {"abbreviation": f[1], "name": f[2], "amino_acids": f[3], "starts": f[4]} for f in _dmp(files, "gencode.dmp")}
    return meta


def _ncbi_names(files: Files) -> Iterator[tuple[str, str, str]]:
    """The names beyond the scientific one, and the unique names that tell homonyms apart (``Morus <bird>``)."""
    for f in _dmp(files, "names.dmp"):
        if not f[3].startswith("scientific name"):
            yield f[0], f[1], f[3]
        if f[2]:
            yield f[0], f[2], "unique name"


def _ncbi(files: Files, assemblies: Iterable[tuple] = ()) -> Rows:
    """``assemblies``: ``(accession, taxid[, organism])``, e.g. :func:`ncbi_assemblies` or :func:`gtdb_links`."""
    return Rows(
        _ncbi_nodes(files),
        _ncbi_names(files),
        _ncbi_aliases(files),
        assemblies,
        _ncbi_meta(files),
    )


# -- GTDB, Greengenes -------------------------------------------------------

_PREFIXES = {f"{rank[0]}__": rank for rank in STANDARD_RANKS}  # d__ domain ... s__ species, as Taxon.lineage_string writes them
_GTDB_SITE = "https://data.gtdb.ecogenomic.org/releases/"
# version: (release directory, file tag, archaea file, bacteria file, taxonomy extension, metadata extension)
_GTDB: dict[str, tuple[str, str, str, str, str, str]] = {
    "232": ("release232/232.0", "r232", "ar53", "bac120", ".tsv.gz", ".tsv.gz"),
    "226": ("release226/226.0", "r226", "ar53", "bac120", ".tsv.gz", ".tsv.gz"),
    "220": ("release220/220.0", "r220", "ar53", "bac120", ".tsv.gz", ".tsv.gz"),
    "214.1": ("release214/214.1", "r214", "ar53", "bac120", ".tsv.gz", ".tsv.gz"),
    "207": ("release207/207.0", "r207", "ar53", "bac120", ".tsv.gz", ".tar.gz"),
    "202": ("release202/202.0", "r202", "ar122", "bac120", ".tsv.gz", ".tar.gz"),
    "95": ("release95/95.0", "r95", "ar122", "bac120", ".tsv.gz", ".tar.gz"),
    "89": ("release89/89.0", "r89", "ar122", "bac120", ".tsv", ".tsv"),
    "86.2": ("release86/86.2", "r86.2", "ar122", "bac120", ".tsv", ".tsv"),
    "83": ("release83/83.0", "r83", "", "bac", ".tsv", ".tsv"),
    "80": ("release80/80.0", "r80", "", "bac", ".tsv", ".tsv"),
}


def _gtdb_urls(version: str, metadata: bool = False) -> list[str]:
    folder, tag, archaea, bacteria, taxonomy_ext, metadata_ext = _GTDB[version]
    kind, ext = ("metadata", metadata_ext) if metadata else ("taxonomy", taxonomy_ext)
    return [f"{_GTDB_SITE}{folder}/{prefix}_{kind}_{tag}{ext}" for prefix in (archaea, bacteria) if prefix]


def _lineages(entries: Iterable[tuple[str, str]], sep: str, genomes: bool) -> Rows:
    """Nodes from ``d__A;p__B;...`` lineages (empty ranks like ``s__`` are skipped), and
    optionally the genome (the first entry field) at the deepest node of each lineage."""
    nodes, leaf, links = {ROOT.id: ROOT}, {}, []
    for accession, lineage in entries:
        if lineage not in leaf:
            parent = ROOT.id
            for part in map(str.strip, lineage.split(sep)):
                if len(part) > 3 and part[:3] in _PREFIXES:
                    if part not in nodes:
                        nodes[part] = Rec(part, parent, _PREFIXES[part[:3]], part[3:])
                    parent = part
            leaf[lineage] = parent
        if genomes:
            links.append((accession, leaf[lineage]))
    return Rows(nodes.values(), genomes=links)


def _metadata(bundle: Files, names: Iterable[str], *columns: str) -> Iterator[list[str | None]]:
    """The named columns of every row of GTDB's metadata files (``None`` where a release has no such
    column): their position moved between releases, the header says where they are."""
    for name in names:
        rows = bundle.rows(name)
        header = [h.lstrip("#") for h in next(rows)]
        at = [header.index(c) if c in header else None for c in columns]
        for f in rows:
            yield [f[i] if i is not None and i < len(f) else None for i in at]


def _gtdb(files: Files, representatives: bool = False) -> Rows:
    """The taxonomy files; ``representatives``: only the genomes that are species representatives
    in this release (``gtdb_representative`` of the metadata files, which must be there too)."""
    names = [n for n in files.names() if "metadata" not in n]
    reps = {a for a, r in _metadata(files, [n for n in files.names() if "metadata" in n], "accession", "gtdb_representative") if r == "t"} if representatives else None
    entries = (f[:2] for n in names for f in files.rows(n) if len(f) > 1 and (reps is None or f[0] in reps))
    return _lineages(entries, ";", genomes=True)  # type: ignore[arg-type]


def gtdb_links(
    version: str | None = None, files: Sequence[str | Path] = (), cache_dir: str | Path | None = None, progress: Callable | None = None
) -> Iterator[GenomeRow]:
    """The genome links ``(genome accession, NCBI taxid, organism name)`` of GTDB's metadata files (large
    downloads), source ``gtdb:VERSION``.  The taxids are those of the release, a snapshot that may be
    behind NCBI's own links.

    Give them to ``load("ncbi", assemblies=...)`` or ``ncbi.with_genomes(...)`` and GTDB
    and NCBI translate into each other through the genomes."""
    version = version or next(iter(_GTDB))
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Files(files or _download_all(_gtdb_urls(version, metadata=True), cache_dir, progress, tmp))
        for accession, taxid, organism in _metadata(bundle, bundle.names(), "accession", "ncbi_taxid", "ncbi_organism_name"):
            if taxid and taxid.isdigit():  # "none", "n/a" and empty mean no NCBI genome
                yield GenomeRow(accession, taxid, organism, f"gtdb:{version}")


def _greengenes(files: Files) -> Rows:
    rows = (f for n in files.names() for f in files.rows(n) if len(f) > 1 and f[0] != "Feature ID")
    return _lineages(((f[0], f[1]) for f in rows), ";", genomes=False)


# -- SILVA, Open Tree of Life, custom ---------------------------------------


def _silva(files: Files) -> Rows:
    """``tax_slv_*.txt``: ``Archaea;Nanoarchaeota;\\t<id>\\t<rank>\\t...`` (a path of names per taxon)."""
    taxa = [(f[0].rstrip(";").split(";"), f[1], f[2]) for n in files.names() for f in files.rows(n) if len(f) > 2]
    ids = {";".join(path): id for path, id, _ in taxa}
    return Rows([ROOT, *(Rec(id, ids.get(";".join(path[:-1]), ROOT.id), rank, path[-1]) for path, id, rank in taxa)])


def _ott(files: Files) -> Rows:
    """``taxonomy.tsv`` (``uid | parent | name | rank | ...``), ``forwards.tsv`` and ``synonyms.tsv``."""
    return Rows(
        (Rec(f[0], f[1], f[3], f[2]) for f in _dmp(files, "taxonomy.tsv", skip=1)),
        ((f[1], f[0], f[2]) for f in _dmp(files, "synonyms.tsv", skip=1)) if "synonyms.tsv" in files else (),
        files.rows("forwards.tsv", skip=1) if "forwards.tsv" in files else (),  # type: ignore[arg-type]
    )


def _custom(files: Files, columns: Sequence[str] = ("id", "parent", "rank", "name"), sep: str = "\t", header: bool = False) -> Rows:
    """A delimited file; ``columns`` names its columns (``id`` and ``parent`` are required, others
    may be anything, e.g. ``"-"``).  A node without ``name`` is named by its id, without ``rank``
    ``no rank``; a blank parent (or its own id) makes a root."""
    if not {"id", "parent"} <= set(columns):
        raise ValueError("custom taxonomies need the columns 'id' and 'parent'")
    at = {name: columns.index(name) for name in ("id", "parent", "rank", "name") if name in columns}
    return Rows(
        Rec(f[at["id"]], f[at["parent"]], f[at["rank"]] if "rank" in at else "no rank", f[at["name"]] if "name" in at else f[at["id"]])
        for name in files.names()
        for f in files.rows(name, sep, skip=int(header))
        if len(f) >= len(columns)
    )


# -- load ---------------------------------------------------------------------


class Spec(NamedTuple):
    versions: tuple[str, ...]  # the first one is the default
    urls: Callable[[str], list[str]] | None
    parse: Callable[..., Rows]


SPECS: dict[str, Spec] = {
    "ncbi": Spec(("current",), lambda v: [NCBI_TAXDUMP], _ncbi),
    "gtdb": Spec(tuple(_GTDB), _gtdb_urls, _gtdb),
    "silva": Spec(
        ("ssu_138.2", "lsu_138.2"),
        lambda v: [f"https://www.arb-silva.de/fileadmin/silva_databases/release_138_2/Exports/taxonomy/tax_slv_{v}.txt.gz"],
        _silva,
    ),
    "greengenes": Spec(
        ("2024.09", "2022.10"), lambda v: [f"https://ftp.microbio.me/greengenes_release/{v}/{v}.taxonomy.id.tsv.gz"], _greengenes
    ),
    "ott": Spec(("3.7.3", "3.6"), lambda v: [f"https://files.opentreeoflife.org/ott/ott{v}/ott{v}.tgz"], _ott),
    "custom": Spec((), None, _custom),
}


def parse_spec(spec: str) -> tuple[str, str | None, dict[str, Any]]:
    """``kind[:version][+modifier...]`` as ``(kind, version, options)`` for :func:`source`.
    Modifiers: ``gtdb:232+representatives``; ``ncbi+assemblies`` (NCBI's assembly summaries as
    genomes); ``ncbi+gtdb:232`` (the NCBI taxids of GTDB 232's genomes)."""
    head, *modifiers = spec.split("+")
    kind, _, version = head.partition(":")
    options: dict[str, Any] = {}
    for modifier in modifiers:
        if kind == "gtdb" and modifier == "representatives":
            options["representatives"] = True
        elif kind == "ncbi" and modifier == "assemblies":
            options["assemblies"] = True
        elif kind == "ncbi" and modifier.startswith("gtdb:"):
            options["gtdb_links"] = modifier[5:]
        else:
            raise ValueError(f"unknown modifier +{modifier} of {kind}")
    return kind, version or None, options


@contextmanager
def source(
    kind: str,
    version: str | None = None,
    files: Sequence[str | Path] | None = None,
    *,
    urls: Sequence[str] | None = None,
    cache_dir: str | Path | None = None,
    progress: Callable[[str, int, int | None], None] | None = None,
    link_files: Sequence[str | Path] = (),
    **options: Any,
) -> Iterator[tuple[Rows, str | None, list[str]]]:
    """``(rows, version, sources)`` of a taxonomy; the rows are streams over files that live
    (when downloaded without ``cache_dir``) until the block ends.  Arguments as in :func:`load`;
    ``link_files`` are local metadata files for ``gtdb_links``."""
    if kind not in SPECS:
        raise ValueError(f"unknown kind {kind!r}; choose from {', '.join(SPECS)}")
    spec = SPECS[kind]
    if files and urls:
        raise ValueError("give files or urls, not both")
    if files:
        urls = []
    elif urls:
        urls = list(urls)  # your own sources: the version is only a label
    elif spec.urls is None:
        raise ValueError(f"{kind} needs files= or urls=")
    else:
        version = version or spec.versions[0]
        if version not in spec.versions:
            raise ValueError(f"{kind} version {version!r}; choose from {', '.join(spec.versions)}")
        urls = spec.urls(version)
        if options.get("representatives"):
            urls += _gtdb_urls(version, metadata=True)
    genomes = []  # the genomes of an NCBI taxonomy come from rows or from these sources
    if assemblies := options.pop("assemblies", None):
        genomes.append(ncbi_assemblies(cache_dir) if assemblies is True else assemblies)
    if gtdb_version := options.pop("gtdb_links", None):
        genomes.append(gtdb_links(gtdb_version, link_files, cache_dir, progress))
    if genomes:
        options["assemblies"] = chain(*genomes)
    with tempfile.TemporaryDirectory() as tmp:
        paths = [Path(f) for f in files] if files else _download_all(urls, cache_dir, progress, tmp)
        yield spec.parse(Files(paths), **options), version, urls or [str(p) for p in paths]


def load(kind: str, version: str | None = None, files: Sequence[str | Path] | None = None, urls: Sequence[str] | None = None, **options: Any) -> Taxonomy:
    """Parse a taxonomy into memory.

    ``kind``: ``ncbi``, ``gtdb``, ``silva``, ``greengenes``, ``ott`` or ``custom``.
    ``version``: a release (default: the newest supported, see ``SPECS``).
    ``files``: local files (or directories) instead of a download; ``urls``: your own URLs
    instead of the defaults; ``version`` is then only a label.  ``cache_dir=``: keep downloads there and reuse them (delete a file to
    refresh); without it downloads live in a temporary directory while parsing.
    ``progress=``: a callback ``(name, bytes done, total)`` for downloads.
    ``options``: ``ncbi``: ``assemblies=True`` (or ``(accession, taxid[, organism])`` rows) and ``gtdb_links="232"``;
    ``gtdb``: ``representatives=True`` keeps only species-representative genomes (as multitax's
    ``convert``; downloads the metadata files too); ``custom``: ``columns``, ``sep``, ``header``.
    """
    with source(kind, version, files, urls=urls, **options) as (rows, version, sources):
        return Taxonomy.from_rows(rows, kind, version, sources)
