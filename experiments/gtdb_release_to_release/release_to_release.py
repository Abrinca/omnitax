"""Leave-out benchmark for GTDB release -> release: how well does ``old.translate(node, new)`` place an old node into a newer (or older) release?

The design and the rule that decides a default are in experiments/gtdb_release_to_release/summary.md ("release_to_release.py").  The machinery is that of ncbi_to_gtdb.py
(the old release plays the part of NCBI: its species are the units that hold genomes, the new release's species are the votes, and the truth is
the lineage of the hidden genome in the new release), with the strict LCA (threshold 1.0) added, a whole-node analysis of *same names* (a name
that exists in the new release and means other genomes), and a *same name* baseline.  ``--verify`` cross-checks against ``Taxonomy.translate``.

    omnitax build -o scratch/bench/releases.sqlite gtdb:214.1 gtdb:226 gtdb:232 --cache-dir scratch/cache
    uv run --with numpy python -m experiments.gtdb_release_to_release.release_to_release scratch/bench/releases.sqlite --verify 100
"""

from __future__ import annotations

import argparse
import datetime
import json
import pickle
import random
import resource
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

import omnitax
from experiments.consensus_rule import consensus as base  # log(), table()
from experiments.consensus_rule.consensus import GTDB_RANKS, log, table
from experiments.gtdb_to_ncbi import translate_weights as tw  # the halves of the phyla
from experiments.ncbi_to_gtdb import ncbi_to_gtdb as n2g  # the arrays, the walk, the tallies, the criterion

n2g.THRESHOLDS = (0.5, 0.7, 0.8, 0.9, 1.0)  # the machinery reads the module's list when it runs
PAIRS = (("214.1", "232"), ("226", "232"), ("232", "226"))  # distant, adjacent, backward
FALLBACK = n2g.FALLBACK
DEFAULT = ("leaf", 0.8, False, True)  # the entry of ("gtdb", "gtdb") in omnitax.consensus.DEFAULTS: threshold 0.8, leaf weights, no ladder, cap
ROOT, NOTHING = n2g.ROOT, n2g.NOTHING


# -- data ---------------------------------------------------------------------


def provenance_files(taxonomy) -> list[dict]:
    """The files a taxonomy was built from, as its provenance records them (source, size, sha256), with the modification date of the local copy."""
    out = []
    for f in taxonomy.provenance["files"]:
        local = Path(f["path"]) if f.get("path") else None
        date = datetime.datetime.fromtimestamp(local.stat().st_mtime, datetime.UTC).date().isoformat() if local and local.exists() else None
        out.append({**{k: v for k, v in f.items() if k != "path"}, "modified": date})
    return out


def prepare(db: str, old_version: str, new_version: str) -> dict:
    """The shared genomes of two releases: ``(accession, old species, new species, old species, True)``, the lineages of the new species (the
    votes and the truths), the lineages of the old species (the units) and the names of every node of the new release."""
    import omnitax
    from omnitax.links import split_accession

    old, new = omnitax.open(db, f"gtdb:{old_version}"), omnitax.open(db, f"gtdb:{new_version}")
    old_species = {g.key: g.node for g in old.store.rows().links}
    new_species = {g.key: g.node for g in new.store.rows().links}
    # The library's rule for a genome key (omnitax.links.match_link): the same key; else the one stored version of its number (GCF_000005845.2 finds
    # GCF_000005845.1); several versions are ambiguous and do not vote.  So a genome whose version changed between the releases is still shared.
    new_by_number: dict = defaultdict(list)
    for key in new_species:
        new_by_number[split_accession(key)[0]].append(key)

    def counterpart(key: str) -> str | None:
        if key in new_species:
            return key
        found = new_by_number.get(split_accession(key)[0], ())
        return found[0] if len(found) == 1 else None

    pairs = [(k, c) for k in sorted(old_species) if (c := counterpart(k)) is not None]
    shared = [c for _, c in pairs]

    def lineages(taxonomy, species) -> dict:
        out, ids = {}, sorted(species)
        for i in range(0, len(ids), 20000):
            for sid, recs in taxonomy.store.ancestors(ids[i : i + 20000]).items():
                if len(recs) == 8:
                    out[sid] = tuple(r.id for r in recs[1:])
        return out

    lineage = lineages(new, {new_species[c] for c in shared})
    old_lineage = lineages(old, {old_species[k] for k, _ in pairs})
    genomes, unit_anc, dropped = [], {}, Counter()
    for key, counter in pairs:  # (the key of the new release, which a leave-out query hides, ...)
        o, n = old_species[key], new_species[counter]
        if o in old_lineage and n in lineage:
            genomes.append((counter, o, n, o, True))
            unit_anc[o] = old_lineage[o]
        else:
            dropped["no full lineage"] += 1
    new_ids = {r.id for r in new.store.rows().nodes}
    new_count: Counter = Counter()  # genomes (all of them, shared or not) at or below each node of the new release
    every = lineages(new, set(new_species.values()))
    for species, genomes_in in Counter(new_species.values()).items():
        for node in every.get(species, ()):
            new_count[node] += genomes_in
    log(f"{old_version} -> {new_version}: {len(old_species)} and {len(new_species)} genomes, {len(genomes)} shared ({sum(k != c for k, c in pairs)} of them under another version of the accession), {len(unit_anc)} old species", dict(dropped))
    prov = {
        "old": {"taxonomy": str(old), "files": provenance_files(old), "genomes": len(old_species)},
        "new": {"taxonomy": str(new), "files": provenance_files(new), "genomes": len(new_species)},
        "shared genomes": len(genomes),
        "shared under another version of the accession": sum(k != c for k, c in pairs),
        "dropped": dict(dropped),
    }
    return dict(genomes=genomes, lineage=lineage, unit_anc=unit_anc, informal=set(), new_ids=new_ids, new_count=dict(new_count), provenance=prov)


