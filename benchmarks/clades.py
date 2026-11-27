"""Real GTDB clades translated into NCBI, with what each answer rests on, and a few GTDB 214.1 nodes translated into 232.

Writes ``results/clades.md`` and ``results/clades.json`` (with the inputs: files, sizes, dates, sha256 as the built files record them).  The
documentation quotes these numbers (docs/guides/translation.md, benchmarks/README.md).

    uv run python benchmarks/clades.py scratch/bench/tax.sqlite --releases scratch/bench/releases.sqlite

The first file needs ``gtdb:232`` and ``ncbi`` linked by genomes (``omnitax build -o FILE gtdb:232 ncbi+gtdb:232``), the second ``gtdb:214.1``
and ``gtdb:232`` (``omnitax build -o FILE gtdb:214.1 gtdb:232``).
"""

from __future__ import annotations

import argparse
import datetime
import json
from collections import Counter
from pathlib import Path

import omnitax

CLADES = ("g__Arenimonas", "g__Ruminococcoides", "o__Aenigmatarchaeales", "g__Thiolapillus")
#: (label, options of ``translate``); nothing given is the default of the conversion (GTDB -> NCBI: 0.9, leaf, guard 0.2, GTDB_RANKS, the uninformative nodes excluded).
SETTINGS = (
    ("old (0.5, genome, no abstention)", {"threshold": 0.5, "weight": "genome", "min_informative": False}),
    ("leaf 0.9, no abstention", {"min_informative": False}),
    ("default (0.9, guard 0.2)", {}),
    ("0.8, guard 0.2", {"threshold": 0.8}),
    ("default without ladder and exclusion", {"ranks": (), "exclude": ()}),
)
RANKS = ("phylum", "class", "order", "family", "genus")
RELEASE_NODES = ("g__Pseudomonas", "g__Escherichia", "g__Streptomyces", "g__Lactobacillus", "g__Bacillus", "g__Clostridium", "f__Lachnospiraceae")
RELEASE_SETTINGS = (
    ("a genome", {"weight": "genome"}),
    ("c leaf", {"weight": "leaf"}),
    ("b genome+cap", {"weight": "genome", "cap": True}),
    ("b+c leaf+cap", {"weight": "leaf", "cap": True}),
)


def dated(files: list[dict]) -> list[dict]:
    """The provenance records of a taxonomy (source, size, sha256, as the built file has them) with the modification date of the local copy."""
    out = []
    for f in files:
        local = Path(f["path"]) if f.get("path") else None
        date = datetime.datetime.fromtimestamp(local.stat().st_mtime, datetime.UTC).date().isoformat() if local and local.exists() else None
        out.append({**{k: v for k, v in f.items() if k != "path"}, "modified": date})  # the local path says nothing to a reader
    return out


def name(taxon) -> str:
    return f"{taxon.name} ({taxon.rank})" if taxon else "none"


def share(rank: str, placement) -> str:
    """The heaviest nodes of ``rank`` among the votes of a placement, with their weight; the votes above the rank are named."""
    out: Counter = Counter()
    for taxon, weight in placement.votes:
        above = taxon.closest([rank])
        out[above.name if above else f"(above {rank})"] += weight
    return "; ".join(f"{n} {w:g}" for n, w in out.most_common(4))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("db", help="an omnitax file with gtdb:232 and ncbi, linked by genomes")
    ap.add_argument("--releases", help="an omnitax file with gtdb:214.1 and gtdb:232")
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    args = ap.parse_args()
    gtdb, ncbi = omnitax.open(args.db, "gtdb:232"), omnitax.open(args.db, "ncbi")
    inputs = {"gtdb": str(gtdb), "ncbi": str(ncbi), "gtdb files": dated(gtdb.provenance["files"]), "ncbi files": dated(ncbi.provenance["files"])}
    md = ["## Real clades, GTDB 232 into NCBI\n\nWhat `gtdb.translate(clade, ncbi, ...)` answers; nothing but the options named is given.  `genomes` and `species` are what votes at all (leaf weights split a species' vote among its genomes)."]
    rows = [[clade, *(name(gtdb.translate(clade, ncbi, **opts)) for _, opts in SETTINGS)] for clade in CLADES]
    md.append("### Answers\n\n" + table(["clade", *(label for label, _ in SETTINGS)], rows))
    detail = {}
    rows, shares = [], []
    for clade in CLADES:
        genomes = gtdb.translate(clade, ncbi, weight="genome", min_informative=False, details=True)
        species = gtdb.translate(clade, ncbi, min_informative=False, details=True)
        bare = gtdb.translate(clade, ncbi, details=True)  # nothing but the defaults
        rows.append([clade, f"{genomes.total:g}", f"{species.total:g}", name(bare.taxon), f"{bare.support:g}", f"{bare.total:g}", f"{bare.abstained:g}", f"{bare.unplaced:g}", f"{bare.total + bare.abstained + bare.unplaced:g}"])
        detail[clade] = {"genomes": genomes.total, "species": species.total, "answer": name(bare.taxon), "support": bare.support, "total": bare.total, "abstained": bare.abstained, "unplaced": bare.unplaced}
        shares += [[clade, rank, share(rank, bare)] for rank in RANKS]
    md.append("### What the default answer rests on\n\n`details=True`, nothing else given: `support` is the weight at or below the answer, `total` the weight that did not abstain there, `abstained` the votes above it, `unplaced` the votes with no node of the ladder.\n\n" + table(["clade", "genomes", "species", "answer", "support", "total", "abstained", "unplaced", "all votes"], rows))
    md.append("### The votes by node, per rank\n\nThe default placement's votes (after the lift, in leaf weights) grouped by their ancestor at each rank, the heaviest four, and the votes above the rank as `(above RANK)`.\n\n" + table(["clade", "rank", "weight by node"], shares))
    if args.releases:
        old, new = omnitax.open(args.releases, "gtdb:214.1"), omnitax.open(args.releases, "gtdb:232")
        inputs |= {"releases": [str(old), str(new)], "gtdb 214.1 files": dated(old.provenance["files"]), "gtdb 232 files (releases file)": dated(new.provenance["files"])}
        rows = [[node, *(name(old.translate(node, new, threshold=0.9, **opts)) for _, opts in RELEASE_SETTINGS)] for node in RELEASE_NODES]
        md.append(
            "## GTDB 214.1 into 232, threshold 0.9 (the defaults of an unmeasured pair: plain voting, no ladder)\n\n"
            "Genome weights (a), leaf weights (c), and each with `cap=True` (b: never finer than the source node).\n\n" + table(["214.1 node", *(label for label, _ in RELEASE_SETTINGS)], rows)
        )
    md.append("Inputs:\n\n```json\n" + json.dumps(inputs, indent=1, default=str) + "\n```")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = "\n\n".join(md) + "\n"
    (out / "clades.md").write_text(text)
    (out / "clades.json").write_text(json.dumps({"details": detail, "inputs": inputs}, indent=1, default=str) + "\n")
    print(text)


def table(header: list[str], rows: list[list[str]]) -> str:
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "---|" * len(header), *("| " + " | ".join(r) + " |" for r in rows)])


if __name__ == "__main__":
    main()
