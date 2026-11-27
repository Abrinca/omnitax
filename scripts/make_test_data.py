#!/usr/bin/env python3
"""Cut small, consistent subsets of the real taxonomy sources into ``tests/data/real/`` (see the README written there).

    uv run python scripts/make_test_data.py [--cache DIR] [--out tests/data/real]

``--cache`` is a directory with the full source files; what is missing is downloaded into it (NCBI's assembly summaries are 2 GB: it takes a while).
Standard library only.  The subsets are *consistent*: every node has all its ancestors, every link points at a node that is there, merged and deleted ids are
the real ones of the dump.  Running it again on newer sources shows what changed upstream (the README records the sha256 of every full file it read), and a
format change makes the loaders' tests fail.

What is kept is chosen by organism (``CLADES``, ``NAMES``): the genomes of the GTDB clades (all of the small ones, a few per species of the big ones), the
NCBI taxids of those genomes, the taxa named in ``NAMES`` and their ancestors, the assembly summary rows of the genomes, and the same taxa in SILVA, Greengenes2,
Open Tree and the ICTV dump.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import sys
import tarfile
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

csv.field_size_limit(10**9)

NCBI_DUMP = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/new_taxdump/new_taxdump.tar.gz"
ASSEMBLIES = ("https://ftp.ncbi.nlm.nih.gov/genomes/refseq/assembly_summary_refseq.txt", "https://ftp.ncbi.nlm.nih.gov/genomes/genbank/assembly_summary_genbank.txt")
GTDB = "https://data.gtdb.ecogenomic.org/releases/release{major}/{major}.0/{prefix}_{kind}_r{major}.tsv.gz"
SILVA = "https://www.arb-silva.de/fileadmin/silva_databases/release_138_2/Exports/taxonomy/tax_slv_ssu_138.2.txt.gz"
GREENGENES = "https://ftp.microbio.me/greengenes_release/2024.09/2024.09.taxonomy.id.tsv.gz"
OTT = "https://files.opentreeoflife.org/ott/ott3.7.3/ott3.7.3.tgz"
ICTV = "https://github.com/shenwei356/ictv-taxdump/releases/download/v40.1.0/ictv-taxdump.tar.gz"
GTDB_TAXDUMP = "https://github.com/shenwei356/gtdb-taxdump/releases/download/v0.7.0/gtdb-taxdump-R232.tar.gz"

#: GTDB r232 clades: (a substring of the ``gtdb_taxonomy`` lineage, genomes kept per species, most species kept: ``None`` all)
CLADES = [
    (";g__Escherichia;", 3, None),  # + K-12 MG1655, below
    (";g__Pseudomonas;", 2, None),
    (";g__Arenimonas;", 3, None),
    (";g__Ruminococcoides;", 2, None),
    (";g__Thiolapillus;", 3, None),
    (";g__Sedimenticola", 3, None),
    (";o__Aenigmatarchaeales;", 3, None),
    (";o__Woesearchaeales;", 1, 100),
    ("UBA920", 2, None),
    (";g__Micavibrio;", 2, None),
    (";f__Micavibrionaceae;", 1, 40),
]
EXTRA_GENOMES = ["GCF_000005845.2"]  # E. coli K-12 MG1655, the reference genome (and its GenBank twin)
MORE_ACCESSIONS = ["GCF_009858895.2"]  # SARS-CoV-2 (its category is "na": not a reference genome by the summary's column)
#: taxa kept in NCBI, SILVA, Greengenes2, OTT and ICTV (by name; missing ones are reported), with their ancestors
NAMES = [
    "Escherichia coli", "Escherichia coli K-12", "Escherichia", "Shigella", "Pseudomonas", "Arenimonas", "Ruminococcus", "Ruminococcoides", "Thiolapillus", "Sedimenticola",
    "Aenigmatarchaeales", "Woesearchaeales", "Candidatus Patescibacteria group", "Micavibrionaceae", "Micavibrio", "Morus", "Homo sapiens", "Saccharomyces cerevisiae",
    "Severe acute respiratory syndrome coronavirus 2", "Xanthomonadaceae", "Bacteroides fragilis", "Escherichia virus T4",
]
HOMONYMS = ["Morus"]  # all taxa of the name, with their unique names
PLACEHOLDER_GENERA = ["Escherichia", "Pseudomonas"]  # NCBI keeps informal species ("Escherichia sp. X", specified_species 0) below them
PLACEHOLDERS = 12  # per genus, and under the family Xanthomonadaceae
UNINFORMATIVE = ["12908", "28384", "48479"]  # NCBI's unclassified, other and environmental samples
MORE_ASSEMBLIES = {"Homo sapiens": 1, "Saccharomyces cerevisiae": 1, "Severe acute respiratory syndrome coronavirus 2": 1}  # reference genomes of taxa with no GTDB genomes: rows kept per name

LICENCES = {  # checked on the pages named, 2026-11-26
    "NCBI taxonomy and assembly summaries": "no restrictions by NCBI, \"NCBI itself places no restrictions on the use or distribution of the data\"; submitters of the original data may claim rights NCBI cannot assess (https://www.ncbi.nlm.nih.gov/home/about/policies/)",
    "GTDB": "CC BY-SA 4.0, share-alike (https://gtdb.ecogenomic.org/licenses)",
    "SILVA": "CC BY 4.0 (https://www.arb-silva.de/silva-license-information/)",
    "Greengenes2": "BSD 3-clause, \"the data are released under a BSD-3 clause license\" (McDonald et al., Nature Biotechnology 42:715, 2024; also `00LICENSE` of https://ftp.microbio.me/greengenes_release/2024.09/)",
    "Open Tree Taxonomy (OTT)": "CC0 \"where not limited by pre-existing terms of use\" (https://tree.opentreeoflife.org/about/licenses); OTT merges NCBI, GBIF, IRMNG, SILVA and others and says it uses only limited information of them (its release notes)",
    "ictv-taxdump": "MIT for the builder (https://github.com/shenwei356/ictv-taxdump); the ICTV taxonomy it holds is CC BY 4.0 (https://ictv.global/msl)",
    "gtdb-taxdump": "MIT for the builder (https://github.com/shenwei356/gtdb-taxdump), of GTDB data under CC BY-SA 4.0",
}


def log(*what: object) -> None:
    print(f"[{time.strftime('%H:%M:%S')}]", *what, file=sys.stderr, flush=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(cache: Path, url: str, name: str | None = None) -> Path:
    """The file of ``url`` in ``cache`` (downloaded if it is not there)."""
    path = cache / (name or url.rsplit("/", 1)[1])
    if not path.exists():
        log("downloading", url)
        urllib.request.urlretrieve(url, path)
    return path


def lines(path: Path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8", newline="") as f:
        yield from (line.rstrip("\n") for line in f)


def write_gz(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as f:
        f.write(text.encode())


def write_tar(path: Path, members: dict[str, str], mtime: int, root: str = "") -> None:
    """A ``.tar.gz`` of text members, with fixed modification times (a dump is dated by those of its files)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, text in sorted(members.items()):
            data = text.encode()
            info = tarfile.TarInfo(f"{root}/{name}" if root else name)
            info.size, info.mtime = len(data), mtime
            tar.addfile(info, io.BytesIO(data))