# -- whole nodes: same names ----------------------------------------------------


def same_names(src: n2g.Source, new_ids: set) -> dict:
    """Nothing hidden, leaf weights, no ladder, **with ``cap=True``** (the translation keeps the rank of the old node: "what does this name now mean
    at this rank?"), per rank of the old node and threshold: how many old nodes keep their name, and what the answer is when the name exists but is
    not the answer.  The answer is the same node (``same name``), another node of the rank (``own``), a higher node (the genomes are split: ``higher``) or
    none.  Counted in nodes."""
    out: dict = defaultdict(Counter)
    for (lvl, node), _ in src.members.items():
        clade = src.clade("leaf", (lvl, node))
        placed = clade.place({}, 0.0, n2g.THRESHOLDS)
        exists = node in new_ids
        retention = 0.0
        idx = src.gid.get(node)
        if idx is not None:
            pos = int(np.searchsorted(clade.sorted, idx))
            if pos < len(clade.sorted) and clade.sorted[pos] == idx:
                retention = float(clade.below[clade.order[pos]] / clade.total)
        for ti, thr in enumerate(n2g.THRESHOLDS):
            v = int(placed[ti])
            c = out[GTDB_RANKS[lvl], thr]
            c["nodes"] += 1
            c["exists"] += exists
            c["retained less than half"] += exists and retention < 0.5
            if v in (ROOT, NOTHING):
                where, same = "none", False
            else:
                v = src.capped(v, lvl)
                where, same = ("own" if src.glevel[v] == lvl else "higher"), src.gids[v] == node
            c[f"answer {where}"] += 1
            c["same name"] += same
            if exists and not same:
                c["name exists, answer is another node"] += 1
                c[f"name exists, answer {where}"] += 1
            if not exists:
                c[f"name gone, answer {where}"] += 1
    return out


# -- the baseline: the same name ------------------------------------------------


