"""The nearest-NCBI-taxon walk of sylphd, with several settings of ``translate``: the rank distribution of the answers.

For each lineage of a table (``key<TAB>d__...;p__...;s__...``, or a sylphd metadata database that holds the GlobDB lineages), walk the GTDB
clades from the species upwards and take the first clade that ``translate`` places in NCBI: ``gtdb.translate(clade, ncbi, **options)`` (one
translation per clade, each clade once).  There is no truth here: the output is the distribution of the ranks of the answers, as markdown and JSON in
``--out``, with the inputs (their sha256 and dates).  Read only.  See benchmarks/README.md ("GlobDB").

    uv run python benchmarks/nearest_walk.py ../sylphd/db/meta-globdb-r232-omnitax.sqlite scratch/bench/tax.sqlite
    uv run python benchmarks/nearest_walk.py lineages.tsv taxonomies.sqlite --only "default"

The omnitax file needs ``gtdb:232`` and ``ncbi`` linked by genomes (``omnitax build -o FILE gtdb:232 ncbi+gtdb:232``).
"""

from __future__ import annotations

import argparse
import datetime
import json
import multiprocessing
import sqlite3
import time
from collections import Counter
from pathlib import Path

import omnitax
from omnitax import GTDB_RANKS

KINGDOM = ("domain", "kingdom", *GTDB_RANKS[1:])  # NCBI has kingdoms (Bacillati, Pseudomonadati) for prokaryotes; GTDB_RANKS has none
#: (label, options of ``translate``).  Nothing given is the default of the conversion (threshold 0.9, leaf weights, guard 0.2, GTDB_RANKS, the
#: uninformative nodes of NCBI excluded): what ``gtdb.translate(clade, ncbi)`` does.
SETTINGS: list[tuple[str, dict]] = [
    ("old: threshold 0.5, genome weights, no abstention", {"threshold": 0.5, "weight": "genome", "min_informative": False}),
    ("leaf, threshold 0.9, no abstention", {"min_informative": False}),
    ("abstention 0.9, guard 0", {"min_informative": 0.0}),
    ("abstention 0.9, guard 0.2 (default)", {}),
    ("abstention 0.9, guard 0.5", {"min_informative": 0.5}),
    ("abstention 0.8, guard 0.2", {"threshold": 0.8}),
    ("abstention 0.7, guard 0.2", {"threshold": 0.7}),
    ("abstention 0.5, guard 0.2", {"threshold": 0.5}),
    ("default, with kingdom in the ladder (not measured against a truth)", {"ranks": KINGDOM}),
]
ORDER_OR_FINER = ("order", "family", "genus", "species")

_gtdb = _ncbi = None


def _open(db: str, gtdb: str, ncbi: str) -> None:
    global _gtdb, _ncbi
    _gtdb, _ncbi = omnitax.open(db, gtdb), omnitax.open(db, ncbi)


def place(clade: str) -> list:
    """Per setting ``(rank, informal species)`` of the answer for ``clade``, or ``None``."""
    node = _gtdb.get(clade)
    out: list = []
    for _, options in SETTINGS:
        taxon = _gtdb.translate(node, _ncbi, **options) if node else None
        out.append((taxon.rank, taxon.rank == "species" and taxon._rec.attrs.get("specified_species") == 0) if taxon else None)
    return out


def read_lineages(path: str) -> tuple[list[str], dict]:
    """The lineages of the genomes, one string each, and what is known of where they come from.  A ``.sqlite`` file is a sylphd metadata
    database: the keys of its ``taxonomy_nearest`` (the genomes GTDB does not have) and their lineages in ``taxonomy_entry``."""
    if not path.endswith((".sqlite", ".db")):
        return [line.rstrip("\n").split("\t")[1] for line in open(path)], {}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    source = db.execute("select source_id from taxonomy_nearest limit 1").fetchone()[0]
    name, origin, md5, rows = db.execute("select name, origin, md5, rows from taxonomy_source where id = ?", (source,)).fetchone()
    lineages = [
        row[0]
        for row in db.execute(
            "select l.value from taxonomy_nearest n join taxonomy_entry e on e.source_id = n.source_id and e.key = n.key join dict_tax_lineage l on l.id = e.lineage where n.source_id = ?", (source,)
        )
    ]
    info = {key: value for key, value in db.execute("select key, value from info where key in ('release', 'built', 'sylphd_version')")}
    return lineages, {"taxonomy": name, "origin": origin, "md5 of that file": md5, "rows": rows, "keys": len(lineages), "database": info}


