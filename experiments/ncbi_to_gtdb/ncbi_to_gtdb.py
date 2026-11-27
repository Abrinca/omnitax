"""Leave-out benchmark for NCBI -> GTDB: which weights, threshold, ladder and cap place an NCBI node into GTDB best?

The design is in experiments/ncbi_to_gtdb/summary.md ("ncbi_to_gtdb.py").  In short: a query is an NCBI node of a standard rank that holds genomes GTDB
has; the genomes under it vote with their GTDB species.  Leave-one-genome-out hides one genome (its link) and asks for its NCBI node, then
for its ancestors in turn; leave-one-species-out hides an NCBI species and asks for its genus, then upwards.  The truth is the GTDB lineage
of the hidden genome, so every answer is correct (an ancestor-or-self of the truth) or wrong; a lenient score also accepts GTDB's ``_A``
suffix splits as equal.  Every clade is a set of numpy arrays (the weight at or below each GTDB node), hiding adjusts them, and all
thresholds of a query are judged in one step.  ``--verify`` cross-checks whole nodes and leave-out queries against ``Taxonomy.translate``.

    uv run --with numpy python -m experiments.ncbi_to_gtdb.ncbi_to_gtdb --taxdump scratch/cache/new_taxdump.tar.gz \
        --gtdb-dir scratch/cache --cache scratch/bench/prepared_n2g.pkl --verify 200
"""

from __future__ import annotations

import argparse
import json
import pickle
import random
import re
import resource
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from experiments.consensus_rule import consensus as base  # provenance(), file_record(), table(), log(); imports omnitax
from experiments.consensus_rule.consensus import GTDB_RANKS, log, table
from experiments.gtdb_to_ncbi import translate_weights as tw  # halves(): the same two halves of the GTDB phyla

THRESHOLDS = (0.5, 0.7, 0.8, 0.9)
MODES = ("genome", "leaf")
LADDERS = (False, True)  # ranks=GTDB_RANKS or none
CAPS = (False, True)
EPSILON = 1e-9  # omnitax.consensus.EPSILON
SMALL = 1e-12
RIDX = {r: i for i, r in enumerate(GTDB_RANKS)}
SUFFIX = re.compile(r"_[A-Z]+(?= |$)")  # GTDB's split suffixes: g__Bacillus_A, s__Bacillus_A anthracis
ROOT, NOTHING = -1, -2  # an answer that is GTDB's root; no answer yet
FALLBACK = ("leaf", 0.9, False, False)  # what translate does for a pair nobody measured: plain voting, no ladder, no cap
CRITERION_FLOOR = 0.95  # strict precision of the pick (summary.md: "How the default is decided")
MIN_YIELD_GAIN = 0.1  # of a default over the fallback, on each held-out half
FAMILY = 4  # level of the family


def configs() -> list[tuple]:
    """``(weight, threshold, ladder, cap)``."""
    return [(m, t, ladder, cap) for cap in CAPS for ladder in LADDERS for t in THRESHOLDS for m in MODES]


def label(config: tuple) -> str:
    mode, thr, ladder, cap = config
    return f"{mode} t={thr}" + (" ranks" if ladder else "") + (" cap" if cap else "")


# -- data ---------------------------------------------------------------------


def prepare(args) -> dict:
    """Plain-python tables: GTDB lineages of the species, the NCBI standard-rank ancestors of every unit (a node that holds genomes), and
    the genome records ``(accession, taxid, GTDB species, unit, eligible)``; *eligible* genomes are not under an uninformative NCBI node."""
    from omnitax.links import genome_key
    from omnitax.loaders import gtdb_links, load

    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    metadata = sorted(gdir.glob("*_metadata_r232.tsv.gz"))
    links = [(genome_key(a), t) for a, t, *_ in gtdb_links("232", files=metadata)]
    prov = base.provenance({"ncbi": ncbi, "gtdb": gtdb}, {"gtdb metadata (the genome links)": metadata}) | {"genome links": len(links)}
    species_of = {g.key: g.node for g in gtdb.store.rows().links}
    unin = {r.id for r in ncbi.store.nodes(list(ncbi.uninformative)).values()}
    species = sorted({species_of[a] for a, _ in links if a in species_of})
    lineage = {}  # GTDB species -> ids domain .. species
    for i in range(0, len(species), 20000):
        for sid, recs in gtdb.store.ancestors(species[i : i + 20000]).items():
            if len(recs) == 8:
                lineage[sid] = tuple(r.id for r in recs[1:])
    unit_of: dict = {}  # raw taxid -> (unit id, ancestors per rank, informal species, uninformative)
    taxids = sorted({t for a, t in links if a in species_of})
    for i in range(0, len(taxids), 20000):
        for tid, recs in ncbi.store.ancestors(taxids[i : i + 20000]).items():
            anc, informal = [0] * len(GTDB_RANKS), False
            for rec in recs:
                if (k := RIDX.get(rec.rank)) is not None:
                    anc[k] = int(rec.id)
                    informal = rec.rank == "species" and rec.attrs.get("specified_species") == 0
            unit_of[tid] = (recs[-1].id, tuple(anc), informal, any(r.id in unin for r in recs))
    genomes, dropped = [], Counter()
    unit_anc: dict = {}
    informal_units = set()
    for acc, tid in links:
        sid = species_of.get(acc)
        if sid is None or sid not in lineage:
            dropped["no gtdb species"] += 1
        elif tid not in unit_of:
            dropped["taxid unknown/deleted in NCBI"] += 1
        elif not any(unit_of[tid][1]):
            dropped["no standard-rank ancestor"] += 1
        else:
            unit, anc, informal, bad = unit_of[tid]
            unit_anc[unit] = anc
            if informal:
                informal_units.add(unit)
            genomes.append((acc, tid, sid, unit, not bad))
            dropped["uninformative" if bad else "eligible"] += 1
    log("genomes:", dict(dropped), f"{len(unit_anc)} units")
    return dict(genomes=genomes, lineage=lineage, unit_anc=unit_anc, informal=informal_units, dropped=dict(dropped), provenance=prov | {"genomes": dict(dropped)}, links=links)