# -- GTDB ---------------------------------------------------------------------------


_ROWS: dict[int, list[dict[str, str]]] = {}


def gtdb_rows(cache: Path, major: int) -> list[dict[str, str]]:
    """The metadata rows of a GTDB release (read once)."""
    if major in _ROWS:
        return _ROWS[major]
    rows = _ROWS[major] = []
    for prefix in ("ar53", "bac120"):
        with gzip.open(fetch(cache, GTDB.format(major=major, prefix=prefix, kind="metadata")), "rt") as f:
            rows += [{**r, "_prefix": prefix} for r in csv.DictReader(f, delimiter="\t")]
    return rows


def choose_genomes(rows: list[dict[str, str]]) -> list[str]:
    """The accessions kept: per clade, up to ``per`` genomes of each species (the representative first), the first ``most`` species by name."""
    chosen: dict[str, None] = {}
    for needle, per, most in CLADES:
        by_species: dict[str, list[dict[str, str]]] = defaultdict(list)
        for r in rows:
            if needle in r["gtdb_taxonomy"] + ";":
                by_species[r["gtdb_taxonomy"].split(";")[-1]].append(r)
        for species in sorted(by_species)[:most]:
            for r in sorted(by_species[species], key=lambda r: (r["gtdb_representative"] != "t", r["accession"]))[:per]:
                chosen[r["accession"]] = None
    for r in rows:
        if r["accession"][3:] in EXTRA_GENOMES:
            chosen[r["accession"]] = None
    return list(chosen)