def baseline(data: dict, src: n2g.Source, res: n2g.Results, n_sample: int, seed: int, limit: int | None) -> None:
    """The naive rule on the leave-out queries of ``n2g.run`` (the same ones): the first ancestor-or-self of the old node whose name is a node of the new
    release is the answer, whether or not it holds the genome; it is right when it lies on the truth's lineage.  The name must exist in the new release
    *without the hidden genome(s)* (a node that only the hidden genome makes exist would give the truth away): its genomes, all of them, shared or
    not, less the hidden ones, must be more than none."""
    count, config = data["new_count"], ("same name", 0.0, False, False)
    half = tw.halves({"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]})

    def answer(levels, hidden: Counter, truths, scenarios) -> None:
        """``truths``: ``(GTDB species, weight)`` of the hidden genomes; ``hidden``: how many hidden genomes lie at or below each node of the new release."""
        node = next((x for _, x in levels if count.get(x, 0) - hidden[x] > 0), None)
        for scenario in scenarios:
            tally = res.tallies[scenario, config]
            for sid, weight in truths:
                if node is not None and node in src.gid:
                    tally.add(weight, src, src.gid[node], sid)
                else:  # no answer, or a node that holds no shared genome and so cannot be on the truth's lineage
                    tally.n += weight
                    tally.none += weight * (node is None)
                    if node is not None:
                        tally.ph[next(k for k, x in levels if x == node)] += weight

    small, picked = n2g.select_logo(data, random.Random(seed), n_sample)
    for members in (small[:limit], picked):
        for i in members:
            _, _, sid, unit, _ = data["genomes"][i]
            answer(n2g.logo_levels(src, unit), Counter(src.lineage[sid]), [(sid, 1.0)], ("logo", f"logo:{half[src.lineage[sid][1]]}"))
    eligible: dict = defaultdict(list)
    for _, _, sid, unit, _ in data["genomes"]:
        eligible[src.unit_anc[unit][6]].append(sid)
    for node, sids in list(eligible.items())[:limit]:
        anc = src.unit_anc[src.members[6, node][0]]
        levels = [(k, anc[k]) for k in range(5, -1, -1) if anc[k]]
        hidden = Counter(x for sid in sids for x in src.lineage[sid])
        for sid, k in Counter(sids).items():  # a species weighs 1: each genome 1/n
            answer(levels, hidden, [(sid, k / len(sids))], ("lso", f"lso:{half[src.lineage[sid][1]]}"))


# -- aliases ---------------------------------------------------------------------

NMIN_BINS = ((2, 2), (3, 4), (5, 9), (10, 29), (30, 10**9))  # shared genomes of the old node
HIDES = 10  # genomes hidden, one at a time, per old node


def alias_study(data: dict, src: n2g.Source, seed: int) -> dict:
    """Leave-out reliability of the alias rule of the summary: for every old node whose name is not a node of the new release and that has at least two shared
    genomes, hide up to ``HIDES`` of them one at a time, derive the alias (``cap=True``, leaf weights, a node of the node's own rank) from the rest, and
    count per ``(half, rank, threshold, bin of shared genomes)``: ``queries``, ``derived`` and ``right`` (the hidden genome's node of that rank is the alias)."""
    rng = random.Random(seed)
    half = tw.halves({"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]})
    by_unit: dict = defaultdict(list)
    for _, _, sid, unit, _ in data["genomes"]:
        by_unit[unit].append(sid)
    out: dict = defaultdict(Counter)
    for (lvl, node), units in sorted(src.members.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        if node in data["new_ids"]:
            continue  # the name exists: never an alias
        pool = [(u, sid) for u in units for sid in by_unit[u]]
        if len(pool) < 2:
            continue
        evidence = next(i for i, (low, high) in enumerate(NMIN_BINS) if low <= len(pool) <= high)
        clade = src.clade("leaf", (lvl, node))
        for unit, sid in rng.sample(pool, min(HIDES, len(pool))):
            delta, dtotal = n2g.delta_genome(src, "leaf", unit, sid)
            placed = clade.place(delta, dtotal, n2g.THRESHOLDS)
            for ti, thr in enumerate(n2g.THRESHOLDS):
                v = int(placed[ti])
                c = out[half[src.lineage[sid][1]], GTDB_RANKS[lvl], thr, evidence]
                c["queries"] += 1
                if v in (ROOT, NOTHING):
                    continue
                v = src.capped(v, lvl)
                if src.glevel[v] == lvl:
                    c["derived"] += 1
                    c["right"] += src.gids[v] == src.lineage[sid][lvl]
    return out


def alias_tables(study: dict, old: str, new: str) -> tuple[str, dict]:  # noqa: C901
    """The reliability tables of one pair, and the pooled counts ``{(half, threshold, smallest evidence bin): (derived, right)}`` for the criterion."""
    pooled: dict = defaultdict(lambda: [0, 0, 0])
    for (half, _, thr, evidence), c in study.items():
        for first in range(evidence + 1):  # the rule "at least the evidence of bin `first`" takes every bin from there up
            p = pooled[half, thr, first]
            p[0] += c["queries"]
            p[1] += c["derived"]
            p[2] += c["right"]
    rows = []
    for first in range(len(NMIN_BINS) - 1):
        for thr in n2g.THRESHOLDS:
            cells = []
            for half in ("A", "B"):
                q, d, r = pooled[half, thr, first]
                cells += [f"{100 * d / q:.1f}" if q else "", f"{100 * r / d:.2f}" if d else ""]
            rows.append([f"{NMIN_BINS[first][0]}", f"{thr}", *cells])
    text = (
        f"#### GTDB {old} → {new}: aliases by leave-out\n\nOld nodes whose name is not a node of {new}, with at least the given number of shared genomes; one genome hidden at a time (up to {HIDES} per node), alias from the rest "
        "(`cap=True`, leaf weights, a node of the node's own rank).  *derived*: share of the hidden-genome queries that give an alias; *precision*: share of those whose alias is the hidden genome's node of that rank.\n\n"
        + table(rows, ["at least shared genomes", "threshold", "A: derived %", "A: precision %", "B: derived %", "B: precision %"])
    )
    rows = []
    for rank in reversed(GTDB_RANKS):
        for thr in (0.7, 0.9):
            q = d = r = 0
            for (_, rk, th, _), c in study.items():
                if rk == rank and th == thr:
                    q, d, r = q + c["queries"], d + c["derived"], r + c["right"]
            if q:
                rows.append([rank, f"{thr}", f"{q}", f"{100 * d / q:.1f}", f"{100 * r / d:.2f}" if d else ""])
    text += "\n\nPer rank (at least two shared genomes):\n\n" + table(rows, ["rank", "threshold", "hidden-genome queries", "derived %", "precision %"])
    rows = []
    for evidence, (low, high) in enumerate(NMIN_BINS):
        for thr in (0.7, 0.9):
            q = d = r = 0
            for (_, _, th, ev), c in study.items():
                if ev == evidence and th == thr:
                    q, d, r = q + c["queries"], d + c["derived"], r + c["right"]
            if q:
                rows.append([f"{low}+" if high >= 10**9 else f"{low}" if low == high else f"{low}-{high}", f"{thr}", f"{q}", f"{100 * d / q:.1f}", f"{100 * r / d:.2f}" if d else ""])
    text += "\n\nBy the number of shared genomes of the old node:\n\n" + table(rows, ["shared genomes", "threshold", "hidden-genome queries", "derived %", "precision %"])
    return text + "\n", dict(pooled)


def coverage(names: dict, old_nodes: Counter, thr: float = 0.9) -> str:
    """What the nodes of the old release are, per rank, at threshold ``thr`` (leaf weights, ``cap=True``, so the answer has the old node's rank)."""
    rows = []
    for rank in reversed(GTDB_RANKS):
        c = names[rank, thr]
        n = c["nodes"]
        rows.append(
            [
                rank,
                f"{old_nodes[rank]}",
                f"{old_nodes[rank] - n}",
                f"{c['same name']}",
                f"{c['name exists, answer own']}",
                f"{c['name exists, answer higher'] + c['name exists, answer none']}",
                f"{c['name gone, answer own']}",
                f"{c['name gone, answer higher'] + c['name gone, answer none']}",
            ]
        )
    rows.append(["all ranks", *(f"{sum(int(r[i]) for r in rows)}" for i in range(1, 8))])
    return table(rows, ["rank", "nodes of the old release", "no shared genome", "name exists, same node is the answer", "name exists, another node of the rank is the answer (changed meaning)", "name exists, answer higher or none", "name gone: alias possible", "name gone: unresolved"])


def alias_report(aliases: dict) -> str:
    """The alias file: coverage and reliability per pair, and what the criterion of the summary picks (both 226 -> 232 and 214.1 -> 232, both halves, 98 %)."""
    md = ["## GTDB release → release: aliases (\"the old name now means X\")\n\nThe rule and its criterion are in the summary.  Coverage is nothing hidden, threshold 0.9, leaf weights, `cap=True` for the alias."]
    for (old, new), ((study_md, _), cover) in aliases.items():
        md.append(f"### GTDB {old} → {new}\n\n{cover}\n\n{study_md}")
    pairs = [("214.1", "232"), ("226", "232")]
    good = []
    for first in range(len(NMIN_BINS) - 1):
        for thr in n2g.THRESHOLDS:
            cells = [aliases[pair][0][1][half, thr, first] for pair in pairs for half in "AB"]
            if all(c[1] and c[2] / c[1] >= 0.98 for c in cells):
                good.append((sum(c[1] for c in cells), first, thr))
    if good:
        _, first, thr = max(good)
        rule = f"**{NMIN_BINS[first][0]} shared genomes at least, threshold {thr}**"
    else:
        rule = "**none**: no combination reaches 98 % on both halves in both pairs"
    rows = []
    for first in range(len(NMIN_BINS) - 1):
        for thr in n2g.THRESHOLDS:
            cells = [aliases[pair][0][1][half, thr, first] for pair in pairs for half in "AB"]
            rows.append([f"{NMIN_BINS[first][0]}", f"{thr}", *(f"{100 * c[2] / c[1]:.2f}" if c[1] else "" for c in cells), f"{sum(c[1] for c in cells)}"])
    md.append(
        "### The criterion\n\nPooled precision of the derived aliases (%), by the smallest evidence and the threshold, for each half of each pair, and the number of aliases derived by all the hidden-genome queries together:\n\n"
        + table(rows, ["at least shared genomes", "threshold", "214.1 → 232 A", "214.1 → 232 B", "226 → 232 A", "226 → 232 B", "derived (queries)"])
        + f"\n\nThe rule with at least 98 % in all four cells and the most aliases: {rule}."
    )
    return "\n\n".join(md) + "\n"


def alias_chains(db: str) -> str:
    """How aliases behave across three releases (214.1, 226, 232), with the loader's own function (``omnitax.loaders.gtdb_aliases``) on the releases of the file:
    a name that two older releases have and the newest lacks gets the same target from each, and the chain 214.1 -> 226 -> 232 gives what the direct alias gives."""
    from omnitax.loaders import gtdb_aliases

    def release(version: str):
        taxonomy = omnitax.open(db, f"gtdb:{version}")
        rows = taxonomy.store.rows()
        nodes = list(rows.nodes)
        return nodes, list(rows.links)

    def entries(nodes, links):
        by_id = {r.id: r for r in nodes}
        for link in links:
            chain, node = [], link.node
            while node is not None and node != "root":
                chain.append(node)
                node = by_id[node].parent
            yield link.key, ";".join(reversed(chain))

    new, mid, old = release("232"), release("226"), release("214.1")
    a_mid, c_mid = gtdb_aliases(*new, entries(*mid))
    a_old, c_old = gtdb_aliases(*new, entries(*old))
    a_old_mid, _ = gtdb_aliases(*mid, entries(*old))
    both = a_mid.keys() & a_old.keys()
    same = sum(a_mid[k] == a_old[k] for k in both)
    in_new = {r.id for r in new[0]}
    chained = {k: a_mid[v] for k, v in a_old_mid.items() if v in a_mid and k not in in_new}
    direct = {k: v for k, v in chained.items() if k in a_old}
    agree = sum(a_old[k] == v for k, v in direct.items())
    return (
        "### Across three releases\n\n`gtdb_aliases` (the loader's function) for the names of 226 and of 214.1 that 232 lacks, at the rule of the summary (threshold 0.7, two genomes):\n\n"
        f"- names of 226 with shared genomes: {c_mid['exist']:,} exist in 232 (no alias), {c_mid['alias']:,} get an alias, {c_mid['few']:,} are gone and have fewer than two shared genomes, {c_mid['split']:,} are gone and split; "
        f"names of 214.1: {c_old['exist']:,} exist, {c_old['alias']:,} get an alias, {c_old['few']:,} have fewer than two shared genomes, {c_old['split']:,} are split.\n"
        f"- aliases from 226: {len(a_mid):,}; from 214.1: {len(a_old):,}; names that both give an alias: {len(both):,}, with the same target for {same:,} ({100 * same / len(both):.2f} %).  "
        "(`gtdb:232+aliases:226+aliases:214.1` gives a name that both have the alias of 226, the release nearest to 232.)\n"
        f"- the chain 214.1 → 226 → 232 (a 214.1 name that 226 still has, whose 226 node has an alias in 232): {len(chained):,} names, {len(direct):,} of them with a direct alias from 214.1, and the chain gives the same target for {agree:,} of those.\n"
    )


# -- reports ------------------------------------------------------------------


def config_key(config: tuple) -> tuple:
    """The configuration without its ladder (a no-op here)."""
    return (config[0], config[1], False, config[3])


def heldout(res: n2g.Results, old: str, new: str, description: str) -> tuple[str, dict]:
    """The pick of the criterion on each half, judged on the other, and what the rule of the summary says for this pair."""
    md = [f"### GTDB {old} → {new}: tuned on half of the phyla, judged on the other half\n\n{description}"]
    verdict: dict = {"picks": {}}
    rows = []
    for chosen_on, other in (("A", "B"), ("B", "A")):
        config = n2g.pick(res, f"logo:{chosen_on}")
        verdict["picks"][chosen_on] = config
        mine, held, fb = res.stats(f"logo:{chosen_on}", config), res.stats(f"logo:{other}", config), res.stats(f"logo:{other}", FALLBACK)
        verdict.setdefault("held", {})[other] = (held, fb)
        rows.append([f"half {chosen_on}", n2g.label(config), f"{100 * mine['precision']:.2f}", f"{mine['yield_']:.2f}", f"{100 * held['precision']:.2f}", f"{100 * held['lenient']:.2f}", f"{held['yield_']:.2f}", f"{100 * fb['precision']:.2f}", f"{fb['yield_']:.2f}"])
    md.append(table(rows, ["picked on", "picked", "pick: strict %", "pick: yield", "held out: strict %", "held out: lenient %", "held out: yield", "fallback held out: strict %", "fallback: yield"]))
    full = n2g.pick(res, "logo")
    verdict["full"] = full
    same = config_key(verdict["picks"]["A"]) == config_key(verdict["picks"]["B"]) == config_key(full)
    gain = all(h["yield_"] - fb["yield_"] >= n2g.MIN_YIELD_GAIN and h["precision"] >= n2g.CRITERION_FLOOR for h, fb in verdict["held"].values())
    verdict["supports"] = bool(same and gain and config_key(full) != config_key(FALLBACK))
    md.append(
        f"Both halves and the full set pick the same configuration (ignoring the ladder): **{'yes' if same else 'no'}** (half A `{n2g.label(verdict['picks']['A'])}`, half B `{n2g.label(verdict['picks']['B'])}`, all `{n2g.label(full)}`).  "
        f"On each held-out half the pick has a strict precision of at least 95 % and a yield at least {n2g.MIN_YIELD_GAIN} above the fallback's: **{'yes' if gain else 'no'}**.  "
        f"So this pair {'supports' if verdict['supports'] else 'does not support'} a default other than the fallback."
    )
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = []
        for half in "AB":
            for config in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), ("leaf", 1.0, False, False), ("same name", 0.0, False, False), verdict["picks"]["A"], verdict["picks"]["B"], full]):
                rows.append([f"half {half}: {n2g.label(config) if config[0] != 'same name' else 'same name (baseline)'}", *n2g.fields(res.stats(f"{scenario}:{half}", config))])
        md.append(f"#### {title}, by half\n\n" + table(rows, n2g.HEADER))
    return "\n\n".join(md) + "\n", verdict


def report(res: n2g.Results, whole: dict, names: dict, verdict: dict, data: dict, old: str, new: str, info: dict, outdir: Path) -> str:
    prov = data["provenance"]
    md = [
        f"## GTDB {old} → {new}\n\nShared genomes: {prov['shared genomes']:,} ({prov['old']['genomes']:,} in {old}, {prov['new']['genomes']:,} in {new}); {len(data['unit_anc']):,} species of {old} hold some.  "
        "Strict precision = correct / answered (the truth is the lineage of the hidden genome in the new release, so an answer is right or wrong); lenient also ignores GTDB's `_A` suffixes."
    ]
    # whole nodes
    rows = []
    for config in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), ("leaf", 1.0, False, False), ("genome", 0.9, False, False), ("leaf", 0.9, False, True), ("leaf", 0.7, False, True), verdict["full"]]):
        for rank in reversed(GTDB_RANKS):
            c = whole.get((rank, config))
            if c:
                total = sum(c.values())
                rows.append([n2g.label(config), rank, f"{total}", *(f"{100 * c[a] / total:.1f}" for a in ("species", "genus", "family", "order", "class", "phylum", "domain", "root", "none"))])
    md.append("### Nothing hidden: the rank of the answer for every node of the old release that holds shared genomes (% of the nodes of that rank)\n\n" + table(rows, ["config", "query rank", "nodes", "species %", "genus %", "family %", "order %", "class %", "phylum %", "domain %", "root %", "none %"]))
    rows = []
    for thr in n2g.THRESHOLDS:
        for rank in reversed(GTDB_RANKS):
            c = names[rank, thr]
            n = c["nodes"]
            e = c["exists"]
            rows.append(
                [
                    f"{thr}",
                    rank,
                    f"{n}",
                    f"{100 * e / n:.1f}",
                    f"{100 * c['answer own'] / n:.1f}",
                    f"{100 * (c['answer higher'] + c['answer none']) / n:.1f}",
                    f"{100 * c['same name'] / n:.1f}",
                    f"{c['name exists, answer is another node']}",
                    f"{100 * c['name exists, answer is another node'] / e:.1f}" if e else "",
                    f"{c['name exists, answer own']}",
                    f"{c['name exists, answer higher'] + c['name exists, answer none']}",
                    f"{c['retained less than half']}",
                ]
            )
    md.append(
        "### Nothing hidden: same names (leaf weights, `cap=True`: the answer keeps the rank of the old node)\n\n`name exists`: the node's name is a node of the new release.  `same name`: the answer is that node.  "
        "When the name exists and is not the answer the genomes sit elsewhere: `answer own` is another node of the same rank (the name now means other genomes: the case where matching names is wrong), `answer higher` the genomes went to several new nodes.  "
        "`retained < half`: the node of that name holds less than half of the genomes of the old node.\n\n"
        + table(rows, ["threshold", "rank", "old nodes", "name exists %", "answer own rank %", "answer higher %", "same name %", "name exists, other answer", "% of those that exist", "of those, same rank", "of those, higher", "retained < half"])
    )
    titles = (("lso", "Leave-one-species-out (hide an old species in the new release, ask for its genus, then upwards)"), ("logo", "Leave-one-genome-out (hide a genome in the new release, ask for its old species, then upwards)"))
    for scenario, title in titles:
        n = res.tallies[scenario, FALLBACK].n
        rows = [[n2g.label(c), *n2g.fields(res.stats(scenario, c))] for c in n2g.configs()]
        rows.append(["same name (baseline)", *n2g.fields(res.stats(scenario, ("same name", 0.0, False, False)))])
        md.append(f"### {title}\n\nn = {n:.0f}.\n\n" + table(rows, n2g.HEADER))
    for scenario, title in titles:
        rows = [n2g.rank_row(n2g.label(c), res.stats(scenario, c)) for c in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), ("leaf", 1.0, False, False), verdict["full"]])]
        md.append(f"### {title}: strict precision / recall (%) at each rank\n\n" + table(rows, ["config", *GTDB_RANKS]))
    md.append(f"Runtime {info['runtime']:.0f} s, peak RSS {info['rss'] / 1024:.0f} MB.  Verify: {info.get('verify', 'not run')}")
    text = "\n\n".join(md) + "\n"
    stem = f"gtdb_release_{old}_to_{new}"
    (outdir / f"{stem}.md").write_text(text)
    with open(outdir / f"{stem}.csv", "w") as out:
        out.write("scenario,weight,threshold,ranks,cap,n,none,correct,lenient_correct,root,yield_sum," + ",".join(f"{f}_{r}" for f in ("pred", "judged", "right") for r in GTDB_RANKS) + "\n")
        for (scenario, config), t in sorted(res.tallies.items(), key=str):
            if ":" in scenario and scenario.split(":")[1] not in ("A", "B"):
                continue
            out.write(f"{scenario},{config[0]},{config[1]},{int(config[2])},{int(config[3])},{t.n:.4f},{t.none:.4f},{t.ok:.4f},{t.lenient:.4f},{t.root:.4f},{t.yld:.4f}," + ",".join(f"{x:.4f}" for f in (t.ph, t.judged, t.right) for x in f) + "\n")
    with open(outdir / f"{stem}_same_names.csv", "w") as out:
        keys = sorted({k for c in names.values() for k in c})
        out.write("rank,threshold," + ",".join(keys) + "\n")
        for (rank, thr), c in sorted(names.items(), key=str):
            out.write(f"{rank},{thr}," + ",".join(str(c[k]) for k in keys) + "\n")
    return text