class Source:
    """The votes: every unit's genomes by GTDB species, the GTDB nodes with their depth, and the clades (NCBI standard-rank nodes) as arrays."""

    def __init__(self, data: dict) -> None:
        self.lineage, self.unit_anc = data["lineage"], data["unit_anc"]
        self.gid: dict[str, int] = {}  # GTDB node id -> index
        self.gids: list[str] = []
        self.glevel: list[int] = []
        self.gprefix: list[tuple] = []  # ids from the domain down to the node
        self.gbase: list[tuple] = []  # the same without the suffixes
        self.spath: dict = {}  # species -> indexes domain .. species
        self.lbase: dict = {}
        for sid, lin in self.lineage.items():
            path = []
            for k, node in enumerate(lin):
                if node not in self.gid:
                    self.gid[node] = len(self.gids)
                    self.gids.append(node)
                    self.glevel.append(k)
                    self.gprefix.append(lin[: k + 1])
                    self.gbase.append(tuple(SUFFIX.sub("", x) for x in lin[: k + 1]))
                path.append(self.gid[node])
            self.spath[sid] = tuple(path)
            self.lbase[sid] = tuple(SUFFIX.sub("", x) for x in lin)
        self.votes: dict = defaultdict(Counter)  # unit -> GTDB species -> genomes
        for _, _, sid, unit, _ in data["genomes"]:
            self.votes[unit][sid] += 1
        self.n = {u: sum(c.values()) for u, c in self.votes.items()}
        self.gn = {}  # unit -> GTDB node -> genomes at or below it
        for u, c in self.votes.items():
            gn: Counter = Counter()
            for sid, k in c.items():
                for x in self.spath[sid]:
                    gn[x] += k
            self.gn[u] = gn
        self.members: dict = defaultdict(list)
        for u, anc in self.unit_anc.items():
            for lvl, node in enumerate(anc):
                if node:
                    self.members[lvl, node].append(u)
        self._clades: dict = {}

    def weights(self, mode: str, u) -> Counter:
        """The weight of one unit at or below each GTDB node: every genome 1, or the unit's total 1 split among its genomes."""
        return self.gn[u] if mode == "genome" else Counter({x: c / self.n[u] for x, c in self.gn[u].items()})

    def clade(self, mode: str, key) -> Clade:
        got = self._clades.get((mode, key))
        if got is None:
            below, total = Counter(), 0.0
            for u in self.members[key]:
                below.update(self.weights(mode, u))
                total += self.n[u] if mode == "genome" else 1.0
            nodes = sorted(below, key=lambda x: self.glevel[x])
            got = self._clades[mode, key] = Clade(nodes, np.array([self.glevel[x] + 1 for x in nodes], dtype=float), np.array([below[x] for x in nodes], dtype=float), total)
        return got

    def capped(self, node: int, level: int) -> int:
        """``node`` or, if it is finer than ``level``, its ancestor at ``level``."""
        return node if self.glevel[node] <= level else self.gid[self.gprefix[node][level]]