def write_gtdb(cache: Path, out: Path, major: int, keep: set[str]) -> list[dict[str, str]]:
    """The taxonomy and the reduced metadata of the genomes ``keep`` in release ``major``; returns their metadata rows."""
    metadata = [r for r in gtdb_rows(cache, major) if r["accession"] in keep]
    columns = ["accession", "gtdb_representative", "gtdb_taxonomy", "ncbi_taxid", "ncbi_organism_name"]
    for prefix in ("ar53", "bac120"):
        mine = [r for r in metadata if r["_prefix"] == prefix]
        text = "\t".join(columns) + "\n" + "".join("\t".join(r[c] for c in columns) + "\n" for r in mine)
        write_gz(out / "gtdb" / f"r{major}" / f"{prefix}_metadata_r{major}.tsv.gz", text)
        write_gz(out / "gtdb" / f"r{major}" / f"{prefix}_taxonomy_r{major}.tsv.gz", "".join(f"{r['accession']}\t{r['gtdb_taxonomy']}\n" for r in mine))
    log(f"GTDB r{major}: {len(metadata):,} genomes")
    return metadata


# -- NCBI ---------------------------------------------------------------------------


def dmp(text_lines):
    for line in text_lines:
        yield [f.strip() for f in line.rstrip("\t|").split("\t|\t")] if line else []


def read_dump(path: Path):
    """The members of a new_taxdump we need as ``{name: [lines]}``, and the modification time of the dump's files."""
    members, mtime = {}, 0
    with tarfile.open(path) as tar:
        for info in tar:
            if info.name in ("nodes.dmp", "names.dmp", "merged.dmp", "delnodes.dmp", "division.dmp", "gencode.dmp"):
                members[info.name] = tar.extractfile(info).read().decode().splitlines()  # type: ignore[union-attr]
                mtime = max(mtime, int(info.mtime))
    return members, mtime


