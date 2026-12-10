"""SILVA 138.2 SSU -> NCBI: how well ``translate`` agrees with held-out sequences.

The sequences are the NR99 SSU taxmap of SILVA (``acc.start.stop`` -> SILVA node) joined by that key with the ENA taxmap
(the same key -> the NCBI taxid of the INSDC record).  Half of the keys (by ``crc32``) are the SILVA side's links; the
other half is the truth: for each SILVA node, the NCBI taxids of its held-out sequences whose SILVA node is that node
(each sequence once).  A translation is a hit for a sequence when the answer is an ancestor or the taxid itself in the
current NCBI taxonomy.  Internal SILVA nodes with no held-out sequence of their own are not scored.

Run from the repository root (the taxmap files come from SILVA's and ENA's release folders, see ``summary.md``)::

    uv run --with numpy python -m experiments.silva_to_ncbi.measure --data scratch/mappings/silva --ncbi scratch/cache/new_taxdump.tar.gz
"""

from __future__ import annotations

import argparse
import collections
import gzip
import json
import zlib
from pathlib import Path

import omnitax
from omnitax.loaders import ena_seq_links, silva_seq_links

THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)  # 1.0 is the strict lowest common ancestor
LADDER = ("domain", "phylum", "class", "order", "family", "genus", "species")  # the yield's depth: domain 1 ... species 7


def taxmap(path: Path) -> dict[str, str]:
    """``{acc.start.stop: taxid}`` of a taxmap (columns: accession, start, stop, path, name, taxid), header skipped."""
    with gzip.open(path, "rt") as f:
        next(f)
        return {f"{acc}.{start}.{stop}": taxid for acc, start, stop, _, _, taxid in (line.rstrip("\n").split("\t") for line in f)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--data", required=True, help="directory with the SILVA 138.2 taxmap and taxonomy files")
    p.add_argument("--ncbi", required=True, help="NCBI taxdump (tar.gz or directory)")
    p.add_argument("--salt", default="", help="prefix of the keys before the halves are cut: another salt is another split")
    p.add_argument("--out", default="experiments/silva_to_ncbi/results", help="where measure.json goes")
    args = p.parse_args()
    data = Path(args.data)

    silva_node = taxmap(data / "taxmap_slv_ssu_ref_nr_138.2.txt.gz")
    ena_taxid = taxmap(data / "taxmap_embl-ebi_ena_ssu_ref_nr99_138.2.txt.gz")
    keys = sorted(silva_node.keys() & ena_taxid.keys())
    half = {k: zlib.crc32(f"{args.salt}{k}".encode()) % 2 for k in keys}  # 0: the SILVA side's links, 1: the truth

    silva = omnitax.load("silva", "ssu_138.2", files=[data / "tax_slv_ssu_138.2.txt.gz"])
    ncbi = omnitax.load("ncbi", files=[args.ncbi])
    missing = sum(silva.get(silva_node[k]) is None for k in keys)

    taxids = sorted({ena_taxid[k] for k in keys if ena_taxid[k].isdigit()})
    current = {t: (x.id if x else None) for t, x in zip(taxids, ncbi.many(taxids))}  # merged ids follow the alias
    resolved = {k: current.get(ena_taxid[k]) for k in keys}

    silva_a = silva.with_links(link for link in silva_seq_links([data / "taxmap_slv_ssu_ref_nr_138.2.txt.gz"]) if half[link.key] == 0)
    ncbi_all = ncbi.with_links(ena_seq_links([data / "taxmap_embl-ebi_ena_ssu_ref_nr99_138.2.txt.gz"], ncbi))

    truth: dict[str, list[str]] = collections.defaultdict(list)  # SILVA node -> current NCBI taxids of its held-out sequences
    for k in keys:
        if half[k] == 1 and resolved[k]:
            truth[silva_node[k]].append(resolved[k])
    held_out = sum(half[k] == 1 for k in keys)
    scored = sum(len(v) for v in truth.values())
    truth_taxids = sorted({t for v in truth.values() for t in v})
    lineage: dict[str, dict[str, int]] = {}  # truth taxid -> ancestor-or-self id -> its depth: the ladder ranks up to it
    for t, chain in zip(truth_taxids, ncbi.lineages(truth_taxids)):
        depth = 0
        lineage[t] = {}
        for r in chain:
            depth += r.rank in LADDER
            lineage[t][r.id] = depth

    results = {
        "sequences": len(keys),
        "silva_nodes_missing_from_taxonomy": missing,
        "ncbi_taxids_unresolved": sum(v is None for v in current.values()),
        "ncbi_taxids_merged": sum(current[t] is not None and current[t] != t for t in taxids),
        "held_out_sequences": held_out,
        "held_out_with_ncbi_taxid": scored,
        "scored_silva_nodes": len(truth),
        "ncbi_source": ncbi.version,
        "silva_source": silva.version,
        "salt": args.salt,
        "thresholds": {},
    }
    for threshold in THRESHOLDS:
        answered = answered_seqs = hits = 0
        depth_sum = 0
        by_rank: collections.Counter[str] = collections.Counter()
        for node, taxids_here in truth.items():
            placement = silva_a.translate(node, ncbi_all, threshold=threshold, details=True)
            if placement.taxon is None:
                continue
            answered += 1
            answered_seqs += len(taxids_here)
            by_rank[placement.taxon.rank] += 1
            for t in taxids_here:
                if placement.taxon.id in lineage[t]:  # a hit: the answer is an ancestor-or-self of the taxid
                    hits += 1
                    depth_sum += lineage[t][placement.taxon.id]
        results["thresholds"][str(threshold)] = {
            "answered_nodes": answered,
            "answered_share_of_nodes": answered / len(truth),
            "answered_share_of_sequences": answered_seqs / scored,
            "hit_share_of_answered_sequences": hits / answered_seqs if answered_seqs else None,
            "hit_share_of_all_sequences": hits / scored,
            "yield": depth_sum / scored,  # mean depth of each held-out sequence's answer, 0 when wrong or missing (max 7)
            "answer_ranks": dict(by_rank.most_common()),
        }
        print(f"threshold {threshold}: {answered}/{len(truth)} nodes answered, hits {hits}/{scored} sequences", flush=True)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "measure.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