class Clade:
    def __init__(self, nodes, depth, below, total) -> None:
        self.nodes, self.depth, self.below, self.total = np.array(nodes, dtype=np.int64), depth, below, total
        self.order = np.argsort(self.nodes)  # to find a node of the lineages in ``nodes``
        self.sorted = self.nodes[self.order]

    def place(self, delta: dict, dtotal: float, thresholds) -> np.ndarray:
        """Per threshold the GTDB node (index) that is the deepest that more than the threshold of the weight has at or below it, ``ROOT`` when
        there is none (the answer is the root), ``NOTHING`` when nothing votes."""
        total = self.total + dtotal
        if total <= SMALL:
            return np.full(len(thresholds), NOTHING, dtype=np.int64)
        below = self.below
        if delta:
            below = below.copy()
            keys = np.fromiter(delta, dtype=np.int64, count=len(delta))
            below[self.order[np.searchsorted(self.sorted, keys)]] += np.fromiter(delta.values(), dtype=float, count=len(delta))
        th = np.asarray(thresholds)[:, None]
        mask = (below > SMALL) & ((below > th * total * (1 + EPSILON)) | ((th >= 1.0) & (below >= total * (1 - EPSILON))))  # a threshold of 1 is the strict LCA
        key = np.where(mask, self.depth * 1e7 + below, -1.0)  # the deeper node, then the heavier
        best = key.argmax(-1)
        found = np.take_along_axis(key, best[..., None], -1)[..., 0] >= 0
        return np.where(found, self.nodes[best], ROOT)


def delta_genome(src: Source, mode: str, unit, sid) -> tuple[dict, float]:
    """Hiding one genome of ``sid`` at ``unit``: genome weights lose one; the unit's weight is redistributed among its remaining genomes
    (or disappears with the last)."""
    path, n = src.spath[sid], src.n[unit]
    if mode == "genome":
        return {x: -1.0 for x in path}, -1.0
    if n == 1:
        return {x: -c for x, c in src.gn[unit].items()}, -1.0
    hidden = set(path)
    below = {x: (c - (x in hidden)) / (n - 1) - c / n for x, c in src.gn[unit].items()}
    return {x: v for x, v in below.items() if v}, 0.0


def delta_species(src: Source, mode: str, key) -> tuple[dict, float]:
    """Hiding every unit of the NCBI species ``key``: its weights disappear."""
    clade = src.clade(mode, key)
    return {int(x): -float(clade.below[i]) for i, x in enumerate(clade.nodes)}, -clade.total


def walk(src: Source, mode: str, levels, delta: dict, dtotal: float, thresholds=None):
    """Per ``(threshold, ladder, cap)`` the GTDB node of the first clade of ``levels`` (``(level, NCBI node)``, deepest first) that answers,
    and the level of that clade (-1: none).  A ladder (``ranks=GTDB_RANKS``) does not accept the root as an answer and goes on; a cap lifts
    an answer finer than the clade's own rank to that rank."""
    thresholds = thresholds or THRESHOLDS  # the module's list, which release_to_release.py extends with 1.0
    res = np.full((len(thresholds), 2, 2), NOTHING, dtype=np.int64)
    at = np.full(res.shape, -1)
    for lvl, node in levels:
        placed = src.clade(mode, (lvl, node)).place(delta, dtotal, thresholds)
        for ti, v in enumerate(placed):
            v = int(v)
            if v == NOTHING:
                continue
            for li in (0, 1):
                for ci in (0, 1):
                    if res[ti, li, ci] != NOTHING or (v == ROOT and li):
                        continue
                    res[ti, li, ci] = src.capped(v, lvl) if ci and v != ROOT else v
                    at[ti, li, ci] = lvl
        if (res != NOTHING).all():
            break
    return res, at


def logo_levels(src: Source, unit) -> list:
    anc = src.unit_anc[unit]
    top = max(k for k, x in enumerate(anc) if x)
    return [(k, anc[k]) for k in range(top, -1, -1) if anc[k]]


def leave_one_genome_out(src: Source, mode: str, unit, sid):
    delta, dtotal = delta_genome(src, mode, unit, sid)
    return walk(src, mode, logo_levels(src, unit), delta, dtotal)


def leave_one_species_out(src: Source, mode: str, species_node):
    """Hide the NCBI species ``species_node`` and ask for its genus, family, ... (the levels that its units have above the species)."""
    delta, dtotal = delta_species(src, mode, (6, species_node))
    anc = src.unit_anc[src.members[6, species_node][0]]
    return walk(src, mode, [(k, anc[k]) for k in range(5, -1, -1) if anc[k]], delta, dtotal)


# -- scoring ------------------------------------------------------------------


class Tally:
    """Weighted outcomes of one group of queries; truths are GTDB lineages, so an answer is correct or wrong."""

    def __init__(self) -> None:
        self.n = self.none = self.ok = self.lenient = self.root = self.yld = 0.0
        self.ph, self.judged, self.right = ([0.0] * len(GTDB_RANKS) for _ in range(3))

    def add(self, w: float, src: Source, node: int | None, sid) -> None:
        self.n += w
        if node is None or node == NOTHING:
            self.none += w
            return
        if node == ROOT:
            self.root += w
            self.ok += w
            self.lenient += w
            return
        level, pref, truth = src.glevel[node], src.gprefix[node], src.lineage[sid]
        m = 0
        while m <= level and pref[m] == truth[m]:
            m += 1
        correct = m > level
        base_pref, base_truth = src.gbase[node], src.lbase[sid]
        k = 0
        while k <= level and base_pref[k] == base_truth[k]:
            k += 1
        self.ph[level] += w
        self.ok += w * correct
        self.lenient += w * (k > level)
        self.yld += w * level * correct
        for r in range(level + 1):
            self.judged[r] += w
            self.right[r] += w * (r < m)