def dated(files: list[dict]) -> list[dict]:
    """The provenance records of a taxonomy (source, size, sha256, as the built file has them) with the modification date of the local copy."""
    out = []
    for f in files:
        local = Path(f["path"]) if f.get("path") else None
        date = datetime.datetime.fromtimestamp(local.stat().st_mtime, datetime.UTC).date().isoformat() if local and local.exists() else None
        out.append({**{k: v for k, v in f.items() if k != "path"}, "modified": date})  # the local path says nothing to a reader
    return out


def clades_of(lineage: str) -> list[str]:
    """The clades of a lineage, species first (``d__`` and so on; empty ranks like ``s__`` left out)."""
    return [c for c in reversed(lineage.split(";")) if len(c) > 3]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lineages", help="tab separated: key, GTDB lineage string; or a sylphd metadata database (.sqlite)")
    ap.add_argument("db", help="an omnitax file with gtdb:232 (or --gtdb) and ncbi, linked by genomes (kind genome)")
    ap.add_argument("--gtdb", default="gtdb:232")
    ap.add_argument("--ncbi", default="ncbi")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"), help="directory for globdb.md and globdb.json")
    ap.add_argument("--only", help="only the settings whose label contains this (a quick look; nothing is written)")
    ap.add_argument("--workers", type=int, default=min(12, multiprocessing.cpu_count()))
    args = ap.parse_args()
    started = time.perf_counter()
    if args.only:
        SETTINGS[:] = [s for s in SETTINGS if args.only in s[0]]
    _open(args.db, args.gtdb, args.ncbi)  # here first: a file that does not open must stop the run, not every worker of the pool
    lineages, source = read_lineages(args.lineages)
    unique = sorted({c for line in lineages for c in clades_of(line)})
    print(f"{len(lineages)} genomes, {len(unique)} clades", flush=True)
    with multiprocessing.get_context("fork").Pool(args.workers, _open, (args.db, args.gtdb, args.ncbi)) as pool:
        placed = dict(zip(unique, pool.map(place, unique, chunksize=20), strict=True))
    ranks = Counter({s: Counter() for s, _ in SETTINGS})
    informal: Counter = Counter()
    none: Counter = Counter()
    for line in lineages:
        for i, (label, _) in enumerate(SETTINGS):
            found = next((p[i] for p in map(placed.__getitem__, clades_of(line)) if p[i]), None)
            if found:
                ranks[label][found[0]] += 1
                informal[label] += found[1]
            else:
                none[label] += 1
    columns = [r for r in (*KINGDOM, "no rank") if any(ranks[s][r] for s, _ in SETTINGS)]
    rows = [[label, *(f"{ranks[label][r]:,}" for r in columns), f"{informal[label]:,}", f"{none[label]:,}", f"{sum(ranks[label][r] for r in ORDER_OR_FINER):,}"] for label, _ in SETTINGS]
    table = "| setting | " + " | ".join([*columns, "of these, informal species", "no answer", "order or finer"]) + " |\n|" + "---|" * (len(columns) + 4) + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows)
    gtdb, ncbi = omnitax.open(args.db, args.gtdb), omnitax.open(args.db, args.ncbi)
    inputs = {"lineages": source or args.lineages, "gtdb": str(gtdb), "ncbi": str(ncbi), "omnitax file": Path(args.db).name, "gtdb files": dated(gtdb.provenance["files"]), "ncbi files": dated(ncbi.provenance["files"])}
    if args.only:
        print(table)
        return
    if args.lineages.endswith((".sqlite", ".db")):  # the database is an input too: its sha256 and date
        from consensus import file_record

        inputs["lineages file"] = file_record(Path(args.lineages))
    text = (
        f"## The nearest NCBI taxon of {len(lineages):,} GlobDB genomes\n\n"
        f"Each genome walks the GTDB clades of its lineage from the species upwards and takes the first clade that `gtdb.translate(clade, ncbi, ...)` places ({len(unique):,} distinct clades, each translated once per setting). "
        "Rank of the answer, in genomes; there is no truth, so this is a distribution, not an accuracy.\n\n"
        + table
        + f"\n\nRuntime {time.perf_counter() - started:.0f} s on {args.workers} processes.  Inputs:\n\n```json\n{json.dumps(inputs, indent=1, default=str)}\n```\n"
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "globdb.md").write_text(text)
    (out / "globdb.json").write_text(json.dumps({"inputs": inputs, "settings": [s for s, _ in SETTINGS], "ranks": {s: dict(c) for s, c in ranks.items()}, "informal species": dict(informal), "no answer": dict(none)}, indent=1, default=str) + "\n")
    print(text)


if __name__ == "__main__":
    main()