# -- verification against omnitax -------------------------------------------


def library_kwargs(config: tuple) -> dict:
    return n2g.library_kwargs(config)


def verify(src: n2g.Source, data: dict, db: str, old_v: str, new_v: str, n: int, seed: int) -> str:
    """Whole nodes against ``old.translate(node, new)``, and leave-out queries against small copies of the releases whose new one lacks the hidden links."""
    import omnitax
    from omnitax.store import Rows

    old, new = omnitax.open(db, f"gtdb:{old_v}"), omnitax.open(db, f"gtdb:{new_v}")
    rng = random.Random(seed)
    defaults = old.defaults_for(new)
    keys = sorted(k for k, units in src.members.items() if k[0] >= 3 and len(units) >= 2)
    checked = bad = absent = 0
    sample = rng.sample(keys, min(n, len(keys)))
    for lvl, node in sample:
        for mode in n2g.MODES:
            placed = src.clade(mode, (lvl, node)).place({}, 0.0, n2g.THRESHOLDS)
            for ti, thr in enumerate(n2g.THRESHOLDS):
                if thr not in (0.5, 0.9, 1.0):
                    continue
                for ladder in n2g.LADDERS:
                    for cap in n2g.CAPS:
                        v = int(placed[ti])
                        mine = None if v == NOTHING or (v == ROOT and ladder) else "root" if v == ROOT else src.gids[src.capped(v, lvl) if cap else v]
                        ref = old.translate(node, new, **library_kwargs((mode, thr, ladder, cap)))
                        checked += 1
                        if (ref.id if ref else None) != mine:
                            bad += 1
                            if bad <= 8:
                                log("MISMATCH", node, mode, thr, ladder, cap, "omnitax", ref, "bench", mine)
                        if ladder and not cap:  # abstention changes nothing between two GTDB releases
                            checked += 1
                            other = old.translate(node, new, **{**library_kwargs((mode, thr, ladder, cap)), "min_informative": 0.2})
                            absent += (other.id if other else None) != (ref.id if ref else None)
                bare = old.translate(node, new, weight=mode, threshold=thr)
                explicit = old.translate(node, new, weight=mode, threshold=thr, ranks=defaults.ranks or (), min_informative=defaults.min_informative, exclude=new.uninformative if defaults.exclude_uninformative else (), cap=defaults.cap)
                checked += 1
                if (bare.id if bare else None) != (explicit.id if explicit else None):
                    bad += 1
                    log("MISMATCH default", node, mode, thr, "bare", bare, "defaults", explicit)
        # the bare call, with nothing said, is the default of the pair: threshold 0.8, leaf weights, cap
        placed = src.clade("leaf", (lvl, node)).place({}, 0.0, n2g.THRESHOLDS)
        v = int(placed[n2g.THRESHOLDS.index(DEFAULT[1])])
        mine = None if v == NOTHING else "root" if v == ROOT else src.gids[src.capped(v, lvl)]
        ref = old.translate(node, new)
        checked += 1
        if (ref.id if ref else None) != mine:
            bad += 1
            log("MISMATCH bare default", node, "omnitax", ref, "bench", mine)
    whole = f"whole nodes: {checked} comparisons ({len(sample)} nodes of the order or finer, both weights, thresholds 0.5, 0.9 and 1.0, with and without ladder and cap, abstention 0.2 against off, the bare call with a weight and a threshold against the pair's defaults, and the bare call `translate(node, new)` against the configuration the benchmark computes for the default), {bad} mismatches, {absent} differences with abstention on"
    log("verify,", whole)
    leave = verify_leave_out(src, data, old, new, rng, n, Rows)
    return f"{whole}; {leave}"