def summary(t: Tally) -> dict:
    n, answered = t.n, t.n - t.none
    ranked = answered - t.root
    return dict(
        n=n,
        precision=t.ok / answered if answered else 0.0,
        lenient=t.lenient / answered if answered else 0.0,
        none=t.none / n if n else 0.0,
        mean_rank=sum(i * w for i, w in enumerate(t.ph)) / ranked if ranked else 0.0,
        species=t.ph[6] / n if n else 0.0,
        genus_plus=(t.ph[5] + t.ph[6]) / n if n else 0.0,
        yield_=t.yld / n if n else 0.0,
        rank_precision=[r / j if j else 0.0 for r, j in zip(t.right, t.judged, strict=True)],
        rank_recall=[r / n if n else 0.0 for r in t.right],
        hist=[w / n if n else 0.0 for w in t.ph],
    )


class Results:
    """Tallies per (scenario, config)."""

    def __init__(self, src: Source) -> None:
        self.src = src
        self.tallies: dict = defaultdict(Tally)

    def record(self, scenarios, res: np.ndarray, mode: str, truths) -> None:
        """``res`` of a walk (per threshold, ladder, cap) for ``mode``; ``truths``: ``(GTDB species, weight)``."""
        for ti, thr in enumerate(THRESHOLDS):
            for li, ladder in enumerate(LADDERS):
                for ci, cap in enumerate(CAPS):
                    node = int(res[ti, li, ci])
                    for scenario in scenarios:
                        tally = self.tallies[scenario, (mode, thr, ladder, cap)]
                        for sid, w in truths:
                            tally.add(w, self.src, node, sid)

    def stats(self, scenario: str, config: tuple) -> dict:
        return summary(self.tallies[scenario, config])


