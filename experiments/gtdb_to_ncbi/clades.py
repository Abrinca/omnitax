"""Real GTDB clades translated into NCBI, with what each answer rests on, and a few GTDB 214.1 nodes translated into 232.

Writes ``results/clades.md`` and ``results/clades.json`` (with the inputs: files, sizes, dates, sha256 as the built files record them).  The
documentation quotes these numbers (docs/guides/translation.md, experiments/gtdb_to_ncbi/summary.md).

    uv run python -m experiments.gtdb_to_ncbi.clades scratch/bench/tax.sqlite --releases scratch/bench/releases.sqlite

The first file needs ``gtdb:232`` and ``ncbi`` linked by genomes (``omnitax build -o FILE gtdb:232 ncbi+gtdb:232``), the second ``gtdb:214.1``
and ``gtdb:232`` (``omnitax build -o FILE gtdb:214.1 gtdb:232``).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import omnitax
from experiments.common import dated

CLADES = ("g__Arenimonas", "g__Ruminococcoides", "o__Aenigmatarchaeales", "g__Thiolapillus")
#: Other named clades (the ones of tests/test_real_data.py and Escherichia): asked with the previous and the present default.
EXTRA = ("g__Micavibrio", "g__Pseudomonas", "o__Woesearchaeales", "f__Micavibrionaceae", "g__Escherichia", "s__Escherichia coli")
#: What the library did before the owner's decision: guard 0.2 and no cap.
PREVIOUS = {"min_informative": 0.2, "cap": False}
#: (label, options of ``translate``); nothing given is the default of the conversion (GTDB -> NCBI: 0.9, leaf, guard 0.3, cap, GTDB_RANKS, the uninformative nodes excluded).
SETTINGS = (
    ("old (0.5, genome, no abstention)", {"threshold": 0.5, "weight": "genome", "min_informative": False, "cap": False}),
    ("leaf 0.9, no abstention", {"min_informative": False, "cap": False}),
    ("previous default (0.9, guard 0.2, no cap)", PREVIOUS),
    ("default (0.9, guard 0.3, cap)", {}),
    ("0.8, guard 0.3, cap", {"threshold": 0.8}),
    ("default without ladder and exclusion", {"ranks": (), "exclude": ()}),
)
RANKS = ("phylum", "class", "order", "family", "genus")
#: NCBI species (taxid, name) translated into GTDB 232.
NCBI_SPECIES = (
    ("562", "Escherichia coli"),
    ("1280", "Staphylococcus aureus"),
    ("1773", "Mycobacterium tuberculosis"),
    ("287", "Pseudomonas aeruginosa"),
    ("1423", "Bacillus subtilis"),
    ("28901", "Salmonella enterica"),
    ("573", "Klebsiella pneumoniae"),
    ("1313", "Streptococcus pneumoniae"),
    ("210", "Helicobacter pylori"),
    ("666", "Vibrio cholerae"),
)
#: (label, options of ``translate``); nothing given is what ``ncbi.translate(node, gtdb)`` does by default.
NCBI_SETTINGS = (
    ("default (the pair's defaults)", {}),
    ("0.9, leaf, no ranks", {"threshold": 0.9, "weight": "leaf", "ranks": (), "cap": False, "min_informative": False}),
    ("0.8", {"threshold": 0.8, "ranks": (), "min_informative": False}),
    ("0.7", {"threshold": 0.7, "ranks": (), "min_informative": False}),
    ("0.5", {"threshold": 0.5, "ranks": (), "min_informative": False}),
    ("0.5, genome weights", {"threshold": 0.5, "weight": "genome", "ranks": (), "min_informative": False}),
)
RELEASE_NODES = ("g__Pseudomonas", "g__Escherichia", "g__Streptomyces", "g__Lactobacillus", "g__Bacillus", "g__Clostridium", "f__Lachnospiraceae")
RELEASE_SETTINGS = (
    ("a genome", {"weight": "genome", "cap": False}),
    ("c leaf", {"weight": "leaf", "cap": False}),
    ("b genome+cap", {"weight": "genome", "cap": True}),
    ("b+c leaf+cap", {"weight": "leaf", "cap": True}),
)


def name(taxon) -> str:
    return f"{taxon.name} ({taxon.rank})" if taxon else "none"


def share(rank: str, placement) -> str:
    """The heaviest nodes of ``rank`` among the votes of a placement, with their weight; the votes above the rank are named."""
    out: Counter = Counter()
    for taxon, weight in placement.votes:
        above = taxon.closest([rank])
        out[above.name if above else f"(above {rank})"] += weight
    return "; ".join(f"{n} {w:g}" for n, w in out.most_common(4))


def vote_shares(placement, rank: str, k: int = 3) -> str:
    """The heaviest ``k`` nodes of ``rank`` among the votes of a placement as a share of all the weight (the votes are GTDB species, so every vote has a node of every rank)."""
    out: Counter = Counter()
    total = sum(w for _, w in placement.votes)
    for taxon, weight in placement.votes:
        above = taxon.closest([rank])
        out[above.name if above else f"(above {rank})"] += weight
    return "; ".join(f"{n} {100 * w / total:.1f} %" for n, w in out.most_common(k))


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
    rows = []
    for clade in EXTRA:
        rows.append([clade, *(name(gtdb.translate(clade, ncbi, **opts)) for _, opts in SETTINGS)])
    md.append("### Other named clades\n\n" + table(["clade", *(label for label, _ in SETTINGS)], rows))
    changed = []
    for clade in (*CLADES, *EXTRA):
        before = gtdb.translate(clade, ncbi, details=True, **PREVIOUS)
        after = gtdb.translate(clade, ncbi, details=True)
        if (before.taxon and before.taxon.id) != (after.taxon and after.taxon.id):
            fmt = lambda p: f"{name(p.taxon)}; support {p.support:g} of {p.total:g}, abstained {p.abstained:g}"  # noqa: E731
            changed.append([clade, fmt(before), fmt(after), vote_shares(after, "genus", 3), vote_shares(after, "family", 2)])
    md.append("### Answers that the guard 0.3 and `cap` changed\n\nPrevious default (guard 0.2, no cap) against the default, with the weight behind each answer and the votes of the default placement (leaf weights, shares of all the weight) at the genus and the family.\n\n" + table(["clade", "previous default", "default", "genus votes", "family votes"], changed or [["(none)", "", "", "", ""]]))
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
    rows = [[f"{species} ({taxid})", *(name(ncbi.translate(taxid, gtdb, **opts)) for _, opts in NCBI_SETTINGS)] for taxid, species in NCBI_SPECIES]
    md.append(
        "## Real NCBI species, NCBI into GTDB 232\n\n`ncbi.translate(taxid, gtdb, ...)` with nothing hidden: the genomes under the NCBI node vote with their GTDB species.\n\n"
        + table(["NCBI species", *(label for label, _ in NCBI_SETTINGS)], rows)
    )
    rows, detail_n2g = [], {}
    for taxid, species in NCBI_SPECIES:
        leaf = ncbi.translate(taxid, gtdb, weight="leaf", ranks=(), min_informative=False, details=True)
        genomes = ncbi.translate(taxid, gtdb, weight="genome", ranks=(), min_informative=False, details=True)
        rows.append([f"{species} ({taxid})", f"{genomes.total:g}", f"{leaf.total:.6g}", vote_shares(leaf, "species"), vote_shares(leaf, "genus", 2), vote_shares(leaf, "family", 1)])
        detail_n2g[species] = {"genomes": genomes.total, "leaf weight": leaf.total, "species": vote_shares(leaf, "species"), "genus": vote_shares(leaf, "genus", 2)}
    md.append(
        "### What the NCBI answers rest on\n\nThe votes of each NCBI species by GTDB node (leaf weights, so a node with many genomes does not outvote the rest; `genomes` is the number of genomes that vote): the three heaviest GTDB species, the two heaviest genera and the heaviest family, as a share of the weight.\n\n"
        + table(["NCBI species", "genomes", "leaf weight", "GTDB species", "GTDB genera", "GTDB family"], rows)
    )
    detail["ncbi to gtdb"] = detail_n2g
    if args.releases:
        old, new = omnitax.open(args.releases, "gtdb:214.1"), omnitax.open(args.releases, "gtdb:232")
        inputs |= {"releases": [str(old), str(new)], "gtdb 214.1 files": dated(old.provenance["files"]), "gtdb 232 files (releases file)": dated(new.provenance["files"])}
        rows = [[node, *(name(old.translate(node, new, threshold=0.9, **opts)) for _, opts in RELEASE_SETTINGS)] for node in RELEASE_NODES]
        md.append(
            "## GTDB 214.1 into 232, threshold 0.9 (weights and `cap` as each column says; no abstention, no ladder)\n\n"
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