LEAVE_OUT_CONFIGS = (FALLBACK, DEFAULT, ("leaf", 0.5, True, True), ("genome", 0.5, False, False), ("leaf", 0.8, True, False), ("genome", 1.0, False, True), ("leaf", 1.0, False, False))
FAMILY, FAMILY_LIMIT = 4, 3000


def verify_leave_out(src: n2g.Source, data: dict, old, new, rng: random.Random, n: int, Rows) -> str:
    """Queries in families of the old release of at most ``FAMILY_LIMIT`` shared genomes whose answer under the fallback comes from the family or finer.
    The library has no "hide": the new release is rebuilt from a small copy without the links of the hidden genome(s), the old one is a small copy."""
    from omnitax import Taxonomy

    by_family: dict = defaultdict(list)
    for rec in data["genomes"]:
        by_family[src.unit_anc[rec[3]][FAMILY]].append(rec)
    small = {f: g for f, g in by_family.items() if len(g) <= FAMILY_LIMIT}
    pool = [(fam, rec) for fam in sorted(small) for rec in small[fam]]
    genome_queries, species_queries = [], []
    while len(genome_queries) < n // 2 or len(species_queries) < n // 2:
        fam, rec = rng.choice(pool)
        _, _, sid, unit, _ = rec
        ti = n2g.THRESHOLDS.index(0.9)
        if len(genome_queries) < n // 2 and n2g.leave_one_genome_out(src, FALLBACK[0], unit, sid)[1][ti, 0, 0] >= FAMILY:
            genome_queries.append((fam, rec))
        node = src.unit_anc[unit][6]
        fresh = len(species_queries) < n // 2 and node not in {x[1] for x in species_queries}
        if fresh and n2g.leave_one_species_out(src, FALLBACK[0], node)[1][ti, 0, 0] >= FAMILY:
            species_queries.append((fam, node))
    wanted = sorted({fam for fam, _ in genome_queries + species_queries})
    old_small = old.subset([rec[3] for fam in wanted for rec in small[fam]])
    new_small = new.subset([rec[2] for fam in wanted for rec in small[fam]])
    rows = new_small.store.rows()
    nodes, names, aliases, links, meta = list(rows.nodes), list(rows.names), list(rows.aliases), list(rows.links), rows.meta
    log(f"leave-out check: {len(genome_queries)} genome and {len(species_queries)} species queries in {len(wanted)} families; copies with {len(nodes)} and {old_small.stats()['nodes']} nodes")
    checked = bad = skipped = 0
    for kind, queries in (("genome", genome_queries), ("species", species_queries)):
        for fam, what in queries:
            if kind == "genome":
                _, _, sid, unit, _ = what
                hidden, levels = {what[0]}, [lv for lv in n2g.logo_levels(src, unit) if lv[0] >= FAMILY]
            else:
                members = set(src.members[6, what])
                hidden = {r[0] for r in small[fam] if r[3] in members}
                anc = src.unit_anc[src.members[6, what][0]]
                levels = [(k, anc[k]) for k in range(5, FAMILY - 1, -1) if anc[k]]
            target = Taxonomy.build(Rows(nodes, names, aliases, (lk for lk in links if lk.key not in hidden), meta), new.kind, new.version)
            for mode, thr, ladder, cap in LEAVE_OUT_CONFIGS:
                found, at = n2g.leave_one_genome_out(src, mode, unit, sid) if kind == "genome" else n2g.leave_one_species_out(src, mode, what)
                ti = n2g.THRESHOLDS.index(thr)
                v, level = int(found[ti, int(ladder), int(cap)]), int(at[ti, int(ladder), int(cap)])
                if level < FAMILY:
                    skipped += 1
                    continue
                ref, ref_level = None, None
                for lvl, node in levels:
                    ref = old_small.translate(node, target, **library_kwargs((mode, thr, ladder, cap)))
                    if ref:
                        ref_level = lvl
                        break
                checked += 1
                mine = "root" if v == ROOT else src.gids[v]
                if (mine, level) != ((ref.id, ref_level) if ref else (None, None)):
                    bad += 1
                    if bad <= 8:
                        log("MISMATCH leave-out", kind, mode, thr, ladder, cap, "omnitax", ref, ref_level, "bench", mine, level)
            target.close()
    line = (
        f"leave-out: {checked} comparisons ({len(genome_queries)} leave-one-genome-out and {len(species_queries)} leave-one-species-out queries, "
        f"{len(LEAVE_OUT_CONFIGS)} configurations; {skipped} not compared because the benchmark's answer came from above the family), {bad} mismatches"
    )
    log("verify,", line)
    return line


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("db", help="an omnitax file with gtdb:214.1, gtdb:226 and gtdb:232")
    ap.add_argument("--pair", action="append", metavar="OLD:NEW", help="a pair of release versions to run [214.1:232, 226:232, 232:226]")
    ap.add_argument("--sample", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    ap.add_argument("--cache", default="scratch/bench", help="directory of the prepared tables (pickles)")
    ap.add_argument("--verify", type=int, default=0, help="cross-check N random nodes and N leave-out queries per pair against Taxonomy.translate")
    ap.add_argument("--limit", type=int, help="only the first N small-species and species queries (a quick look; no summary)")
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    pairs = [tuple(p.split(":")) for p in args.pair] if args.pair else PAIRS
    verdicts, provs, texts, aliases = {}, {}, [], {}
    for old, new in pairs:
        started = time.perf_counter()
        cache = Path(args.cache) / f"prepared_release_{old}_{new}.pkl"
        if cache.exists():
            data = pickle.loads(cache.read_bytes())
        else:
            data = prepare(args.db, old, new)
            cache.write_bytes(pickle.dumps(data))
        src = n2g.Source(data)
        src.informal_units = data["informal"]
        res = n2g.Results(src)
        n2g.run(data, src, args.sample, args.seed, res, args.limit)
        baseline(data, src, res, args.sample, args.seed, args.limit)
        whole = n2g.whole_nodes(src)
        names = same_names(src, data["new_ids"])
        info: dict = {}
        if args.verify:
            info["verify"] = verify(src, data, args.db, old, new, args.verify, args.seed)
        old_nodes = Counter(r.rank for r in omnitax.open(args.db, f"gtdb:{old}").store.rows().nodes)
        aliases[old, new] = (alias_tables(alias_study(data, src, args.seed), old, new), coverage(names, old_nodes))
        half = {"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]}
        held, verdict = heldout(res, old, new, tw.describe_halves(half, tw.halves(half)))
        info |= {"runtime": time.perf_counter() - started, "rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
        texts.append(report(res, whole, names, verdict, data, old, new, info, outdir))
        verdicts[old, new] = (verdict, held)
        provs[f"{old} -> {new}"] = data["provenance"]
        del src, res, whole
    if not args.limit and len(verdicts) == len(PAIRS):
        same = len({n2g.label(config_key(v["full"])) for v, _ in verdicts.values()}) == 1
        supports = all(v["supports"] for v, _ in verdicts.values())
        lines = [f"- {o} → {n}: picks `{n2g.label(v['picks']['A'])}` (A), `{n2g.label(v['picks']['B'])}` (B), `{n2g.label(v['full'])}` (all); supports a default: **{'yes' if v['supports'] else 'no'}**" for (o, n), (v, _) in verdicts.items()]
        verdict_text = "\n".join(lines) + (
            f"\n\nThe three pairs pick the same configuration on the full set: **{'yes' if same else 'no'}**.  The rule written in advance (the same pick on both halves of every pair, "
            f"strict precision of at least 95 % and a yield at least {n2g.MIN_YIELD_GAIN} above the fallback's on each held-out half) is **{'met' if same and supports else 'not met'}**.  "
            "`DEFAULTS[(\"gtdb\", \"gtdb\")]` is entered nonetheless, by the owner's decision: threshold 0.8, leaf weights, `cap` (the configuration of the full set in all three pairs; "
            "a half whose pick differs is listed above, and the fallback means threshold 0.9, leaf weights, no cap)."
        )
        (outdir / "gtdb_release_heldout.md").write_text("## GTDB release → release: the pick of the criterion, per pair\n\n" + verdict_text + "\n\n" + "\n\n".join(h for _, h in verdicts.values()))
        (outdir / "gtdb_release_aliases.md").write_text(alias_report(aliases) + "\n" + alias_chains(args.db))
        (outdir / "gtdb_release_provenance.json").write_text(json.dumps(provs, indent=1) + "\n")
        print(verdict_text)
    print(base.table([[o + " -> " + n] for o, n in pairs], ["pairs"]))
    log("done")


if __name__ == "__main__":
    main()