def select_logo(data: dict, rng: random.Random, n_sample: int):
    """The queries: all eligible genomes of NCBI nodes with three or fewer eligible genomes, plus a node-balanced sample of the others (two per node per round)."""
    by_node = defaultdict(list)
    for i, (_, _, _, unit, elig) in enumerate(data["genomes"]):
        if elig:
            anc = data["unit_anc"][unit]
            top = max(k for k, x in enumerate(anc) if x)
            by_node[top, anc[top]].append(i)
    small = [i for g in by_node.values() if len(g) <= base.SMALL_SPECIES for i in g]
    big = [g for g in by_node.values() if len(g) > base.SMALL_SPECIES]
    rng.shuffle(big)
    picked: list[int] = []
    for _ in range(1 + n_sample // max(len(big), 1)):
        for g in big:
            if len(picked) >= n_sample:
                break
            picked.extend(rng.sample(g, min(2, len(g))))
    return small, picked[:n_sample]


def run(data: dict, src: Source, n_sample: int, seed: int, res: Results, limit: int | None = None) -> None:
    half = tw.halves({"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]})
    small, picked = select_logo(data, random.Random(seed), n_sample)
    for stratum, members in (("logo_small", small[:limit]), ("logo_sample", picked)):
        for i in members:
            _, _, sid, unit, _ = data["genomes"][i]
            anc = src.unit_anc[unit]
            top = max(k for k, x in enumerate(anc) if x)
            kind = "informal species" if unit in data["informal"] else GTDB_RANKS[top]
            scenarios = (stratum, "logo", f"logo:{half[src.lineage[sid][1]]}", f"logo:{kind}")
            for mode in MODES:
                res.record(scenarios, leave_one_genome_out(src, mode, unit, sid)[0], mode, [(sid, 1.0)])
    log("leave-one-genome-out done", len(small[:limit]), len(picked))
    eligible: dict = defaultdict(list)  # formal NCBI species -> its eligible genomes' GTDB species
    for _, _, sid, unit, elig in data["genomes"]:
        node = src.unit_anc[unit][6]
        if elig and node and unit not in data["informal"]:
            eligible[node].append(sid)
    for node, sids in list(eligible.items())[:limit]:
        truths = [(sid, k / len(sids)) for sid, k in Counter(sids).items()]
        scenarios = ("lso", f"lso:{half[src.lineage[sids[0]][1]]}")
        for mode in MODES:
            res.record(scenarios, leave_one_species_out(src, mode, node)[0], mode, truths)
    log("leave-one-species-out done", len(eligible))


def whole_nodes(src: Source) -> dict:
    """Nothing hidden: for every NCBI node of a standard rank that holds genomes, the rank of the answer under every configuration:
    ``{(rank of the query, config): Counter(answer rank or "root"/"none")}``."""
    out: dict = defaultdict(Counter)
    for (lvl, node), units in src.members.items():
        if lvl == 6 and all(u in src.informal_units for u in units):
            continue  # an informal species is not a species query here
        for mode in MODES:
            placed = src.clade(mode, (lvl, node)).place({}, 0.0, THRESHOLDS)
            for ti, thr in enumerate(THRESHOLDS):
                v = int(placed[ti])
                for ladder in LADDERS:
                    for cap in CAPS:
                        if v == NOTHING or (v == ROOT and ladder):
                            answer = "none"
                        elif v == ROOT:
                            answer = "root"
                        else:
                            answer = GTDB_RANKS[src.glevel[src.capped(v, lvl) if cap else v]]
                        out[GTDB_RANKS[lvl], (mode, thr, ladder, cap)][answer] += 1
    return out


# -- reports ------------------------------------------------------------------


def pick(res: Results, scenario: str, floor: float = CRITERION_FLOOR) -> tuple:
    """The criterion of the summary: among the configurations with a strict precision of at least ``floor`` the highest yield (ties: the higher threshold,
    leaf, no ladder, no cap); if there is none, the highest strict precision."""
    scored = {c: res.stats(scenario, c) for c in configs()}
    ok = [c for c, s in scored.items() if s["precision"] >= floor]
    if ok:
        return max(ok, key=lambda c: (round(scored[c]["yield_"], 6), c[1], c[0] == "leaf", not c[2], not c[3]))
    return max(scored, key=lambda c: scored[c]["precision"])


def fields(s: dict) -> list[str]:
    return [f"{100 * s['precision']:.2f}", f"{100 * s['lenient']:.2f}", f"{100 * s['none']:.2f}", f"{s['mean_rank']:.2f}", f"{100 * s['species']:.1f}", f"{100 * s['genus_plus']:.1f}", f"{s['yield_']:.2f}"]


HEADER = ["config", "strict precision %", "lenient precision %", "none %", "mean rank", "species %", "genus+ %", "yield"]


def rank_row(name: str, s: dict) -> list[str]:
    return [name, *(f"{100 * p:.1f} / {100 * r:.1f}" for p, r in zip(s["rank_precision"], s["rank_recall"], strict=True))]


def heldout(res: Results, description: str) -> tuple[str, dict]:
    """The held-out report and its verdict: the pick of the criterion on each half, judged on the other, and the decision rule of the summary."""
    md = [
        "## NCBI → GTDB: tuned on half of the phyla, judged on the other half\n\n"
        "The halves are those of `translate_weights_heldout.md` (GTDB phyla of the truths; a query belongs to the half of its truth's phylum).\n\n" + description,
        "Criterion (fixed in the summary before looking): leave-one-genome-out, among the 32 configurations with a strict precision of at least 95 % on the picking half, the highest yield "
        "(ties: higher threshold, leaf, no ladder, no cap); the fallback is `leaf t=0.9`, no ranks, no cap.",
    ]
    verdict: dict = {"picks": {}, "held": {}}
    rows = []
    for chosen_on, other in (("A", "B"), ("B", "A")):
        config = pick(res, f"logo:{chosen_on}")
        verdict["picks"][chosen_on] = config
        mine, held, fb = res.stats(f"logo:{chosen_on}", config), res.stats(f"logo:{other}", config), res.stats(f"logo:{other}", FALLBACK)
        verdict["held"][other] = (held, fb)
        rows.append([f"half {chosen_on}", label(config), *fields(mine)[:1], f"{mine['yield_']:.2f}", *fields(held)[:2], f"{held['yield_']:.2f}", f"{100 * fb['precision']:.2f}", f"{fb['yield_']:.2f}"])
    md.append("### The pick on each half, leave-one-genome-out\n\n" + table(rows, ["picked on", "picked", "pick: strict %", "pick: yield", "held out: strict %", "held out: lenient %", "held out: yield", "fallback held out: strict %", "fallback: yield"]))
    full = pick(res, "logo")
    verdict["full"] = full
    same = verdict["picks"]["A"] == verdict["picks"]["B"] == full
    gain = all(held["yield_"] - fb["yield_"] >= MIN_YIELD_GAIN and held["precision"] >= CRITERION_FLOOR for held, fb in verdict["held"].values())
    verdict["enter"] = bool(same and gain and full != FALLBACK)
    md.append(
        "### The decision rule\n\n"
        f"1. Both halves and the full set pick the same configuration: **{'yes' if same else 'no'}** (half A: `{label(verdict['picks']['A'])}`, half B: `{label(verdict['picks']['B'])}`, all: `{label(full)}`).\n"
        f"2. On each held-out half the pick has a strict precision of at least 95 % and a yield at least {MIN_YIELD_GAIN} above the fallback's: **{'yes' if gain else 'no'}**.\n"
        f"3. So the default of (ncbi, gtdb) is **{'the pick' if verdict['enter'] else 'the fallback (nothing is entered)'}**."
    )
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = []
        for half in "AB":
            for config in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), ("genome", 0.5, False, False), verdict["picks"]["A"], verdict["picks"]["B"], full]):
                rows.append([f"half {half}: {label(config)}", *fields(res.stats(f"{scenario}:{half}", config))[:7]])
        md.append(f"### {title}, by half\n\n" + table(rows, HEADER))
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = [rank_row(f"half {half}: {label(c)}", res.stats(f"{scenario}:{half}", c)) for half in "AB" for c in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), full])]
        md.append(f"### {title}, by half: strict precision / recall (%) at each rank\n\n" + table(rows, ["config", *GTDB_RANKS]))
    return "\n\n".join(md) + "\n", verdict