def ncbi_subset(dump: dict[str, list[str]], genome_taxids: set[str], extra_taxids: set[str]) -> dict[str, str]:  # noqa: C901 (the steps of one pass over the dump, in the order they are told in the README)
    nodes: dict[str, str] = {}
    parent: dict[str, str] = {}
    rank: dict[str, str] = {}
    informal: dict[str, list[str]] = defaultdict(list)
    children: dict[str, list[str]] = defaultdict(list)
    for line in dump["nodes.dmp"]:
        f = [x.strip() for x in line.rstrip("\t|").split("\t|\t")]
        nodes[f[0]], parent[f[0]], rank[f[0]] = line, f[1], f[2]
        children[f[1]].append(f[0])
        if f[2] == "species" and f[15] == "0":
            informal[f[1]].append(f[0])
    names: dict[str, list[str]] = defaultdict(list)
    by_name: dict[str, list[str]] = defaultdict(list)
    for line in dump["names.dmp"]:
        f = [x.strip() for x in line.rstrip("\t|").split("\t|\t")]
        names[f[0]].append(line)
        if f[3] == "scientific name":
            by_name[f[1]].append(f[0])
    merged = {f[0]: f[1] for f in dmp(dump["merged.dmp"]) if f}
    deleted = [f[0] for f in dmp(dump["delnodes.dmp"]) if f]
    seeds = {merged.get(t, t) for t in genome_taxids} | set(extra_taxids) | set(UNINFORMATIVE)  # a genome's merged taxid is kept as a merged id (below), and its target as a node
    for name in NAMES:
        found = [t for t in by_name.get(name, []) if t in nodes]
        if not found:
            log("  NCBI: no taxon named", name)
        seeds.update(found if name in HOMONYMS else found[:1])
    for taxon in [t for n in HOMONYMS for t in by_name.get(n, [])]:  # a homonym with its species, so both of its meanings have something below them
        seeds.update(children[taxon][:3])
    for genus in PLACEHOLDER_GENERA:  # informal species, from the genus and from the families of the placeholder-heavy GlobDB cases
        for taxon in by_name.get(genus, [])[:1]:
            seeds.update(informal[taxon][:PLACEHOLDERS])
    for family in ("Xanthomonadaceae", "Oscillospiraceae", "Enterobacteriaceae"):
        for taxon in by_name.get(family, [])[:1]:
            seeds.update(informal[taxon][:PLACEHOLDERS])
    for env in UNINFORMATIVE:  # members of the uninformative nodes
        seeds.update(children[env][:5])
    seeds.discard("")
    keep: set[str] = set()
    for taxon in seeds:
        while taxon in nodes and taxon not in keep:
            keep.add(taxon)
            taxon = parent[taxon] if parent[taxon] != taxon else ""
    chain_ends = {old: new for old, new in merged.items() if new in merged}  # merged ids whose target was merged again (a chain)
    sample = {old for old, new in merged.items() if new in keep}
    pairs = dict(sorted(((o, merged[o]) for o in sample), key=lambda p: int(p[0]))[:60])
    pairs.update((t, merged[t]) for t in genome_taxids if t in merged)  # every merged id a kept genome is linked by
    for old in list(chain_ends)[:6]:  # a few chains, followed to a live node when there is one
        step, hops = old, 0
        while step in merged and hops < 10:
            pairs[step] = merged[step]
            step, hops = merged[step], hops + 1
        pairs[old] = merged[old]
        taxon = step
        while taxon in nodes and taxon not in keep:
            keep.add(taxon)
            taxon = parent[taxon] if parent[taxon] != taxon else ""
    reused = sorted((set(deleted) | set(merged)) & set(nodes), key=int)  # an id that is deleted or merged and a live node: a reused taxid
    log(f"NCBI: {len(keep):,} nodes, {len(pairs):,} merged ({len([o for o in pairs if pairs[o] in merged])} of them into another merged id), reused ids in the dump: {len(reused)} {reused[:5]}")
    for taxon in reused[:3]:
        while taxon in nodes and taxon not in keep:
            keep.add(taxon)
            taxon = parent[taxon] if parent[taxon] != taxon else ""
    deleted_kept = sorted(set(deleted[:: max(1, len(deleted) // 25)]) | set(reused[:3]) | (set(deleted) & set(genome_taxids)), key=int)  # a sample, and the deleted ids of kept genomes
    return {
        "nodes.dmp": "".join(nodes[t] + "\n" for t in sorted(keep, key=int)),
        "names.dmp": "".join(line + "\n" for t in sorted(keep, key=int) for line in names[t]),
        "merged.dmp": "".join(f"{o}\t|\t{n}\t|\n" for o, n in sorted(pairs.items(), key=lambda p: int(p[0]))),
        "delnodes.dmp": "".join(f"{t}\t|\n" for t in deleted_kept),
        "division.dmp": "".join(line + "\n" for line in dump["division.dmp"]),
        "gencode.dmp": "".join(line + "\n" for line in dump["gencode.dmp"]),
    }


def assembly_subset(cache: Path, out: Path, accessions: set[str]) -> tuple[set[str], int]:
    """The assembly summary rows of the genomes (both databases, and the twin of each: GCA_ and GCF_ of one number), plus reference genomes by organism name."""
    numbers = {a[7:].split(".")[0] for a in accessions} | {a[4:].split(".")[0] for a in MORE_ACCESSIONS}  # RS_GCF_000005845.2 -> 000005845
    taxids: set[str] = set()
    total = 0
    for url in ASSEMBLIES:
        path = fetch(cache, url)
        header, rows, taken = [], [], dict.fromkeys(MORE_ASSEMBLIES, 0)
        for line in lines(path):
            if line.startswith("#"):
                header.append(line)
                continue
            f = line.split("\t")
            more = next((n for n in MORE_ASSEMBLIES if f[4] == "reference genome" and f[10] == "latest" and f[7].startswith(n) and taken[n] < MORE_ASSEMBLIES[n]), None)
            if f[0][4:].split(".")[0] in numbers or more:
                if more:
                    taken[more] += 1
                rows.append(line)
                taxids.update([f[5], f[6]])
        write_gz(out / "ncbi" / (path.name + ".gz"), "".join(h + "\n" for h in header) + "".join(r + "\n" for r in rows))
        log(f"{path.name}: {len(rows):,} rows")
        total += len(rows)
    return taxids, total


# -- the others ---------------------------------------------------------------------


def silva_subset(cache: Path, out: Path) -> int:
    words = {"Escherichia-Shigella", "Pseudomonas", "Arenimonas", "Ruminococcus", "Sedimenticola", "Thiolapillus", "Woesearchaeia", "Woesearchaeota", "Aenigmarchaeota",
             "Aenigmarchaeia", "Patescibacteria", "Micavibrio", "Micavibrionaceae", "Homo", "Saccharomyces", "Morus", "Enterobacteriaceae", "Xanthomonadaceae"}
    rows = [line.split("\t") for line in lines(fetch(cache, SILVA))]
    keep: dict[str, list[str]] = {}
    for r in rows:
        if words & set(r[0].rstrip(";").split(";")):
            parts = r[0].rstrip(";").split(";")
            for i in range(1, len(parts) + 1):  # the ancestors by path
                path = ";".join(parts[:i]) + ";"
                keep.setdefault(path, [])
    out_rows = [r for r in rows if r[0] in keep]
    write_gz(out / "silva" / "tax_slv_ssu_138.2.txt.gz", "".join("\t".join(r) + "\n" for r in out_rows))
    log(f"SILVA: {len(out_rows):,} of {len(rows):,}")
    return len(out_rows)


def greengenes_subset(cache: Path, out: Path) -> int:
    needles = [f"g__{g};" for g in ("Escherichia", "Pseudomonas", "Arenimonas", "Ruminococcoides", "Thiolapillus", "Sedimenticola", "Micavibrio")] + ["o__Aenigmatarchaeales", "o__Woesearchaeales", "f__Micavibrionaceae", "UBA920"]
    per: dict[str, int] = defaultdict(int)
    kept = []
    source = lines(fetch(cache, GREENGENES))
    header = next(source)
    for line in source:
        _, _, lineage = line.partition("\t")
        lineage = lineage.replace("; ", ";") + ";"
        for needle in needles:
            if needle in lineage and per[needle] < 40:
                per[needle] += 1
                kept.append(line)
                break
    write_gz(out / "greengenes" / "2024.09.taxonomy.id.tsv.gz", header + "\n" + "".join(line + "\n" for line in kept))
    log(f"Greengenes2: {len(kept):,} features")
    return len(kept)


def ott_subset(cache: Path, out: Path) -> int:
    members = {}
    mtime = 0
    with tarfile.open(fetch(cache, OTT)) as tar:
        for info in tar:
            if info.isfile() and info.name.rsplit("/", 1)[-1] in ("taxonomy.tsv", "synonyms.tsv", "forwards.tsv", "version.txt"):
                members[info.name.rsplit("/", 1)[-1]] = tar.extractfile(info).read().decode().splitlines()  # type: ignore[union-attr]
                mtime = int(info.mtime)
    header, *taxa = members["taxonomy.tsv"]
    rows = {f[0]: f for f in (line.split("\t|\t") for line in taxa)}
    by_name = defaultdict(list)
    kids = defaultdict(list)
    for uid, f in rows.items():
        by_name[f[2]].append(uid)
        kids[f[1]].append(uid)
    seeds: set[str] = set()
    for name in NAMES:
        found = by_name.get(name, [])
        if not found:
            log("  OTT: no taxon named", name)
        for uid in found if name in HOMONYMS else found[:1]:
            seeds.add(uid)
            seeds.update(kids[uid][:8])
    for uid, f in rows.items():  # taxa with a unique name (homonyms) of the names above
        if f[5] and f[2] in HOMONYMS:
            seeds.add(uid)
    keep: set[str] = set()
    for uid in seeds:
        while uid in rows and uid not in keep:
            keep.add(uid)
            uid = rows[uid][1].strip()
    synonyms = [line for line in members["synonyms.tsv"][1:] if line.split("\t|\t")[1] in keep]
    forwards = [line for line in members["forwards.tsv"][1:] if line.split("\t")[1] in keep][:60]
    keep_rows = [header] + [taxa_line for taxa_line in taxa if taxa_line.split("\t|\t")[0] in keep]
    write_tar(out / "ott" / "ott3.7.3.tgz", {"taxonomy.tsv": "\n".join(keep_rows) + "\n", "synonyms.tsv": "\n".join([members["synonyms.tsv"][0], *synonyms]) + "\n",
                                          "forwards.tsv": "\n".join([members["forwards.tsv"][0], *forwards]) + "\n", "version.txt": "\n".join(members["version.txt"]) + "\n"}, mtime, "ott3.7.3")
    log(f"OTT: {len(keep):,} taxa, {len(synonyms):,} synonyms, {len(forwards):,} forwards")
    return len(keep)


def ictv_subset(cache: Path, out: Path) -> int:
    members, mtime = {}, 0
    with tarfile.open(fetch(cache, ICTV)) as tar:
        for info in tar:
            if info.isfile():
                members[info.name.rsplit("/", 1)[-1]] = tar.extractfile(info).read().decode().splitlines()  # type: ignore[union-attr]
                mtime = max(mtime, int(info.mtime))
    nodes = {f[0]: f for f in dmp(members["nodes.dmp"]) if f}
    names: dict[str, list[str]] = defaultdict(list)
    by_name: dict[str, str] = {}
    for line in members["names.dmp"]:
        f = [x.strip() for x in line.rstrip("\t|").split("\t|\t")]
        names[f[0]].append(line)
        by_name.setdefault(f[1], f[0])
    kids = defaultdict(list)
    for t, f in nodes.items():
        kids[f[1]].append(t)
    seeds = {by_name[n] for n in ("Severe acute respiratory syndrome coronavirus 2", "Escherichia virus T4", "Betacoronavirus", "Alphainfluenzavirus influenzae") if n in by_name}
    for t in list(seeds):
        seeds.update(kids[t][:6])
    for t in [t for t, f in nodes.items() if f[2] == "species" and by_name.get("Sarbecovirus") == f[1]][:8]:
        seeds.add(t)
    keep: set[str] = set()
    for t in seeds:
        while t in nodes and t not in keep and nodes[t][1] != t:
            keep.add(t)
            t = nodes[t][1]
        keep.add(t) if t in nodes else None
    merged = [line for line in members["merged.dmp"] if line.split("\t|\t")[1].strip("\t| ") in keep][:20]
    deleted = members["delnodes.dmp"][:10]
    write_tar(out / "ictv" / "ictv-taxdump.tar.gz", {"nodes.dmp": "".join(nodes_line + "\n" for nodes_line in members["nodes.dmp"] if nodes_line.split("\t|\t")[0] in keep),
                                                   "names.dmp": "".join(line + "\n" for t in sorted(keep) for line in names[t]),
                                                   "merged.dmp": "".join(line + "\n" for line in merged), "delnodes.dmp": "".join(line + "\n" for line in deleted)}, mtime, "ictv-taxdump")
    log(f"ICTV: {len(keep):,} taxa")
    return len(keep)


def gtdb_taxdump_slice(cache: Path, out: Path, accessions: set[str]) -> int:
    """The real gtdb-taxdump R232 nodes, names and taxid.map of the genomes kept, with their ancestors: the ids the library has to reproduce."""
    path = fetch(cache, GTDB_TAXDUMP)
    members = {}
    with tarfile.open(path) as tar:
        for info in tar:
            if info.isfile() and info.name.rsplit("/", 1)[-1] in ("nodes.dmp", "names.dmp", "taxid.map"):
                members[info.name.rsplit("/", 1)[-1]] = tar.extractfile(info).read().decode().splitlines()  # type: ignore[union-attr]
    wanted = {a[3:] for a in accessions}  # RS_GCF_1.1 -> GCF_1.1
    wanted_map = [line for line in members["taxid.map"] if line.split("\t")[0] in wanted]
    parent = {f[0]: f[1] for f in dmp(members["nodes.dmp"]) if f}
    keep: set[str] = set()
    for line in wanted_map:
        t = line.split("\t")[1].split(",")[0]
        while t not in keep and t in parent and t != "1":
            keep.add(t)
            t = parent[t]
    keep.add("1")
    write_tar(out / "gtdb" / "gtdb-taxdump-r232-slice.tar.gz", {"nodes.dmp": "".join(line + "\n" for line in members["nodes.dmp"] if line.split("\t|\t")[0] in keep),
                                                              "names.dmp": "".join(line + "\n" for line in members["names.dmp"] if line.split("\t|\t")[0] in keep),
                                                              "taxid.map": "".join(line + "\n" for line in wanted_map)}, 0, "")
    log(f"gtdb-taxdump: {len(keep):,} nodes, {len(wanted_map):,} genomes")
    return len(keep)


def readme(out: Path, cache: Path, sources: list[tuple[str, Path, str]], counts: dict[str, object]) -> None:
    table = "".join(f"| {label} | {url} | {path.stat().st_size:,} | `{sha256(path)}` |\n" for label, path, url in sources)
    licences = "".join(f"| {name} | {text} |\n" for name, text in LICENCES.items())
    files = "".join(f"| `{p.relative_to(out)}` | {p.stat().st_size:,} |\n" for p in sorted(out.rglob("*")) if p.is_file() and p.name != "README.md")
    total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file() and p.name != "README.md")
    (out / "README.md").write_text(f"""# Real-data test subsets

Small, consistent cuts of the real sources, made by `scripts/make_test_data.py` (standard library only; `uv run python scripts/make_test_data.py --cache DIR`) and
used by `tests/test_real_data.py`, which builds every loader from them offline. Made on {time.strftime("%Y-%m-%d")}; the full files are not in the repository.

Every subset is closed under ancestors, every link points at a node that is there, merged and deleted ids are the real ones. What is kept: the genomes of
GTDB r232 clades (`CLADES` in the script: all of Arenimonas, Aenigmatarchaeales, UBA920, Micavibrio and Thiolapillus, up to two or three genomes of each species of
the big ones: Escherichia, Pseudomonas, Ruminococcoides, a hundred species of Woesearchaeales and forty of Micavibrionaceae), their NCBI taxids with all ancestors, the taxa
of `NAMES` (Escherichia coli and K-12, Pseudomonas, Morus (a homonym), Homo sapiens, Saccharomyces cerevisiae, SARS-CoV-2, ...), informal species ("Escherichia sp. X") of
the placeholder-heavy genera and families, the three uninformative nodes, the merged ids that point at kept taxa (and a few chains), some deleted ids, and the
assembly summary rows of the genomes. A translation computed on a subset can differ from one on the full data, which has many more genomes per clade: the tests
assert what the subset implies (with the reasons in the test) and where the full data answers the same, say so.

## Sources (the full files)

| what | url | bytes | sha256 |
|---|---|---|---|
{table}
## Licences

| source | licence |
|---|---|
{licences}
The subsets are redistributed under the licences of their sources: attribution for all of them (SILVA, GTDB, ICTV, Greengenes2, OTT's sources), and GTDB's share-alike for the GTDB and gtdb-taxdump files.

## Files ({total:,} bytes)

| file | bytes |
|---|---|
{files}
## What is in them

{chr(10).join(f"* {k}: {v}" for k, v in counts.items())}

* GTDB metadata files are reduced to the columns the loaders read (`accession`, `gtdb_representative`, `gtdb_taxonomy`, `ncbi_taxid`, `ncbi_organism_name`).
* `gtdb/gtdb-taxdump-r232-slice.tar.gz` is the real gtdb-taxdump R232 (`nodes.dmp`, `names.dmp`, `taxid.map`) restricted to the genomes above and their ancestors: the taxids that
  `Taxonomy.write_taxdump` has to reproduce for the same taxa.
* The NCBI dump keeps the modification time of the real one (the dump's date is the version of the taxonomy); the assembly summaries are the whole rows, plain text once unzipped.
* `ncbi/taxonkit-reformat-v0.20.0.tsv.gz` is TaxonKit v0.20.0's `reformat -I 1 -F -T -P -f "{{d}};{{p}};{{c}};{{o}};{{f}};{{g}};{{s}}"` of every node of the NCBI subset (id, tab, text), run on `omnitax export-taxdump` of it;
  `scripts/make_taxonkit_fixture.py --taxonkit PATH` makes it. `tests/test_real_data.py` compares `lineage_string(fill=True)` with it. It is not made by `make_test_data.py`.
* SILVA's `taxmap` files are not here: omnitax does not read them yet.
""")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, default=Path("scratch/real"), help="directory of the full source files (missing ones are downloaded) [scratch/real]")
    ap.add_argument("--out", type=Path, default=Path("tests/data/real"))
    args = ap.parse_args()
    cache, out = args.cache, args.out
    cache.mkdir(parents=True, exist_ok=True)
    counts: dict[str, object] = {}

    rows232 = gtdb_rows(cache, 232)
    chosen = choose_genomes(rows232)
    keep232 = set(chosen)
    meta232 = write_gtdb(cache, out, 232, keep232)
    meta226 = write_gtdb(cache, out, 226, keep232)
    counts["GTDB r232 genomes"], counts["GTDB r226 genomes (the same ones, where r226 has them)"] = len(meta232), len(meta226)
    gtdb_taxdump_slice(cache, out, keep232)

    accessions = {a for a in keep232}
    taxids, rows = assembly_subset(cache, out, accessions)
    counts["assembly summary rows (RefSeq and GenBank)"] = rows
    genome_taxids = {r["ncbi_taxid"] for r in meta232 if r["ncbi_taxid"] not in ("", "none")} | {t for t in taxids if t.isdigit()}

    dump, mtime = read_dump(fetch(cache, NCBI_DUMP))
    subset = ncbi_subset(dump, genome_taxids, set())
    write_tar(out / "ncbi" / "new_taxdump.tar.gz", subset, mtime)
    counts["NCBI nodes / merged ids / deleted ids"] = f"{subset['nodes.dmp'].count(chr(10)):,} / {subset['merged.dmp'].count(chr(10)):,} / {subset['delnodes.dmp'].count(chr(10)):,}"

    counts["SILVA 138.2 rows"] = silva_subset(cache, out)
    counts["Greengenes2 2024.09 features"] = greengenes_subset(cache, out)
    counts["OTT 3.7.3 taxa"] = ott_subset(cache, out)
    counts["ictv-taxdump taxa"] = ictv_subset(cache, out)

    sources = [
        ("NCBI new_taxdump", cache / "new_taxdump.tar.gz", NCBI_DUMP),
        ("NCBI RefSeq assembly summary", cache / "assembly_summary_refseq.txt", ASSEMBLIES[0]),
        ("NCBI GenBank assembly summary", cache / "assembly_summary_genbank.txt", ASSEMBLIES[1]),
        *((f"GTDB r{m} {p} {k}", cache / GTDB.format(major=m, prefix=p, kind=k).rsplit("/", 1)[1], GTDB.format(major=m, prefix=p, kind=k)) for m in (232, 226) for p in ("ar53", "bac120") for k in ("taxonomy", "metadata")),
        ("SILVA 138.2 SSU taxonomy", cache / SILVA.rsplit("/", 1)[1], SILVA),
        ("Greengenes2 2024.09 taxonomy", cache / GREENGENES.rsplit("/", 1)[1], GREENGENES),
        ("Open Tree Taxonomy 3.7.3", cache / OTT.rsplit("/", 1)[1], OTT),
        ("ictv-taxdump v40.1.0", cache / ICTV.rsplit("/", 1)[1], ICTV),
        ("gtdb-taxdump R232", cache / GTDB_TAXDUMP.rsplit("/", 1)[1], GTDB_TAXDUMP),
    ]
    readme(out, cache, sources, counts)
    log("done:", sum(p.stat().st_size for p in out.rglob("*") if p.is_file()), "bytes")


if __name__ == "__main__":
    main()
