"""Loaders: source files (downloaded or local) to :class:`~omnitax.store.Rows`.

A loader knows file formats and nothing about storage: ``parse`` functions take a
:class:`Files` bundle and return ``Rows`` (lazy generators where the files are big).
:func:`load` adds the default versions and URLs, downloads (or takes local ``files``) and
fills a :class:`~omnitax.core.Taxonomy`.

URLs, versions and file formats follow multitax (https://github.com/pirovc/multitax, MIT).
``httpx`` is imported only when something is downloaded.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import io
import logging
import re
import sys
import tarfile
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from functools import cache
from itertools import chain
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from .consensus import EPSILON
from .core import Taxonomy
from .store import GENOME, GTDB_RANKS, Link, Rec, Rows

log = logging.getLogger("omnitax")

ROOT = Rec("root", None, "root", "root")  # taxonomies with several top nodes get this one on top


# -- files ------------------------------------------------------------------


def _expand(paths: Iterable[str | Path]) -> list[Path]:
    """The files of ``paths`` (a directory is the files directly in it: subdirectories are not entered)."""
    return [path for given in map(Path, paths) for path in (sorted(p for p in given.iterdir() if p.is_file()) if given.is_dir() else [given])]


class Files:
    """Local files by name: plain, ``.gz`` or inside a tarball or zip (members found by their base name; two files of one name are
    an error: it would be a guess which one is meant).  ``date``: the day an NCBI dump was made, when the files say (the newest member of a tarball; the name of
    a dump of the monthly archive, ``new_taxdump_2026-10-01.zip``, whose members are of the day before)."""

    def __init__(self, paths: Iterable[str | Path]) -> None:
        self._items: dict[str, tuple[Path, str | None]] = {}
        self.date: str | None = None

        def add(name: str, path: Path, member: str | None) -> None:
            if name in self._items:
                raise ValueError(f"two files are called {name}: {self._items[name][0]} and {path}")
            self._items[name] = (path, member)

        for path in _expand(paths):
            if not path.exists():
                raise FileNotFoundError(f"no such file: {path}")
            if tarfile.is_tarfile(path):
                with tarfile.open(path) as tar:
                    members = [m for m in tar.getmembers() if m.isfile()]
                if members:
                    self.date = time.strftime("%Y-%m-%d", time.gmtime(max(m.mtime for m in members)))
                for m in members:
                    add(Path(m.name).name, path, m.name)
            elif zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    for n in archive.namelist():
                        if not n.endswith("/"):
                            add(Path(n).name, path, n)
                if found := re.fullmatch(r"new_taxdump_(\d{4}-\d{2}-\d{2})\.zip", path.name):
                    self.date = found[1]
            else:
                add(path.name.removesuffix(".gz"), path, None)

    def names(self) -> list[str]:
        return list(self._items)

    def __contains__(self, name: str) -> bool:
        return name in self._items

    def lines(self, name: str) -> Iterator[str]:
        if name not in self._items:
            raise ValueError(f"no file {name} among the files given ({', '.join(self._items) or 'none'})")
        path, member = self._items[name]
        try:
            if member and zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive, archive.open(member) as raw:
                    yield from io.TextIOWrapper(raw, encoding="utf-8")
            elif member:
                with tarfile.open(path) as tar, tar.extractfile(member) as raw:  # type: ignore[union-attr]
                    yield from io.TextIOWrapper(raw, encoding="utf-8")
            else:
                with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8") as handle:
                    yield from handle
        except UnicodeDecodeError as error:
            raise ValueError(f"{path}{f' ({member})' if member else ''} is not UTF-8 text: {error}") from error
        except EOFError as error:  # a truncated .gz
            raise ValueError(f"{path} ends too early: {error}") from error

    def rows(self, name: str, sep: str = "\t", skip: int = 0) -> Iterator[list[str]]:
        for number, line in enumerate(self.lines(name)):
            if number >= skip:
                yield line.rstrip("\r\n").split(sep)


def _dmp(files: Files, name: str, skip: int = 0) -> Iterator[list[str]]:
    """Rows of NCBI/OTT ``.dmp``-style files: fields separated by ``\\t|\\t``."""
    for number, line in enumerate(files.lines(name)):
        if number >= skip and line.strip():  # (a blank line, at the end of a file, says nothing)
            yield re.sub(r"\t\|\t?$", "", line.rstrip("\r\n")).split("\t|\t")


# -- provenance: where each file came from, and whether it is the file that was published -----------

Record = Callable[[dict], None]


def published_md5(url: str) -> str | None:
    """The checksum a publisher gives for ``url``, if it does: NCBI's ``new_taxdump.tar.gz.md5``, the ``MD5SUM.txt``
    of a GTDB release (NCBI's assembly summaries and archive dumps have none, and need none: nothing is said about them).  A file
    that should have one and has none (GTDB before release 207, a listing that cannot be fetched) is reported as a warning: it is
    kept unverified, which its provenance says (``verified`` is empty)."""
    import httpx

    if url == NCBI_TAXDUMP:
        listing = url + ".md5"
    elif url.startswith(_GTDB_SITE):
        listing = url.rsplit("/", 1)[0] + "/MD5SUM.txt"
    else:
        return None
    name = url.rsplit("/", 1)[1]
    try:
        response = httpx.get(listing, follow_redirects=True, timeout=30)
        response.raise_for_status()
    except httpx.HTTPError as error:
        log.warning("%s is not verified: its checksum list %s could not be read (%s)", name, listing, error)
        return None
    for line in response.text.splitlines():
        checksum, _, listed = line.partition(" ")
        if listed.strip().removeprefix("./").removeprefix("*") == name:
            return checksum
    log.warning("%s is not verified: %s does not list it", name, listing)
    return None


def _url_name(url: str) -> str:
    """The name of the file of ``url``: the last part of its path (without ``?query``)."""
    return Path(urlsplit(url).path).name


def _recorded(url: str) -> str:
    """``url`` as the provenance records it: without its ``?query`` and ``#fragment`` (a signed URL's token is a secret)."""
    return urlsplit(url)._replace(query="", fragment="").geturl()


def _entry(source: str, size: int, sha256: str, verified: str | None = None, path: Path | None = None) -> dict:
    """What is recorded of a file: where it came from (a URL, or the path of a local file), and for a file of a URL kept in
    a cache directory also the ``path`` it is at."""
    return {"source": source, "size": size, "sha256": sha256, "verified": verified, **({"path": str(path.resolve())} if path else {})}


def _fetch(url: str, directory: str | Path, progress: Callable | None, record: Record, keep: bool = False) -> Path:
    """The file of ``url`` in ``directory`` (a cache: delete the file to refresh it), recorded with its checksums under
    the URL it came from, whether it was downloaded or found in the cache (``keep``: the directory is the user's, so its
    path is recorded too); a download is hashed as it arrives and checked against the published md5, when there is one."""
    from ._download import DownloadError, download, hash_file

    destination = Path(directory) / _url_name(url)
    if destination.exists():
        size, sha, _ = hash_file(destination)
        record(_entry(_recorded(url), size, sha, path=destination if keep else None))
        return destination
    got = download(url, destination, progress)
    published = published_md5(url)
    if published and published != got.md5:
        destination.unlink()
        raise DownloadError(f"{url}: its md5 is {got.md5}, the published one {published}")
    record(_entry(_recorded(url), got.size, got.sha256, "md5" if published else None, destination if keep else None))
    return destination


def _local(paths: Iterable[str | Path], record: Record) -> list[Path]:
    """The local files of ``paths``, recorded with their checksums."""
    from ._download import hash_file

    files = _expand(paths)
    for path in files:
        size, sha, _ = hash_file(path)
        record(_entry(str(path.resolve()), size, sha))
    return files


def _stream_lines(url: str, record: Record) -> Iterator[str]:
    """Lines of a big plain-text file, streamed and not kept (a truncated body is an error), hashed as they arrive
    and recorded when the last line is read."""
    import httpx

    from ._download import DownloadError

    sha, size, tail = hashlib.sha256(), 0, b""
    try:
        with httpx.stream("GET", url, headers={"Accept-Encoding": "identity"}, follow_redirects=True, timeout=httpx.Timeout(None, connect=30)) as response:
            response.raise_for_status()
            for chunk in response.iter_raw():  # as served, so that the checksum is the file's
                sha.update(chunk)
                size += len(chunk)
                *lines, tail = (tail + chunk).split(b"\n")
                for line in lines:
                    yield line.decode().rstrip("\r")
        if tail:
            yield tail.decode()
    except httpx.HTTPError as error:
        raise DownloadError(f"could not download {url}: {error}") from error
    except UnicodeDecodeError as error:
        raise ValueError(f"{url} is not UTF-8 text: {error}") from error
    record(_entry(_recorded(url), size, sha.hexdigest()))


def _download_all(urls: Sequence[str], cache_dir: str | Path | None, progress: Callable | None, tmp: str, record: Record) -> list[Path]:
    return [_fetch(url, cache_dir or tmp, progress, record, keep=bool(cache_dir)) for url in urls]


# -- NCBI -------------------------------------------------------------------

NCBI_TAXDUMP = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/new_taxdump/new_taxdump.tar.gz"
NCBI_ARCHIVE = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump_archive/"  # new_taxdump_YYYY-MM-01.zip, from 2018-12-01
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


@cache
def ncbi_dates() -> tuple[str, ...]:
    """The dates of the dumps in NCBI's monthly archive (the first of each month from 2018-12-01)."""
    import httpx

    from ._download import DownloadError

    try:
        response = httpx.get(NCBI_ARCHIVE, follow_redirects=True, timeout=60)
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise DownloadError(f"could not read the list of NCBI's archive dumps at {NCBI_ARCHIVE}: {error}") from error
    return tuple(sorted(set(re.findall(r"new_taxdump_(\d{4}-\d{2}-\d{2})\.zip", response.text))))


NCBI_ARCHIVE_FROM = "2018-12-01"  # the first dump of the archive


def _ncbi_date(version: str | None) -> str | None:
    """The date asked for (``None``: the current dump), refused without any request when it cannot be a dump: not a date, before the archive
    begins, or after today."""
    if version is None or version == "current":
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
            raise ValueError
        datetime.date.fromisoformat(version)
    except ValueError:
        raise ValueError(f"ncbi version {version!r}: a date (YYYY-MM-DD) or current") from None
    if version < NCBI_ARCHIVE_FROM:
        raise ValueError(f"no NCBI dump of {version}: the archive begins on {NCBI_ARCHIVE_FROM}")
    if version > datetime.datetime.now(datetime.UTC).date().isoformat():
        raise ValueError(f"no NCBI dump of {version}: that day has not come")
    return version


def _ncbi_urls(version: str | None) -> list[str]:
    """The dump of ``version``: the current one (none, or ``current``), or the one of a date, which is in the archive or
    is the day of the current dump (every other date is an error that names the nearest ones).  It asks the archive's listing, and the
    current dump's date when the listing has not the date."""
    import httpx

    if (version := _ncbi_date(version)) is None:
        return [NCBI_TAXDUMP]
    if version in (dates := ncbi_dates()):
        return [f"{NCBI_ARCHIVE}new_taxdump_{version}.zip"]
    try:
        modified = httpx.head(NCBI_TAXDUMP, follow_redirects=True, timeout=30).headers.get("Last-Modified")
    except httpx.HTTPError as error:
        raise ValueError(f"no NCBI dump of {version} in the archive, and the date of the current dump could not be read: {error}") from error
    today = parsedate_to_datetime(modified).astimezone(datetime.UTC).date().isoformat() if modified else None
    if version == today:
        return [NCBI_TAXDUMP]
    near = [d for d in (max((d for d in dates if d < version), default=None), min((d for d in dates if d > version), default=None)) if d]
    raise ValueError(f"no NCBI dump of {version}: the archive has the first of each month (nearest {' and '.join(near)}), the current dump is of {today}")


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


# assembly summary column -> link attribute: what defines a RefSeq database (a category, a level, a status, a group, a date), not what is
# one per genome (sizes, GC, the FTP path, which would cost half the file again: measured, 2.02 GB -> 3.06 GB for the sizes, 3.79 GB with the path)
_ASSEMBLY_ATTRS = (
    (4, "refseq_category", str), (6, "species_taxid", int), (10, "version_status", str), (11, "assembly_level", str), (12, "release_type", str),
    (13, "genome_rep", str), (14, "seq_rel_date", str), (20, "excluded_from_refseq", str), (21, "relation_to_type_material", str),
    (22, "asm_not_live_date", str), (23, "assembly_type", str), (24, "group", str),
)  # fmt: skip


def ncbi_assemblies(cache_dir: str | Path | None = None, record: Record = lambda _: None) -> Iterator[Link]:
    """The genome links of every RefSeq and GenBank assembly (streamed, ~1 GB): the accession, its taxid, the organism name, source ``ncbi-assemblies``, and
    as ``attrs`` the columns of the summary that tell what kind of assembly it is (``refseq_category``, ``assembly_level``, ``version_status``,
    ``genome_rep``, ``assembly_type``, ``group``, ``release_type``, ``seq_rel_date``, ``species_taxid``, ``relation_to_type_material``,
    ``excluded_from_refseq``, ``asm_not_live_date``; ``na`` and empty ones left out).  NCBI keeps no older versions of these files: what was built can
    only be told by the checksums that ``record`` gets (see ``Taxonomy.provenance``), not rebuilt."""
    for url in NCBI_ASSEMBLIES:
        lines = Files([_fetch(url, cache_dir, None, record, keep=True)]).lines(_url_name(url)) if cache_dir else _stream_lines(url, record)
        for line in lines:
            if not line.startswith("#"):
                fields = line.rstrip("\r\n").split("\t")
                attrs = {name: kind(fields[i]) for i, name, kind in _ASSEMBLY_ATTRS if i < len(fields) and fields[i] not in ("", "na")}
                yield Link(fields[0], fields[5], fields[7], "ncbi-assemblies", GENOME, attrs or None)


def _ncbi_aliases(files: Files) -> Iterator[tuple[str, str | None]]:
    if "merged.dmp" in files:
        yield from ((f[0], f[1]) for f in _dmp(files, "merged.dmp"))
    if "delnodes.dmp" in files:
        yield from ((f[0], None) for f in _dmp(files, "delnodes.dmp"))


#: NCBI's nodes whose members say nothing about where they belong: 12908 unclassified sequences, 28384 other sequences, 48479 environmental samples.
#: ``meta["uninformative"]`` (``Taxonomy.uninformative``): what ``exclude=`` of ``consensus`` and ``translate`` is for.
UNINFORMATIVE = ("12908", "28384", "48479")


def _ncbi_meta(files: Files) -> dict:
    """The division and genetic code tables of the taxdump (ids as strings, like the JSON they are kept in)."""
    meta: dict = {}
    if "division.dmp" in files:
        meta["divisions"] = {f[0]: {"code": f[1], "name": f[2]} for f in _dmp(files, "division.dmp")}
    if "gencode.dmp" in files:
        meta["genetic_codes"] = {f[0]: {"abbreviation": f[1], "name": f[2], "amino_acids": f[3], "starts": f[4]} for f in _dmp(files, "gencode.dmp")}
    if "division.dmp" in files:  # a dump of NCBI's own (one made by TaxonKit from GTDB or ICTV has neither the table nor these nodes)
        meta["uninformative"] = list(UNINFORMATIVE)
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


def _taxdump(files: Files, links: str = GENOME) -> Rows:
    """Any NCBI-style taxdump (a TaxonKit ``create-taxdump`` one: gtdb-taxdump, ictv-taxdump; or NCBI's): ``nodes.dmp`` and ``names.dmp``,
    ``merged.dmp``, ``delnodes.dmp``, ``division.dmp`` and ``gencode.dmp`` when there, and ``taxid.map`` (``key<TAB>taxid[,taxid...]``) as links of
    kind ``links``, source ``taxid.map`` (a key of several taxids: the others in ``taxid.map/2``, ...)."""
    rows = _ncbi(files)
    if "taxid.map" not in files:
        return rows

    def map_links() -> Iterator[Link]:
        for line in files.lines("taxid.map"):
            if line.strip():
                key, _, taxids = line.rstrip("\r\n").partition("\t")
                for n, taxid in enumerate(taxids.split(",")):
                    yield Link(key, taxid, None, "taxid.map" if n == 0 else f"taxid.map/{n + 1}", links)

    return rows._replace(links=map_links())


# -- GTDB, Greengenes -------------------------------------------------------

_PREFIXES = {f"{rank[0]}__": rank for rank in GTDB_RANKS}  # d__ domain ... s__ species, as Taxon.lineage_string writes them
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


def _lineages(entries: Iterable[tuple[str, str]], sep: str, links: bool) -> Rows:
    """Nodes from ``d__A;p__B;...`` lineages (empty ranks like ``s__`` are skipped), and
    optionally the genome link (the first entry field) at the deepest node of each lineage."""
    nodes, leaf, rows = {ROOT.id: ROOT}, {}, []
    for accession, lineage in entries:
        if lineage not in leaf:
            parent = ROOT.id
            for part in map(str.strip, lineage.split(sep)):
                if len(part) > 3 and part[:3] in _PREFIXES:
                    if part not in nodes:
                        nodes[part] = Rec(part, parent, _PREFIXES[part[:3]], part[3:])
                    parent = part
            leaf[lineage] = parent
        if links:
            rows.append((accession, leaf[lineage]))
    return Rows(nodes.values(), links=rows)  # (a result with only the root is refused by ``source``)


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
    metadata = [n for n in files.names() if "metadata" in n]
    if not names:
        raise ValueError("gtdb: no taxonomy files (names without 'metadata', such as bac120_taxonomy_r232.tsv.gz)")
    if representatives and not metadata:
        raise ValueError("gtdb+representatives needs the metadata files too (names with 'metadata', such as bac120_metadata_r232.tsv.gz): none given")
    reps = {a for a, r in _metadata(files, metadata, "accession", "gtdb_representative") if r == "t"} if representatives else None
    if reps is not None and not reps:
        raise ValueError("gtdb+representatives: none of the genomes is a species representative in the metadata files")
    entries = (f[:2] for n in names for f in files.rows(n) if len(f) > 1 and (reps is None or f[0] in reps))
    return _lineages(entries, ";", links=True)  # type: ignore[arg-type]


#: The rule of ``gtdb:V+aliases:W``, measured by leave-out in experiments/gtdb_release_to_release (summary.md, "Aliases"): an old node is given an alias when more
#: than this share of its weight goes to one node of its own rank in the new release, and it has at least ``ALIAS_MIN_GENOMES`` genomes there.
ALIAS_THRESHOLD = 0.7
ALIAS_MIN_GENOMES = 2


def _old_units(species_of: dict[str, str], old_entries: Iterable[tuple[str, str]]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """The genomes of the other release that the new one has (the key as ``translate`` joins keys: the same, else the one stored version of the accession
    number): ``{old species: the new species of its genomes}`` and ``{old species: its lineage}`` (a species is the deepest node of a lineage)."""
    from .links import genome_key, split_accession

    by_number: dict[str, list[str]] = {}
    for key in species_of:
        by_number.setdefault(split_accession(key)[0], []).append(key)
    units: dict[str, list[str]] = {}
    lineage_of: dict[str, list[str]] = {}
    for accession, text in old_entries:
        key = genome_key(accession)
        if key not in species_of:
            found = by_number.get(split_accession(key)[0], ())
            key = found[0] if len(found) == 1 else ""
        parts = [part for part in map(str.strip, text.split(";")) if len(part) > 3 and part[:3] in _PREFIXES]
        if key and parts:
            units.setdefault(parts[-1], []).append(species_of[key])
            lineage_of[parts[-1]] = parts
    return units, lineage_of


def gtdb_aliases(nodes: Sequence[Rec], links: Iterable[tuple], old_entries: Iterable[tuple[str, str]]) -> tuple[dict[str, str], dict[str, int]]:
    """``({old name: node of the new release}, counts)``: what the names of an older (or newer) GTDB release now mean, from the genomes both classify.

    ``nodes`` and ``links`` are the new release (``(accession, species)``), ``old_entries`` the ``(accession, lineage)`` rows of the other release's
    taxonomy files.  An old node that is **not** a node of the new release is given the node of its own rank that holds more than :data:`ALIAS_THRESHOLD`
    of its weight (every species of the old node weighs 1, split among its genomes: the leaf weights and ``cap=True`` of ``translate``), if it has at least
    :data:`ALIAS_MIN_GENOMES` genomes there.  A name that exists in the new release never gets one, whatever its genomes now are: it is a node, ``status``
    says current.  The counts: ``shared`` genomes, and old names that ``exist``, got an ``alias``, have too ``few`` genomes or are ``split`` (no node holds enough)."""
    from .links import genome_key

    parent = {r.id: r.parent for r in nodes}
    rank = {r.id: r.rank for r in nodes}
    units, lineage_of = _old_units({genome_key(accession): node for accession, node, *_ in links}, old_entries)
    lineages: dict[str, dict[str, str]] = {}  # species of the new release -> its node at each rank
    weight: dict[str, Counter] = {}
    total: Counter = Counter()
    genomes: Counter = Counter()
    for unit, found in units.items():
        for species in found:
            if species not in lineages:
                lineages[species], node = {}, species
                while node is not None:
                    lineages[species][rank[node]] = node
                    node = parent[node]
            for part in lineage_of[unit]:
                if (target := lineages[species].get(_PREFIXES[part[:3]])) is not None:
                    weight.setdefault(part, Counter())[target] += 1 / len(found)
        for part in lineage_of[unit]:
            total[part] += 1
            genomes[part] += len(found)
    aliases: dict[str, str] = {}
    counts = {"shared": sum(len(f) for f in units.values()), "exist": 0, "alias": 0, "few": 0, "split": 0}
    for part, votes in weight.items():
        target, best = max(votes.items(), key=lambda item: (item[1], item[0]))
        outcome = "exist" if part in rank else "few" if genomes[part] < ALIAS_MIN_GENOMES else "alias" if best > ALIAS_THRESHOLD * total[part] * (1 + EPSILON) else "split"
        counts[outcome] += 1
        if outcome == "alias":
            aliases[part] = target
    return aliases, counts


def _with_aliases(rows: Rows, version: str | None, others: Sequence[str], cache_dir: str | Path | None, progress: Callable | None, tmp: str, provenance: dict) -> Rows:
    """``rows`` of a GTDB release with the aliases of :func:`gtdb_aliases` from each of the ``others`` (their taxonomy files are downloaded, or taken from
    ``cache_dir``).  The release nearest to this one comes first and wins a name that two of them have; each is recorded in ``provenance["aliases"]``."""
    order = list(_GTDB)
    nodes, links = list(rows.nodes), list(rows.links)
    aliases: dict[str, str] = {}
    for other in sorted(dict.fromkeys(others), key=lambda v: abs(order.index(v) - (order.index(version) if version in order else 0))):
        entry: dict = {"files": []}
        bundle = Files(_download_all(_gtdb_urls(other), cache_dir, progress, tmp, entry["files"].append))
        names = [n for n in bundle.names() if "metadata" not in n]
        found, counts = gtdb_aliases(nodes, links, ((f[0], f[1]) for n in names for f in bundle.rows(n) if len(f) > 1))
        taken = found.keys() & aliases.keys()
        aliases |= {old: new for old, new in found.items() if old not in aliases}
        provenance.setdefault("aliases", {})[f"gtdb:{other}"] = {"rule": f"own rank, more than {ALIAS_THRESHOLD} of the leaf weight, at least {ALIAS_MIN_GENOMES} genomes", "threshold": ALIAS_THRESHOLD, "min_genomes": ALIAS_MIN_GENOMES, **counts, "already aliased by a nearer release": len(taken), **entry}
    return rows._replace(nodes=nodes, links=links, aliases=[*rows.aliases, *aliases.items()])


def gtdb_links(
    version: str | None = None, files: Sequence[str | Path] = (), cache_dir: str | Path | None = None, progress: Callable | None = None, record: Record = lambda _: None,
    urls: Sequence[str] = (),
) -> Iterator[Link]:
    """The genome links ``(genome accession, NCBI taxid, organism name)`` of GTDB's metadata files (large
    downloads), source ``gtdb:VERSION``.  The taxids are those of the release, a snapshot that may be
    behind NCBI's own links.  ``files`` or ``urls`` (the bacteria and the archaea file, say) replace the release's own files; ``version`` is then a label.

    Give them to ``load("ncbi", assemblies=...)`` or ``ncbi.with_links(...)`` and GTDB
    and NCBI translate into each other through the genomes."""
    version = version or next(iter(_GTDB))
    if files and urls:
        raise ValueError("give files or urls, not both")
    if not (files or urls) and version not in _GTDB:
        raise ValueError(f"gtdb version {version!r}; choose from {', '.join(_GTDB)}")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Files(_local(files, record) if files else _download_all(urls or _gtdb_urls(version, metadata=True), cache_dir, progress, tmp, record))
        for accession, taxid, organism in _metadata(bundle, bundle.names(), "accession", "ncbi_taxid", "ncbi_organism_name"):
            if taxid and taxid.isascii() and taxid.isdigit():  # "none", "n/a" and empty mean no NCBI genome
                yield Link(accession, taxid, organism, f"gtdb:{version}")


def _taxmap(files: Sequence[str | Path]) -> Iterator[tuple[str, str]]:
    """``(acc.start.stop, column 6)`` of a SILVA taxmap (``taxmap_slv_*``, ``taxmap_embl-ebi_ena_*``): header skipped, one key per row."""
    bundle = Files(files)
    for name in bundle.names():
        for f in bundle.rows(name, skip=1):
            if len(f) == 6:
                yield f"{f[0]}.{f[1]}.{f[2]}", f[5]


def silva_seq_links(files: Sequence[str | Path], source: str = "silva-ena:138.2") -> Iterator[Link]:
    """The sequence links of a SILVA taxonomy: ``(acc.start.stop, SILVA node id)`` from a ``taxmap_slv_*`` file (e.g. SSU NR99 138.2), kind ``seq``.
    Give them to ``silva.with_links(...)``, and the NCBI side to :func:`ena_seq_links`."""
    for key, node in _taxmap(files):
        if node:
            yield Link(key, node, None, source, "seq")


def ena_seq_links(files: Sequence[str | Path], ncbi: Taxonomy, source: str = "silva-ena:138.2") -> Iterator[Link]:
    """The sequence links to NCBI from the ENA taxmap of the same SILVA release (``taxmap_embl-ebi_ena_*``): ``(acc.start.stop, NCBI node)``, kind
    ``seq``.  The taxid is that of the INSDC record when SILVA was built; a taxid that ``ncbi`` no longer has under that number is followed to its
    current node (merged), and a taxid that is not a number or that ``ncbi`` does not know gives no link (counted in one warning).
    Give them to ``ncbi.with_links(...)``."""
    rows = list(_taxmap(files))
    taxids = sorted({t for _, t in rows if t.isascii() and t.isdigit()})
    current = {t: (x.id if x else None) for t, x in zip(taxids, ncbi.many(taxids))}
    unknown = sum(current.get(t) is None for _, t in rows)
    if unknown:
        log.warning("%s: %d sequences have an NCBI taxid that the NCBI taxonomy does not have, and give no link", source, unknown)
    for key, taxid in rows:
        if current.get(taxid):
            yield Link(key, current[taxid], None, source, "seq")


def gtdb_silva_links(
    metadata: Sequence[str | Path], silva_taxmap: Sequence[str | Path], source: str = "gtdb-silva:232", min_identity: float | None = None
) -> Iterator[Link]:
    """The genome links to SILVA of GTDB's metadata files: ``(accession, SILVA node)`` for each genome whose best SSU hit
    (``ssu_silva_blast_subject_id``) is a sequence of the SILVA taxmap (``taxmap_slv_*``), kind ``genome``.  ``min_identity``: the
    least percent identity of that hit (``ssu_silva_blast_perc_identity``); ``None`` keeps every hit.  A BLAST best hit, not a
    classification.  Give them to ``silva.with_links(...)``; the GTDB side has its own genome links."""
    nodes = dict(_taxmap(silva_taxmap))
    bundle = Files(metadata)
    for accession, subject, identity in _metadata(bundle, bundle.names(), "accession", "ssu_silva_blast_subject_id", "ssu_silva_blast_perc_identity"):
        node = nodes.get(subject or "")
        if node is None or (min_identity is not None and not _at_least(identity, min_identity)):
            continue
        yield Link(accession, node, None, source, "genome")


def _at_least(value: str | None, least: float) -> bool:
    """``value`` is a number (a percentage in a metadata file, e.g. ``98.5``) and at least ``least``; ``none`` and empty are not."""
    try:
        return float(value or "") >= least
    except ValueError:
        return False


def _greengenes(files: Files) -> Rows:
    rows = (f for n in files.names() for f in files.rows(n) if len(f) > 1 and f[0] != "Feature ID")
    return _lineages(((f[0], f[1]) for f in rows), ";", links=False)


# -- SILVA, Open Tree of Life, custom ---------------------------------------


def _silva(files: Files) -> Rows:
    """``tax_slv_*.txt``: ``Archaea;Nanoarchaeota;\\t<id>\\t<rank>\\t...`` (a path of names per taxon)."""
    taxa = [(f[0].rstrip(";").split(";"), f[1], f[2]) for n in files.names() for f in files.rows(n) if len(f) > 2]
    ids = {";".join(path): id for path, id, _ in taxa}
    return Rows([ROOT, *(Rec(id, ids.get(";".join(path[:-1]), ROOT.id), rank, path[-1]) for path, id, rank in taxa)])


def _ott(files: Files) -> Rows:
    """``taxonomy.tsv`` (``uid | parent | name | rank | sourceinfo | ...``), ``forwards.tsv`` and ``synonyms.tsv``.  The NCBI taxids of
    ``sourceinfo`` are not links here: :func:`ott_ncbi_links` makes them, against an NCBI taxonomy."""
    return Rows(
        (Rec(f[0], f[1], f[3], f[2]) for f in _dmp(files, "taxonomy.tsv", skip=1)),
        ((f[1], f[0], f[2]) for f in _dmp(files, "synonyms.tsv", skip=1)) if "synonyms.tsv" in files else (),
        (f for f in files.rows("forwards.tsv", skip=1) if f != [""]) if "forwards.tsv" in files else (),  # type: ignore[arg-type]
    )


def _ott_taxids(files: Files) -> list[tuple[str, str]]:
    """``(NCBI taxid, OTT node)`` for each ``ncbi:VALUE`` of ``sourceinfo``, each value of a node once.  A value that is not a taxid
    (digits, no leading zero: ``0562`` is not NCBI's 562; no ``int()``, which refuses long strings) gives no pair, and one warning names it."""
    pairs: list[tuple[str, str]] = []
    bad: Counter[str] = Counter()
    for f in _dmp(files, "taxonomy.tsv", skip=1):
        for value in dict.fromkeys(item[5:] for item in (f[4].split(",") if len(f) > 4 else ()) if item.startswith("ncbi:")):
            if value.isascii() and value.isdigit() and (value == "0" or value[0] != "0"):
                pairs.append((value, f[0]))
            else:
                bad[value] += 1
    if bad:
        log.warning("ott: %d sourceinfo entries ncbi:VALUE have a value that is not a taxid (digits, no leading zero) and give no link (%s)", sum(bad.values()), ", ".join(map(repr, list(bad)[:5])))
    return pairs


def _taxid_key(key: str) -> tuple[int, int, str, str]:
    """Numeric ids by value (without ``int()``, which refuses >4300 digits), then non-numeric ids."""
    return (0, len(stripped := key.lstrip("0")), stripped, key) if key.isascii() and key.isdigit() else (1, 0, key, key)


def ott_ncbi_links(files: Sequence[str | Path], ncbi: Taxonomy, source: str = "ott/ncbi") -> Iterator[Link]:
    """The links from NCBI taxids to the nodes of an Open Tree taxonomy: ``ncbi:562`` in ``sourceinfo`` is the link ``562 -> node``, kind
    ``ncbi``.  ``ncbi`` is the NCBI taxonomy the taxids are read against: a taxid that it no longer has under that number is followed to its
    current node (merged), as in ``ena_seq_links``.  A taxid that ``ncbi`` does not know gives no link, and one warning counts them.  Two OTT
    nodes that come to the same NCBI node are ambiguous, as a key of several nodes is anywhere in omnitax: no link, and one warning.  Give them
    to ``ott.with_links(...)``; ``source`` labels them (``ott:3.7.3/ncbi`` says which Open Tree version they come from)."""
    pairs = _ott_taxids(Files(files))
    taxids = sorted({t for t, _ in pairs})
    current = {t: (x.id if x else None) for t, x in zip(taxids, ncbi.many(taxids))}
    unknown = sum(current[t] is None for t, _ in pairs)
    if unknown:
        log.warning("%s: %d NCBI taxids of the OTT nodes are not in the NCBI taxonomy and give no link", source, unknown)
    owners: dict[str, set[str]] = {}  # NCBI node -> the OTT nodes that carry one of its taxids
    for taxid, node in pairs:
        if current[taxid] is not None:
            owners.setdefault(current[taxid], set()).add(node)
    ambiguous = sorted((k for k, nodes in owners.items() if len(nodes) > 1), key=_taxid_key)
    if ambiguous:
        log.warning("%s: %d NCBI nodes are carried by more than one OTT node and get no link (%s)", source, len(ambiguous), ", ".join(ambiguous[:5]))
    for key in sorted(owners, key=_taxid_key):
        if len(owners[key]) == 1:
            yield Link(key, next(iter(owners[key])), None, source, "ncbi")


def _custom(files: Files, columns: Sequence[str] = ("id", "parent", "rank", "name"), sep: str = "\t", header: bool = False) -> Rows:
    """A delimited file; ``columns`` names its columns (``id`` and ``parent`` are required, others
    may be anything, e.g. ``"-"``).  A node without ``name`` is named by its id, without ``rank``
    ``no rank``; a blank parent (or its own id) makes a root."""
    if not {"id", "parent"} <= set(columns):
        raise ValueError("custom taxonomies need the columns 'id' and 'parent'")
    at = {name: columns.index(name) for name in ("id", "parent", "rank", "name") if name in columns}

    def recs() -> Iterator[Rec]:
        for name in files.names():
            for number, f in enumerate(files.rows(name, sep), 1):
                if number <= int(header) or f == [""]:  # the header line, blank lines
                    continue
                if len(f) < len(columns):
                    raise ValueError(f"{name}:{number} has {len(f)} columns, not the {len(columns)} of {','.join(columns)} (wrong separator? {sep!r} was used)")
                yield Rec(f[at["id"]], f[at["parent"]], f[at["rank"]] if "rank" in at else "no rank", f[at["name"]] if "name" in at else f[at["id"]])

    return Rows(recs())


# -- load ---------------------------------------------------------------------


class Spec(NamedTuple):
    versions: tuple[str, ...]  # the first one is the default
    urls: Callable[[str], list[str]] | None
    parse: Callable[..., Rows]


SPECS: dict[str, Spec] = {
    "ncbi": Spec((), lambda v: _ncbi_urls(v), _ncbi),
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
    "taxdump": Spec((), None, _taxdump),
}


def parse_spec(spec: str) -> tuple[str, str | None, dict[str, Any]]:
    """``kind[:version][+modifier...]`` as ``(kind, version, options)`` for :func:`source`.
    Modifiers: ``gtdb:232+representatives``; ``gtdb:232+aliases:226`` (aliases for the names of release 226 that 232 no longer has, derived from
    the genomes both releases classify; repeatable); ``ncbi+assemblies`` (NCBI's assembly summaries as genomes); ``ncbi+gtdb:232`` (the NCBI taxids of GTDB 232's genomes)."""
    head, *modifiers = spec.split("+")
    kind, _, version = head.partition(":")
    options: dict[str, Any] = {}
    for modifier in modifiers:
        if kind == "gtdb" and modifier == "representatives":
            options["representatives"] = True
        elif kind == "gtdb" and modifier.startswith("aliases:"):
            if not modifier[8:]:
                raise ValueError("+aliases: needs a GTDB version, e.g. gtdb:232+aliases:226")
            options.setdefault("aliases", []).append(modifier[8:])
        elif kind == "ncbi" and modifier == "assemblies":
            options["assemblies"] = True
        elif kind == "ncbi" and modifier.startswith("gtdb:"):
            if not modifier[5:]:
                raise ValueError("+gtdb: needs a GTDB version, e.g. ncbi+gtdb:232")
            options["gtdb_links"] = modifier[5:]
        else:
            raise ValueError(f"unknown modifier +{modifier} of {kind}")
    return kind, version or None, options


def _check_aliases(kind: str, version: str | None, aliases: Sequence[str] | None) -> None:
    """``+aliases:V`` is for a GTDB release, from other GTDB releases that exist."""
    if not aliases:
        return
    if kind != "gtdb":
        raise ValueError(f"aliases are derived for GTDB releases, not for {kind}")
    if bad := [v for v in aliases if v not in _GTDB or v == (version or next(iter(_GTDB)))]:
        raise ValueError(f"+aliases:{bad[0]}: another GTDB release than gtdb:{version or next(iter(_GTDB))} is needed; choose from {', '.join(v for v in _GTDB if v != (version or next(iter(_GTDB))))}")


def check_spec(spec: str, own: Iterable[str] = ()) -> None:
    """Refuse a spec that cannot be built, before anything is read or downloaded: an unknown kind, modifier or version (also that of ``+gtdb:``),
    or a kind that has no download (``custom``, ``taxdump``) and no files or URLs of its own.  ``own``: the kinds that have files or URLs given
    (their version is a label then; ``gtdb-links`` is the kind of the GTDB metadata of ``+gtdb:``).  Nothing is requested here: an NCBI date is
    refused when it cannot be a dump (a bad date, before the archive, in the future), and :func:`check_specs` then asks the archive."""
    kind, version, options = parse_spec(spec)
    if kind not in SPECS:
        raise ValueError(f"unknown kind {kind!r}; choose from {', '.join(SPECS)}")
    found = SPECS[kind]
    if (linked := options.get("gtdb_links")) and linked not in _GTDB and "gtdb-links" not in own:
        raise ValueError(f"gtdb version {linked!r} (of {spec}); choose from {', '.join(_GTDB)}")
    _check_aliases(kind, version, options.get("aliases"))
    if kind in own:
        return
    if found.urls is None:
        raise ValueError(f"{spec}: {kind} has no download: give its file with --file {kind}=PATH")
    if found.versions and version and version not in found.versions:
        raise ValueError(f"{kind} version {version!r}; choose from {', '.join(found.versions)}")
    if kind == "ncbi":
        _ncbi_date(version)


def check_specs(specs: Sequence[str], own: Iterable[str] = ()) -> None:
    """Refuse specs that cannot be built (see :func:`check_spec`) and specs that make the same taxonomy (the same kind and version, the default version resolved): the second would replace the first in a file,
    so ``ncbi+assemblies`` and ``ncbi+gtdb:232`` must be one spec, ``ncbi+assemblies+gtdb:232``.  Nothing is downloaded; what is decided offline is decided first, then
    the NCBI dates that are not those of the current dump are looked up in the archive's listing (one small request, none for ``--file`` or ``--source-url``)."""
    own = set(own)
    for spec in specs:
        check_spec(spec, own)
    seen: dict[tuple[str, str | None], list[str]] = {}
    for spec in specs:
        kind, version, _ = parse_spec(spec)
        default = SPECS[kind].versions[0] if kind in SPECS and SPECS[kind].versions else "current" if kind == "ncbi" else None
        seen.setdefault((kind, version or default), []).append(spec)
    for (kind, version), same in seen.items():
        if len(same) > 1:
            heads = {s.split("+")[0] for s in same}
            modifiers = [m for s in same for m in s.split("+")[1:]]
            combined = "+".join([min(heads, key=len), *dict.fromkeys(modifiers)])
            raise ValueError(f"{kind}{':' + version if version else ''} is given {len(same)} times ({', '.join(same)}): each taxonomy is one spec, and the modifiers combine with +; did you mean {combined}?")
    if "ncbi" not in own:
        for kind, version in seen:
            if kind == "ncbi" and version != "current":
                _ncbi_urls(version)  # the archive has it, or it is the day of the current dump


def _expect(items: Iterable, what: str) -> Iterator:
    """``items``, and an error at their end if there were none: a wrong option or file must not give an empty result."""
    count = 0
    for item in items:
        count += 1
        yield item
    if not count:
        raise ValueError(what)


def _nonempty_nodes(nodes: Iterable[Rec], kind: str) -> Iterator[Rec]:
    """``nodes``, and an error at their end if none was read (the synthetic ``root`` of taxonomies with several top nodes does not count)."""
    count = 0
    for rec in nodes:
        count += rec is not ROOT
        yield rec
    if not count:
        raise ValueError(f"no {kind} nodes were read: are the files the right ones (and the separator and columns, for custom)?")


def _dump_date(version: str | None, date: str | None) -> str | None:
    """The version of an NCBI dump is its date; a date asked for must be the dump's, a label is a label."""
    if version in (None, "current"):
        return date or version
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", version) and date and date != version:
        raise ValueError(f"the NCBI dump is of {date}, not {version}")
    return version


def _where(kind: str, version: str | None, files: Sequence[str | Path] | None, urls: Sequence[str] | None, options: dict, link_own: bool) -> tuple[Spec, str | None, list[str]]:
    """The spec of ``kind``, the version and the URLs to download (none for local ``files``); everything that can be wrong is refused here, before a download."""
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
        version = version or (spec.versions[0] if spec.versions else None)
        if spec.versions and version not in spec.versions:
            raise ValueError(f"{kind} version {version!r}; choose from {', '.join(spec.versions)}")
        urls = spec.urls(version)
        if options.get("representatives"):
            urls += _gtdb_urls(version, metadata=True)
    if options.get("representatives") and urls and not any("metadata" in _url_name(url) for url in urls):
        raise ValueError("gtdb+representatives needs the metadata files too: add their URLs (names with 'metadata') to the source URLs")
    if (linked := options.get("gtdb_links")) and not link_own and linked not in _GTDB:
        raise ValueError(f"gtdb version {linked!r}; choose from {', '.join(_GTDB)}")
    _check_aliases(kind, version, options.get("aliases"))
    return spec, version, list(urls)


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
    link_urls: Sequence[str] = (),
    overlay: Sequence[str | Path] | None = None,
    **options: Any,
) -> Iterator[tuple[Rows, str | None, dict]]:
    """``(rows, version, provenance)`` of a taxonomy; the rows are streams over files that live
    (when downloaded without ``cache_dir``) until the block ends.  Arguments as in :func:`load`;
    ``link_files`` or ``link_urls`` are the metadata files for ``gtdb_links`` (local, or to download).  ``overlay``: overlays (overlay SQLite or JSON files, see :mod:`omnitax.overlay`) applied in turn, their files recorded with ``"role": "overlay"``.  ``provenance`` is ``{"files": [...]}``, one
    ``{"source", "size", "sha256", "verified"}`` for each file of the tree (the URL, or the path of a local file;
    ``verified``: ``"md5"`` when a download matched the checksum its publisher gives), and under ``"link_sources"``
    the files of each source of links by label.  Streams add theirs when they are read to the end, so
    the dict is complete once the rows have been consumed."""
    if link_files and link_urls:
        raise ValueError("give link_files or link_urls, not both")
    spec, version, urls = _where(kind, version, files, urls, options, bool(link_files or link_urls))
    provenance: dict = {"files": [], "link_sources": {}}
    record = provenance["files"].append

    def sink(label: str) -> Record:  # the files of a source of links are its own, not the tree's
        return provenance["link_sources"].setdefault(label, {"files": []})["files"].append

    genomes = []  # the genomes of an NCBI taxonomy come from rows or from these sources
    if assemblies := options.pop("assemblies", None):
        genomes.append(_expect(ncbi_assemblies(cache_dir, sink("ncbi-assemblies")), "+assemblies: the assembly summaries have no genomes") if assemblies is True else assemblies)
    if gtdb_version := options.pop("gtdb_links", None):
        genomes.append(_expect(gtdb_links(gtdb_version, link_files, cache_dir, progress, sink(f"gtdb:{gtdb_version}"), link_urls), f"+gtdb:{gtdb_version}: the metadata files give no genomes with an NCBI taxid"))
    if genomes:
        options["assemblies"] = chain(*genomes)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Files(_local(files, record) if files else _download_all(urls, cache_dir, progress, tmp, record))
        if kind == "ncbi":
            version = _dump_date(version, bundle.date)
        others = options.pop("aliases", None)
        rows = spec.parse(bundle, **options)
        rows = rows._replace(nodes=_nonempty_nodes(rows.nodes, kind))
        if others:
            rows = _with_aliases(rows, version, others, cache_dir, progress, tmp, provenance)
        if options.get("representatives"):
            rows = rows._replace(links=_expect(rows.links, "gtdb+representatives: no genome of the taxonomy files is a species representative in the metadata files"))
        if overlay:  # validated here, before anything is written; the files are recorded with their role
            from .overlay import apply_all

            rows, entries = apply_all(rows, overlay)
            provenance["files"] += entries
        yield rows, version, provenance


def load(kind: str, version: str | None = None, files: Sequence[str | Path] | None = None, urls: Sequence[str] | None = None, *, path: str | Path | None = None, fuzzy: bool | None = None, **options: Any) -> Taxonomy:
    """Parse a taxonomy into a SQLite file and open it: a temporary one that :meth:`Taxonomy.close` removes (``$OMNITAX_TMPDIR`` or the system's
    temporary directory; NCBI's takes about 1.5 GB, so check that it is not a RAM disk that is too small), or ``path``, where it stays as
    ``omnitax build`` leaves it (and replaces ``kind:version`` of that file).  ``fuzzy``: the fuzzy-search index (default: for ``path``, not for a temporary file).  See :meth:`Taxonomy.build`.

    ``kind``: ``ncbi``, ``gtdb``, ``silva``, ``greengenes``, ``ott``, ``custom`` or ``taxdump`` (any NCBI-style dump: ``files=`` a directory or tarball, e.g. of gtdb-taxdump or ictv-taxdump).
    ``version``: a release (default: the newest supported, see ``SPECS``); for ``ncbi`` a date (``2026-11-26``: the monthly archive,
    from 2018-12-01 on the first of each month, or the day of the current dump), default the current dump, whose date is its version.
    ``files``: local files (or directories) instead of a download; ``urls``: your own URLs
    instead of the defaults; ``version`` is then only a label.  ``cache_dir=``: keep downloads there and reuse them (delete a file to
    refresh); without it downloads live in a temporary directory while parsing.
    ``progress=``: a callback ``(name, bytes done, total)`` for downloads.
    ``options``: ``ncbi``: ``assemblies=True`` (or ``(accession, taxid[, organism])`` rows) and ``gtdb_links="232"``;
    ``gtdb``: ``representatives=True`` keeps only species-representative genomes (as multitax's
    ``convert``; downloads the metadata files too); ``custom``: ``columns``, ``sep``, ``header``.
    """
    with source(kind, version, files, urls=urls, **options) as (rows, version, provenance):
        return Taxonomy.build(rows, kind, version, provenance, path=path, fuzzy=fuzzy)