def report(res: Results, whole: dict, verdict: dict, info: dict, runtime: float, rss: float, outdir: Path) -> str:
    md = []
    titles = (("lso", "Leave-one-species-out (hide an NCBI species, ask for its genus, then upwards)"), ("logo", "Leave-one-genome-out (hide a genome, ask for its NCBI node, then upwards)"))
    for scenario, title in titles:
        n = res.tallies[scenario, FALLBACK].n
        rows = [[label(c), *fields(res.stats(scenario, c))] for c in configs()]
        md.append(f"### {title}\n\nn = {n:.0f}; strict precision = correct / answered, lenient = also right when only GTDB's `_A` suffixes differ.\n\n" + table(rows, HEADER))
    for scenario, title in titles:
        rows = [rank_row(label(c), res.stats(scenario, c)) for c in configs()]
        md.append(f"### {title}: strict precision / recall (%) at each rank\n\nprecision = right / (answers that reach the rank), recall = right / (all truths).\n\n" + table(rows, ["config", *GTDB_RANKS]))
    strata = ["informal species", *reversed(GTDB_RANKS)]
    rows = []
    for config in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), verdict["full"]]):
        for kind in strata:
            if res.tallies[f"logo:{kind}", config].n:
                s = res.stats(f"logo:{kind}", config)
                rows.append([label(config), kind, f"{s['n']:.0f}", *fields(s)])
    md.append("### Leave-one-genome-out by the rank of the query node\n\n`informal species`: the query node is an NCBI species with `specified_species` false.  The others are the standard rank of the node that was asked first.\n\n" + table(rows, ["config", "query node", "n", *HEADER[1:]]))
    ranks = [*reversed(GTDB_RANKS)]
    answers = ["species", "genus", "family", "order", "class", "phylum", "domain", "root", "none"]
    rows = []
    for config in dict.fromkeys([FALLBACK, ("leaf", 0.5, False, False), ("leaf", 0.8, False, False), verdict["full"]]):
        for rank in ranks:
            c = whole.get((rank, config))
            if c:
                total = sum(c.values())
                rows.append([label(config), rank, f"{total}", *(f"{100 * c[a] / total:.1f}" for a in answers)])
    md.append("### Nothing hidden: the rank of the answer for every NCBI node that holds genomes (% of the nodes of that rank)\n\nThis is what `ncbi.translate(node, gtdb)` answers for each node.\n\n" + table(rows, ["config", "query rank", "nodes", *[f"{a} %" for a in answers]]))
    rows = [[label(c), *(f"{100 * whole[('species', c)][a] / sum(whole[('species', c)].values()):.1f}" for a in answers)] for c in configs()]
    md.append("### Nothing hidden, species queries: the rank of the answer under every configuration (% of NCBI species)\n\n" + table(rows, ["config", *[f"{a} %" for a in answers]]))
    md.append(f"Runtime {runtime:.0f} s, peak RSS {rss / 1024:.0f} MB.  Queries: {info}")
    text = "\n\n".join(md) + "\n"
    (outdir / "ncbi_to_gtdb.md").write_text(text)
    with open(outdir / "ncbi_to_gtdb.csv", "w") as out:
        out.write("scenario,weight,threshold,ranks,cap,n,none,correct,lenient_correct,root,yield_sum," + ",".join(f"{f}_{r}" for f in ("pred", "judged", "right") for r in GTDB_RANKS) + "\n")
        for (scenario, config), t in sorted(res.tallies.items(), key=str):
            if ":" in scenario and scenario.split(":")[1] not in ("A", "B"):
                continue
            out.write(f"{scenario},{config[0]},{config[1]},{int(config[2])},{int(config[3])},{t.n:.4f},{t.none:.4f},{t.ok:.4f},{t.lenient:.4f},{t.root:.4f},{t.yld:.4f}," + ",".join(f"{x:.4f}" for f in (t.ph, t.judged, t.right) for x in f) + "\n")
    with open(outdir / "ncbi_to_gtdb_whole_nodes.csv", "w") as out:
        out.write("query_rank,weight,threshold,ranks,cap,nodes," + ",".join(answers) + "\n")
        for (rank, config), c in sorted(whole.items(), key=str):
            out.write(f"{rank},{config[0]},{config[1]},{int(config[2])},{int(config[3])},{sum(c.values())}," + ",".join(str(c[a]) for a in answers) + "\n")
    return text


# -- verification against omnitax -------------------------------------------


def library_kwargs(config: tuple) -> dict:
    mode, thr, ladder, cap = config
    return dict(weight=mode, threshold=thr, ranks=GTDB_RANKS if ladder else (), cap=cap, exclude=(), min_informative=False)


def verify(src: Source, data: dict, args, n: int, seed: int) -> list[str]:
    """Whole nodes (nothing hidden, ``n`` random clades of the order or finer) and leave-out queries against ``Taxonomy.translate``; the report lines."""
    from omnitax.loaders import gtdb_links, load

    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    links = list(gtdb_links("232", files=sorted(gdir.glob("*_metadata_r232.tsv.gz"))))
    source = ncbi.with_links(links)
    rng = random.Random(seed)
    defaults = source.defaults_for(gtdb)
    keys = sorted(k for k, units in src.members.items() if k[0] >= 3 and len(units) >= 2)
    checked = bad = absent = 0
    sample = rng.sample(keys, min(n, len(keys)))
    for lvl, node in sample:
        for mode in MODES:
            placed = src.clade(mode, (lvl, node)).place({}, 0.0, THRESHOLDS)
            for ti, thr in enumerate(THRESHOLDS):
                if thr not in (0.5, 0.9):
                    continue
                for ladder in LADDERS:
                    for cap in CAPS:
                        v = int(placed[ti])
                        mine = None if v == NOTHING or (v == ROOT and ladder) else "root" if v == ROOT else src.gids[src.capped(v, lvl) if cap else v]
                        ref = source.translate(str(node), gtdb, **library_kwargs((mode, thr, ladder, cap)))
                        checked += 1
                        if (ref.id if ref else None) != mine:
                            bad += 1
                            if bad <= 8:
                                log("MISMATCH", node, mode, thr, ladder, cap, "omnitax", ref, "bench", mine)
                        if ladder and not cap:  # abstention changes nothing for a GTDB target
                            checked += 1
                            other = source.translate(str(node), gtdb, **{**library_kwargs((mode, thr, ladder, cap)), "min_informative": 0.2})
                            absent += (other.id if other else None) != (ref.id if ref else None)
                # the bare call, with only the weight and the threshold, is the default of the pair
                bare = source.translate(str(node), gtdb, weight=mode, threshold=thr)
                explicit = source.translate(str(node), gtdb, weight=mode, threshold=thr, ranks=defaults.ranks or (), min_informative=defaults.min_informative, exclude=() if not defaults.exclude_uninformative else gtdb.uninformative)
                checked += 1
                if (bare.id if bare else None) != (explicit.id if explicit else None):
                    bad += 1
                    log("MISMATCH default", node, mode, thr, "bare", bare, "defaults", explicit)
    lines = [
        f"verify, whole nodes: {checked} comparisons ({len(sample)} NCBI nodes of the order or finer, both weights, thresholds 0.5 and 0.9, with and without ladder and cap, abstention 0.2 against off, and the bare call against the pair's defaults), {bad} mismatches, "
        f"{absent} differences with abstention on"
    ]
    log(lines[0])
    lines.append(verify_leave_out(src, data, gtdb, ncbi, rng, n))
    return lines


LEAVE_OUT_CONFIGS = (FALLBACK, ("leaf", 0.5, True, True), ("genome", 0.5, False, False), ("leaf", 0.8, True, False), ("genome", 0.9, False, True))
FAMILY_LIMIT = 3000  # genomes: the clade of the check is the family of the query


def verify_leave_out(src: Source, data: dict, gtdb, ncbi, rng: random.Random, n: int) -> str:  # noqa: C901
    """Hide a genome, or a species, in the library itself and compare with the benchmark's adjusted arrays.

    The links of the hidden genome(s) are left out of ``ncbi_small.with_links(...)``, a copy of NCBI (without links) with only the nodes of the families of the
    queries, so ``translate(node, gtdb)`` votes with the remaining genomes: the situation ``delta_genome`` and ``delta_species`` model.  Only
    queries whose NCBI family has at most ``FAMILY_LIMIT`` genomes and whose answer under the fallback comes from the family or finer are drawn
    (the copy reaches no higher); of the other configurations only answers from the family or finer are compared."""
    by_family: dict = defaultdict(list)  # NCBI family -> genome records
    for rec in data["genomes"]:
        fam = src.unit_anc[rec[3]][FAMILY]
        if fam:
            by_family[fam].append(rec)
    small = {f: g for f, g in by_family.items() if len(g) <= FAMILY_LIMIT}
    pool = [(fam, rec) for fam in sorted(small) for rec in small[fam] if rec[4]]
    genome_queries, species_queries = [], []
    while len(genome_queries) < n // 2 or len(species_queries) < n // 2:
        fam, rec = rng.choice(pool)
        _, _, sid, unit, _ = rec
        if len(genome_queries) < n // 2 and unit not in data["informal"]:
            levels = [lv for lv in logo_levels(src, unit) if lv[0] >= FAMILY]
            if levels and leave_one_genome_out(src, FALLBACK[0], unit, sid)[1][3, 0, 0] >= FAMILY:
                genome_queries.append((fam, rec))
        node = src.unit_anc[unit][6]
        fresh = len(species_queries) < n // 2 and node and unit not in data["informal"] and node not in {x[1] for x in species_queries}
        if fresh and leave_one_species_out(src, FALLBACK[0], node)[1][3, 0, 0] >= FAMILY:
            species_queries.append((fam, node))
    wanted = sorted({fam for fam, _ in genome_queries + species_queries})
    ncbi_small = ncbi.subset([rec[1] for fam in wanted for rec in small[fam]])
    log(f"leave-out check: {len(genome_queries)} genome and {len(species_queries)} species queries in {len(wanted)} families; copy of NCBI with {ncbi_small.stats()['nodes']} nodes")
    checked = bad = skipped = 0
    for kind, queries in (("genome", genome_queries), ("species", species_queries)):
        for fam, what in queries:
            if kind == "genome":
                _, _, sid, unit, _ = what
                hidden, levels = {what[0]}, [lv for lv in logo_levels(src, unit) if lv[0] >= FAMILY]
            else:
                members = set(src.members[6, what])
                hidden = {r[0] for r in small[fam] if r[3] in members}
                anc = src.unit_anc[src.members[6, what][0]]
                levels = [(k, anc[k]) for k in range(5, FAMILY - 1, -1) if anc[k]]
            target = ncbi_small.with_links([(r[0], r[1]) for r in small[fam] if r[0] not in hidden])
            for mode, thr, ladder, cap in LEAVE_OUT_CONFIGS:
                found, at = leave_one_genome_out(src, mode, unit, sid) if kind == "genome" else leave_one_species_out(src, mode, what)
                ti = THRESHOLDS.index(thr)
                v, level = int(found[ti, int(ladder), int(cap)]), int(at[ti, int(ladder), int(cap)])
                if level < FAMILY:
                    skipped += 1
                    continue
                ref, ref_level = None, None
                for lvl, node in levels:
                    ref = target.translate(str(node), gtdb, **library_kwargs((mode, thr, ladder, cap)))
                    if ref:
                        ref_level = lvl
                        break
                checked += 1
                mine = "root" if v == ROOT else src.gids[v]
                if (mine, level) != ((ref.id, ref_level) if ref else (None, None)):
                    bad += 1
                    if bad <= 8:
                        log("MISMATCH leave-out", kind, mode, thr, ladder, cap, "omnitax", ref, ref_level, "bench", mine, level)
    line = (
        f"verify, leave-out: {checked} comparisons ({len(genome_queries)} leave-one-genome-out and {len(species_queries)} leave-one-species-out queries, "
        f"{len(LEAVE_OUT_CONFIGS)} configurations; {skipped} not compared because the benchmark's answer came from above the family), {bad} mismatches"
    )
    log(line)
    return line


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--taxdump", required=True, help="new_taxdump.tar.gz (or directory)")
    ap.add_argument("--gtdb-dir", required=True, help="directory with GTDB r232 {ar53,bac120}_{taxonomy,metadata}_r232.tsv.gz")
    ap.add_argument("--sample", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=str(Path(__file__).parent / "results"))
    ap.add_argument("--cache", help="pickle of the prepared tables")
    ap.add_argument("--verify", type=int, default=0, help="cross-check N random nodes and N leave-out queries against Taxonomy.translate")
    ap.add_argument("--limit", type=int, help="only the first N queries of the small-node and species scenarios (a quick look; no held-out report)")
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    cache = Path(args.cache) if args.cache else None
    if cache and cache.exists():
        data = pickle.loads(cache.read_bytes())
    else:
        data = prepare(args)
        if cache:
            cache.write_bytes(pickle.dumps(data))
    src = Source(data)
    src.informal_units = data["informal"]
    log(f"{len(src.members)} clades, {len(src.votes)} units, {len(src.gids)} GTDB nodes")
    res = Results(src)
    run(data, src, args.sample, args.seed, res, args.limit)
    whole = whole_nodes(src)
    log("whole nodes done")
    info: dict = {"inputs": "results/ncbi_to_gtdb_provenance.json"}
    if args.verify:
        info["verify"] = verify(src, data, args, args.verify, args.seed)
    (outdir / "ncbi_to_gtdb_provenance.json").write_text(json.dumps(data["provenance"], indent=1) + "\n")
    half = tw.halves({"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]})
    held, verdict = heldout(res, tw.describe_halves({"genomes": [(g[2], g[3], g[4]) for g in data["genomes"]], "lineage": data["lineage"]}, half))
    if not args.limit:
        (outdir / "ncbi_to_gtdb_heldout.md").write_text(held)
    runtime, rss = time.perf_counter() - base.T0, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(report(res, whole, verdict, info, runtime, rss, outdir))
    print(held)
    log(f"runtime {runtime:.0f}s, peak RSS {rss / 1024:.0f} MB")


if __name__ == "__main__":
    main()
