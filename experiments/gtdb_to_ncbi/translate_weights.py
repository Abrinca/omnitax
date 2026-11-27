"""Leave-out benchmark: weights, thresholds and abstention for placing a GTDB clade into NCBI.

Evaluates the options of ``Taxonomy.translate`` (see experiments/gtdb_to_ncbi/summary.md):

* ``weight``: ``genome`` (every genome votes 1) or ``leaf`` (every GTDB species of the clade votes 1 in
  total, split among its genomes);
* ``threshold``: the share of the weight a node needs;
* ``min_informative`` (abstention): ``off`` (every vote counts against every node it is not below), or ``f``: votes on
  informal species are lifted to their nearest formal ancestor, the votes on the proper ancestors of a node abstain
  there, and the weight that did not abstain must be at least ``f`` of all the weight (``f`` = 0: no guard).

The data, the scenarios and the nearest-taxon walk are those of ``consensus.py`` (leave-one-genome-out:
hide a genome, predict from its species, then genus, ...; leave-one-species-out: hide a species, predict
from its genus, ...), and so is the scoring (``Judge``: the truth is lifted to its nearest formal ancestor; a prediction is
correct, consistent-but-deeper or wrong; precision and recall per rank).  Every clade is a set of numpy arrays, so hiding is an
adjustment of them and all thresholds and guards of a query are judged at once; ``--verify`` cross-checks whole
clades and a sample of leave-out queries (the hiding itself) against ``Taxonomy.translate``.

Every query also counts in the half (A or B) of the GTDB phyla that its own phylum is in, and ``translate_weights_heldout.md`` shows what a
configuration picked on one half does on the other.  ``provenance.json`` records the inputs.

    uv run --with numpy python -m experiments.gtdb_to_ncbi.translate_weights --taxdump scratch/cache/new_taxdump.tar.gz \
        --gtdb-dir scratch/cache --cache scratch/bench/prepared.pkl --verify 200
"""

from __future__ import annotations

import argparse
import json
import pickle
import random
import resource
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from experiments.consensus_rule import consensus as base  # prepare(), the scoring; imports omnitax
from experiments.consensus_rule.consensus import GTDB_RANKS, Judge, Stats, log, prepare, summary, table

THRESHOLDS = (0.5, 0.7, 0.8, 0.9)
GUARDS = (0.0, 0.05, 0.1, 0.2, 0.3, 0.5)  # min_informative values; "off" is the plain rule
MODES = ("genome", "leaf")
EPSILON = 1e-9  # omnitax.core.EPSILON
SMALL = 1e-12


class Tables:
    """Every GTDB clade ``(level, id)`` per weight mode as numpy arrays over the NCBI nodes of its votes' lineages: the weight
    of the votes at or below each node, and of the votes at its proper ancestors (the ones that abstain there).
    ``lifted``: votes on informal species are first lifted to their nearest formal ancestor."""

    def __init__(self, data: dict, judge: Judge, lifted: bool) -> None:
        self.judge, self.depth, self.lift = judge, data["depth"], data["lift"][False]
        self.lineage = data["lineage"]
        self.lifted = lifted
        self.up = up = data["lift"][True]
        tax = defaultdict(Counter)  # species -> vote node -> genomes (eligible ones only)
        for sid, node, elig in data["genomes"]:
            if elig:
                tax[sid][(up.get(node) or node) if lifted else node] += 1
        self.tax, self.n = tax, {s: sum(c.values()) for s, c in tax.items()}
        self.parent: dict[int, int] = {}
        for path, i in judge.where.values():
            if i:
                self.parent[path[i]] = path[i - 1]
        self.lft, self.rgt = self._intervals()
        self.members: dict = defaultdict(list)
        for sid in tax:
            for lvl, cid in enumerate(self.lineage[sid]):
                self.members[lvl, cid].append(sid)
        self.gn = {sid: self._below(tc) for sid, tc in tax.items()}  # species -> node -> genomes at or below it
        self._clades: dict = {}

    def _intervals(self) -> tuple[dict, dict]:
        kids = defaultdict(list)
        for n, p in self.parent.items():
            kids[p].append(n)
        lft, rgt, tick = {}, {}, 0
        for root in (n for n in self.judge.where if n not in self.parent):
            stack = [(root, iter(kids[root]))]
            lft[root] = tick = tick + 1
            while stack:
                n, it = stack[-1]
                for k in it:
                    lft[k] = tick = tick + 1
                    stack.append((k, iter(kids[k])))
                    break
                else:
                    rgt[n] = tick
                    stack.pop()
        return lft, rgt

    def _below(self, tc: Counter) -> Counter:
        gn: Counter = Counter()
        for t, c in tc.items():
            path, i = self.judge.where[t]
            for n in path[: i + 1]:
                gn[n] += c
        return gn

    def weights(self, mode: str, sid) -> tuple[Counter, Counter]:
        """``(below, own)`` weights of one species: the genomes at or below each node, and at it."""
        gn, tc, n = self.gn[sid], self.tax[sid], self.n[sid]
        if mode == "genome":
            return gn, tc
        return Counter({x: c / n for x, c in gn.items()}), Counter({x: c / n for x, c in tc.items()})

    def clade(self, mode: str, key):
        got = self._clades.get((mode, key))
        if got is None:
            below, own, total = Counter(), Counter(), 0.0
            for sid in self.members[key]:
                b, o = self.weights(mode, sid)
                below.update(b)
                own.update(o)
                total += self.n[sid] if mode == "genome" else 1.0
            nodes = sorted(below, key=lambda n: self.depth[n])
            above: dict[int, float] = {}
            for n in nodes:  # the weight at the proper ancestors, from the parent's
                p = self.parent.get(n)
                above[n] = above[p] + own.get(p, 0.0) if p in above else 0.0
            got = self._clades[mode, key] = Clade(
                {n: i for i, n in enumerate(nodes)},
                np.array([self.depth[n] for n in nodes], dtype=float),
                np.array([below[n] for n in nodes]),
                np.array([above[n] for n in nodes]),
                np.array([self.lft[n] for n in nodes]),
                np.array([self.rgt[n] for n in nodes]),
                np.array([self.lift.get(n, 0) for n in nodes]),
                total,
            )
        return got


class Clade:
    def __init__(self, idx, depth, below, above, lft, rgt, std, total) -> None:
        self.idx, self.depth, self.below, self.above, self.lft, self.rgt, self.std, self.total = idx, depth, below, above, lft, rgt, std, total

    def place(self, tables: Tables, delta: dict, own: dict, dtotal: float, thresholds, guards, abstain: bool) -> np.ndarray:
        """The standard-rank node (0: none) of every ``(threshold, guard)``: the deepest node that more than the threshold of the
        weight that does not abstain there has at or below it, and at least ``guard`` of all the weight does not abstain."""
        total = self.total + dtotal
        out = np.zeros((len(thresholds), len(guards)), dtype=np.int64)
        if total <= SMALL:
            return out
        below, above = self.below, self.above
        if delta:
            below = below.copy()
            for n, v in delta.items():
                below[self.idx[n]] += v
        if abstain and own:  # the hidden votes at h no longer abstain at the nodes under h
            above = above.copy()
            for h, v in own.items():
                i = self.idx[h]
                above[(self.lft > self.lft[i]) & (self.lft <= self.rgt[i])] += v
        informative = total - above if abstain else np.full_like(below, total)
        th, g = np.asarray(thresholds)[:, None, None], np.asarray(guards)[None, :, None]
        mask = (below > SMALL) & (below > th * informative * (1 + EPSILON)) & (informative >= g * total * (1 - EPSILON))
        key = np.where(mask, self.depth * 1e7 + below, -1.0)  # the deeper node, then the heavier
        best = key.argmax(-1)
        found = np.take_along_axis(key, best[..., None], -1)[..., 0] >= 0
        return np.where(found, self.std[best], 0)


def delta_species(t: Tables, mode: str, sid) -> tuple[dict, dict, float]:
    """Hiding a whole species: its weights disappear."""
    below, own = t.weights(mode, sid)
    return {x: -c for x, c in below.items()}, {x: -c for x, c in own.items()}, -(float(t.n[sid]) if mode == "genome" else 1.0)


def delta_genome(t: Tables, mode: str, sid, node) -> tuple[dict, dict, float]:
    """Hiding one genome (a vote at ``node``): genome weights lose one; the species' leaf weight is redistributed among its
    remaining genomes (or disappears with the last)."""
    path, i = t.judge.where[node]
    hidden, n = set(path[: i + 1]), t.n[sid]
    if mode == "genome":
        return {x: -1.0 for x in hidden}, {node: -1.0}, -1.0
    if n == 1:
        return delta_species(t, mode, sid)
    gn, tc = t.gn[sid], t.tax[sid]
    below = {x: (c - (x in hidden)) / (n - 1) - c / n for x, c in gn.items()}
    own = {x: (c - (x == node)) / (n - 1) - c / n for x, c in tc.items()}
    return {x: v for x, v in below.items() if v}, {x: v for x, v in own.items() if v}, 0.0


def walk(t: Tables, mode: str, start: int, sid, delta, own, dtotal, thresholds, guards, abstain: bool):
    """Per ``(threshold, guard)`` the standard node of the first clade, from level ``start`` upwards, that predicts, and the level of that clade (-1: none)."""
    out = np.zeros((len(thresholds), len(guards)), dtype=np.int64)
    at = np.full(out.shape, -1)
    for lvl in range(start, -1, -1):
        found = t.clade(mode, (lvl, t.lineage[sid][lvl])).place(t, delta, own, dtotal, thresholds, guards, abstain)
        take = (out == 0) & (found > 0)
        out[take] = found[take]
        at[take] = lvl
        if out.all():
            break
    return out, at


def leave_one_genome_out(t: Tables, mode: str, sid, node: int, thresholds, guards):
    """The walk for the genome at ``node`` of species ``sid`` hidden: its species minus the genome, then upwards (the votes are those of ``t``)."""
    delta, own, dtotal = delta_genome(t, mode, sid, (t.up.get(node) or node) if t.lifted else node)
    return walk(t, mode, 6, sid, delta, own, dtotal, thresholds, guards, t.lifted)


def leave_one_species_out(t: Tables, mode: str, sid, thresholds, guards):
    """The walk for species ``sid`` hidden: its genus minus the species, then upwards."""
    delta, own, dtotal = delta_species(t, mode, sid)
    return walk(t, mode, 5, sid, delta, own, dtotal, thresholds, guards, t.lifted)


class Results:
    """Outcome ids of the predictions per (scenario, config), and the truths' ranks per scenario."""

    def __init__(self, judge: Judge) -> None:
        self.judge = judge
        self.truths: dict = defaultdict(Counter)
        self.outcomes: dict = defaultdict(Counter)

    def truth(self, scenarios, truths) -> None:
        for scenario in scenarios:
            for node, w in truths:
                self.truths[scenario][self.judge.ridx[self.judge.lifted(node)]] += w

    def add(self, scenarios, config, pred: int, truths) -> None:
        if pred:
            for scenario in scenarios:
                counter = self.outcomes[scenario, config]
                for node, w in truths:
                    counter[self.judge.oid(pred, node)] += w


def select_logo(genomes, rng: random.Random, n_sample: int):
    """The queries of consensus.py: all genomes of small species, plus a species-balanced sample."""
    by_species = defaultdict(list)
    for i, (sid, _, elig) in enumerate(genomes):
        if elig:
            by_species[sid].append(i)
    small = [i for g in by_species.values() if len(g) <= base.SMALL_SPECIES for i in g]
    big = [g for g in by_species.values() if len(g) > base.SMALL_SPECIES]
    rng.shuffle(big)
    picked: list[int] = []
    for _ in range(1 + n_sample // max(len(big), 1)):
        for g in big:
            if len(picked) >= n_sample:
                break
            picked.extend(rng.sample(g, min(2, len(g))))
    return small, picked[:n_sample]


def halves(data: dict) -> dict:
    """GTDB phylum -> ``"A"`` or ``"B"``: the phyla by number of eligible genomes, largest first, each to the half that has fewer so far
    (deterministic, and the two halves are of about the same size, each with some of the large phyla)."""
    count: Counter = Counter()
    for sid, _, elig in data["genomes"]:
        if elig:
            count[data["lineage"][sid][1]] += 1
    size, half = {"A": 0, "B": 0}, {}
    for phylum, n in sorted(count.items(), key=lambda item: (-item[1], item[0])):
        pick = min(size, key=lambda h: (size[h], h))
        half[phylum] = pick
        size[pick] += n
    return half


def describe_halves(data: dict, half: dict) -> str:
    """One line per half: phyla, species, genomes and the largest phyla."""
    lines = []
    for h in "AB":
        phyla = [p for p, x in half.items() if x == h]
        genomes: Counter = Counter()
        species = set()
        for sid, _, elig in data["genomes"]:
            if elig and half[data["lineage"][sid][1]] == h:
                genomes[data["lineage"][sid][1]] += 1
                species.add(sid)
        top = ", ".join(f"{p} ({n:,})" for p, n in genomes.most_common(4))
        lines.append(f"- half {h}: {len(phyla)} phyla, {len(species):,} species, {sum(genomes.values()):,} genomes; largest: {top}")
    return "\n".join(lines)


def capped(judge: Judge, found: np.ndarray, at: np.ndarray) -> np.ndarray:
    """``cap=True`` as in the library: an answer finer than the GTDB clade that gave it (``at``, a level of ``GTDB_RANKS``) is lifted to its deepest
    ancestor of a rank of ``GTDB_RANKS`` that is no finer than the clade.  Ranks that are not in ``GTDB_RANKS`` (a kingdom, in the kingdom ladder) are not on the
    cap's ladder."""
    on_ladder = [GTDB_RANKS.index(r) if r in GTDB_RANKS else None for r in base.LEVELS]
    out = found.copy()
    for ti, gi in np.argwhere(found > 0):
        node, level = int(found[ti, gi]), int(at[ti, gi])
        ancestors = judge.ranks(node)  # per rank of the benchmark's ladder, 0: none
        ladder = [(on_ladder[j], x) for j, x in enumerate(ancestors) if x and on_ladder[j] is not None]  # coarse to fine
        if ladder and ladder[-1][0] > level:
            out[ti, gi] = next((x for k, x in reversed(ladder) if k <= level), node)
    return out


def run(data: dict, judge: Judge, n_sample: int, seed: int, abstain: bool, res: Results, limit: int | None = None):
    """One pass: plain votes (``abstain`` False, one guard: off) or lifted votes with abstention (every guard).  Every query is also
    counted in the scenario of the half (``logo:A``, ``lso:B``, ...) that its GTDB phylum belongs to (see :func:`halves`)."""
    t = Tables(data, judge, lifted=abstain)
    first = not res.truths  # the truths are the same in every pass: record them once
    guards = GUARDS if abstain else (-1.0,)
    half = halves(data)
    log(f"tables ({'abstention' if abstain else 'plain'}): {len(t.tax)} species, {sum(t.n.values())} eligible genomes")
    small, picked = select_logo(data["genomes"], random.Random(seed), n_sample)
    small = small[:limit]

    def record(scenarios, mode, walked, truths) -> None:
        found, at = walked
        for cap in (False, True):
            hit = capped(judge, found, at) if cap else found
            for ti, thr in enumerate(THRESHOLDS):
                for gi, g in enumerate(guards):
                    res.add(scenarios, (mode, thr, g if abstain else None, *((True,) if cap else ())), int(hit[ti, gi]), truths)

    for stratum, members in (("logo_small", small), ("logo_sample", picked)):
        for i in members:  # leave-one-genome-out: the species minus the genome, then upwards
            sid, node, _ = data["genomes"][i]
            scenarios = (stratum, "logo", f"logo:{half[t.lineage[sid][1]]}")
            if first:
                res.truth(scenarios, [(node, 1.0)])
            for mode in MODES:
                record(scenarios, mode, leave_one_genome_out(t, mode, sid, node, THRESHOLDS, guards), [(node, 1.0)])
    log("leave-one-genome-out done", len(small), len(picked))
    truths: dict = defaultdict(Counter)
    for sid, node, elig in data["genomes"]:
        if elig:
            truths[sid][node] += 1
    for sid, tr in list(truths.items())[:limit]:  # leave-one-species-out: the genus minus the species, then upwards
        n = sum(tr.values())
        queries = [(node, k / n) for node, k in tr.items()]
        scenarios = ("lso", f"lso:{half[t.lineage[sid][1]]}")
        if first:
            res.truth(scenarios, queries)
        for mode in MODES:
            record(scenarios, mode, leave_one_species_out(t, mode, sid, THRESHOLDS, guards), queries)
    log("leave-one-species-out done", len(truths))
    return t


# -- reports ------------------------------------------------------------------


def configs(caps=(False,)) -> list[tuple]:
    """``(weight, threshold, guard)``, and a fourth element ``True`` for the configurations with ``cap=True`` (``caps=(False, True)``)."""
    return [(mode, thr, g, *((True,) if cap else ())) for cap in caps for g in (None, *GUARDS) for thr in THRESHOLDS for mode in MODES]


ALL = (False, True)


def label(config: tuple) -> str:
    mode, thr, g, *cap = config
    return f"{mode} t={thr} " + ("off" if g is None else f"f={g}") + (" cap" if cap else "")


def stats(res: Results, judge: Judge, scenario: str, config: tuple) -> Stats:
    return Stats.from_outcomes(judge, res.truths[scenario], res.outcomes[scenario, config])


HALF_SCENARIOS = ("lso:A", "lso:B", "logo:A", "logo:B")
DEFAULT = ("leaf", 0.9, 0.3, True)  # the library's default for GTDB -> NCBI since the owner's decision: guard 0.3 and cap
PREVIOUS = ("leaf", 0.9, 0.2)  # the default before that: guard 0.2, no cap
PLAIN = ("leaf", 0.9, None)  # the same without abstention
OLD = ("genome", 0.5, None)  # one vote per genome, threshold 0.5, no abstention
#: How a configuration is picked on one half of the phyla: the highest yield among those that keep a floor on the share of predictions that are not wrong ("precision"), or correct ("strict").
CRITERIA = (("precision >= 95 %", "precision", 0.95), ("strict precision >= 80 %", "strict", 0.80))


GUARD_GRID = (None, 0.0, 0.05, 0.1, 0.2, 0.3, 0.5)  # off (plain voting), then the guards
GUARD_FLOOR = 0.80  # strict precision, leave-one-species-out (summary.md: "How the guard of GTDB -> NCBI is decided")


def guard_decision(res: Results, judge: Judge) -> tuple[str, dict]:
    """The guard at threshold 0.9 and leaf weights: on each half and on the full set the guard with the highest yield among those whose strict
    precision leaving a species out is at least ``GUARD_FLOOR``; it replaces the current default only if the three picks are the same.  Returns the
    markdown and ``{"picks": {"A": g, "B": g, "all": g}, "consistent": bool}``."""
    name = lambda g: "off" if g is None else f"{g:g}"  # noqa: E731
    picks, md = {}, ["## The guard of GTDB \u2192 NCBI (min_informative), threshold 0.9, leaf weights"]
    md.append(f"Criterion (fixed in the summary before looking): leaving a species out, keep the guards with a strict precision of at least {100 * GUARD_FLOOR:.0f} %, take the highest yield.  The guard replaces {PREVIOUS[2]} only if both halves and the full set pick the same value.")
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = []
        for g in GUARD_GRID:
            cells = []
            for part in ("A", "B", ""):
                s = summary(stats(res, judge, f"{scenario}:{part}" if part else scenario, ("leaf", 0.9, g)))
                cells += [f"{100 * s['strict']:.2f}", f"{100 * s['precision']:.2f}", f"{s['yield_']:.2f}"]
            rows.append([name(g), *cells])
        md.append(f"### {title}\n\n" + table(rows, ["guard", "A: strict %", "A: precision %", "A: yield", "B: strict %", "B: precision %", "B: yield", "all: strict %", "all: precision %", "all: yield"]))
    for part, scenario in (("A", "lso:A"), ("B", "lso:B"), ("all", "lso")):
        scored = {g: summary(stats(res, judge, scenario, ("leaf", 0.9, g))) for g in GUARD_GRID}
        ok = [g for g, s in scored.items() if s["strict"] >= GUARD_FLOOR]
        picks[part] = max(ok, key=lambda g: (round(scored[g]["yield_"], 6), name(g))) if ok else "none"
    consistent = picks["A"] == picks["B"] == picks["all"] and picks["all"] != "none"
    md.append(
        "### The picks\n\n"
        + table([[part, name(g) if g != "none" else g] for part, g in picks.items()], ["picked on", "guard"])
        + f"\n\nSame value on both halves and the full set: **{'yes' if consistent else 'no'}**; the rule {'leaves the guard at ' + str(PREVIOUS[2]) if not consistent or picks['all'] == PREVIOUS[2] else 'replaces the guard ' + str(PREVIOUS[2]) + ' by ' + name(picks['all'])}.  The library's default is now 0.3 with `cap`, by the owner's decision (summary.md, \"The guard, decided\")."
    )
    return "\n\n".join(md) + "\n", {"picks": picks, "consistent": consistent}


def cap_report(res: Results, judge: Judge) -> str:
    """``cap=True`` against none, for a few configurations."""
    rows = []
    for scenario, title in (("lso", "leaving a species out"), ("logo", "leaving a genome out")):
        for config in (OLD, PLAIN, PREVIOUS, ("leaf", 0.9, 0.3), ("leaf", 0.8, 0.2), ("genome", 0.9, 0.2)):
            for cap in (False, True):
                c = (*config, True) if cap else config
                s = summary(stats(res, judge, scenario, c))
                rows.append([title, label(c), f"{100 * s['precision']:.2f}", f"{100 * s['strict']:.2f}", f"{100 * s['deeper']:.2f}", f"{s['mean_rank']:.2f}", f"{100 * s['species']:.1f}", f"{s['yield_']:.2f}", f"{100 * s['correct_genus_plus']:.1f}"])
    return "## `cap=True` against none\n\n`cap` lifts an answer finer than the GTDB clade that was asked (a genus, a family, ...) to that rank.\n\n" + table(rows, ["scenario", "config", "precision %", "strict %", "deeper %", "mean rank", "species %", "yield", "correct genus+ %"]) + "\n"


def heldout(res: Results, judge: Judge, description: str) -> str:
    """The configurations tuned on one half of the phyla and judged on the other (and the other way round), as a markdown report.  The
    selection is by the leave-one-species-out scenario (a novel genome); the tables show leave-one-species-out and leave-one-genome-out
    on each half for the old rule, plain voting and the default, and the pick of every criterion on each half."""
    fields = lambda s: [f"{100 * s['precision']:.2f}", f"{100 * s['strict']:.2f}", f"{100 * s['deeper']:.2f}", f"{s['yield_']:.2f}"]  # noqa: E731
    short = lambda s: [f"{100 * s['precision']:.2f}", f"{100 * s['strict']:.2f}", f"{s['yield_']:.2f}"]  # noqa: E731
    head = ["precision %", "strict %", "deeper %", "yield"]
    md = [
        "## Held-out check: tuned on half of the phyla, judged on the other half\n\n"
        "The GTDB phyla are split in two halves of about the same size (largest phylum to the smaller half, in turn; no randomness).  A query belongs to the half of its own phylum.\n"
        "A clade of the walk may still contain genomes of both halves (at the domain, always), as in the other tables: what is held out is the *choice of the configuration*, which only sees the queries of one half.\n\n" + description
    ]
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = []
        for half in "AB":
            for config in (OLD, PLAIN, PREVIOUS, DEFAULT):
                rows.append([f"half {half}", label(config), *fields(summary(stats(res, judge, f"{scenario}:{half}", config)))])
        md.append(f"### {title}, by half\n\n" + table(rows, ["half", "config", *head]))
    for scenario, title in (("lso", "Leave-one-species-out"), ("logo", "Leave-one-genome-out")):
        rows = []
        for half in "AB":
            for config in (PLAIN, PREVIOUS, DEFAULT):
                rows.append(base.rank_row(f"half {half}: {label(config)}", stats(res, judge, f"{scenario}:{half}", config)))
        md.append(f"### {title}, by half: precision / recall (%) at each rank\n\n" + table(rows, ["config", *base.LEVELS]))
    rows = []
    for name, key, floor in CRITERIA:
        for chosen_on, other in (("A", "B"), ("B", "A")):
            scored = {c: summary(stats(res, judge, f"lso:{chosen_on}", c)) for c in configs()}
            feasible = [c for c, s in scored.items() if s[key] >= floor]
            pick = max(feasible, key=lambda c: (round(scored[c]["yield_"], 6), label(c))) if feasible else None
            if pick is None:
                rows.append([name, f"half {chosen_on}", "(none reaches it)", *[""] * 9])
                continue
            held, held_default = summary(stats(res, judge, f"lso:{other}", pick)), summary(stats(res, judge, f"lso:{other}", DEFAULT))
            rows.append([name, f"half {chosen_on}", label(pick), *short(scored[pick]), *short(held), *short(held_default)])
    md.append(
        "### The pick of each criterion, leave-one-species-out\n\n"
        "The configuration with the highest yield among the 48 that keep the floor on the picking half; its numbers there, then on the held-out half (the other one), then those of the default on the held-out half.\n\n"
        + table(rows, ["criterion", "picked on", "picked", "pick: precision %", "pick: strict %", "pick: yield", "held out: precision %", "held out: strict %", "held out: yield", "default, held out: precision %", "default: strict %", "default: yield"])
    )
    guard_md, _ = guard_decision(res, judge)
    return "\n\n".join(md) + "\n\n" + guard_md + "\n" + cap_report(res, judge)


def report(res: Results, judge: Judge, info: dict, runtime: float, rss: float, outdir: Path) -> str:
    md = []
    titles = (("lso", "Leave-one-species-out (source = the GTDB genus minus the hidden species)"), ("logo", "Leave-one-genome-out"), ("logo_sample", "Leave-one-genome-out, species-balanced sample"), ("logo_small", "Leave-one-genome-out, small species"))
    header = ["config", "precision %", "strict %", "deeper %", "none %", "mean rank", "species %", "genus+ %", "yield", "correct genus+ %"]
    for scenario, title in titles:
        rows = []
        for config in configs(ALL):
            s = summary(stats(res, judge, scenario, config))
            rows.append([label(config), f"{100 * s['precision']:.2f}", f"{100 * s['strict']:.2f}", f"{100 * s['deeper']:.2f}", f"{100 * s['none']:.2f}", f"{s['mean_rank']:.2f}", f"{100 * s['species']:.1f}", f"{100 * s['genus_plus']:.1f}", f"{s['yield_']:.2f}", f"{100 * s['correct_genus_plus']:.1f}"])
        md.append(f"### {title}\n\nn = {sum(res.truths[scenario].values()):.0f}; precision = not wrong (correct + deeper) / predicted.\n\n" + table(rows, header))
    for scenario, title in titles[:2]:
        rows = [base.rank_row(label(c), stats(res, judge, scenario, c)) for c in configs(ALL)]
        md.append(f"### {title}: precision / recall (%) at each rank\n\nprecision = right / (predictions that reach the rank, truth has it); recall = right / (truths that have the rank).\n\n" + table(rows, ["config", *base.LEVELS]))
    md.append(f"Runtime {runtime:.0f} s, peak RSS {rss / 1024:.0f} MB.  Queries: {info}")
    text = "\n\n".join(md) + "\n"
    (outdir / "translate_weights.md").write_text(text)
    with open(outdir / "translate_weights.csv", "w") as out:
        out.write("scenario,weight,threshold,min_informative,cap,n,correct,deeper,wrong,none," + ",".join(f"{f}_{r}" for f in ("pred", "elig", "judged", "right") for r in base.LEVELS) + "\n")
        for scenario in [t for t, _ in titles] + list(HALF_SCENARIOS):
            for config in configs(ALL):
                c = stats(res, judge, scenario, config)
                out.write(f"{scenario},{config[0]},{config[1]},{'off' if config[2] is None else config[2]},{int(len(config) > 3)},{c.n:.4f},{c.ok:.4f},{c.deeper:.4f},{c.wrong:.4f},{c.none:.4f}," + ",".join(f"{x:.4f}" for f in (c.ph, c.elig, c.judged, c.right) for x in f) + "\n")
    return text


def verify(tables: dict, data: dict, args, n: int, seed: int) -> list[str]:
    """Two checks of the benchmark's array code against ``Taxonomy.translate`` of omnitax; returns the report lines.

    1. Whole clades (nothing hidden): ``n`` random clades.  The library is asked for the same rule by options (``min_informative=False``
       or the guard, ``ranks=``/``exclude=`` given in full) and, for the default configuration, with nothing but the weight and threshold
       (``translate(clade, ncbi, weight=..., threshold=...)``: the bare call must be the measured configuration).
    2. Leave-out queries (the adjustments of ``delta_genome`` and ``delta_species``, and the walk): about ``n`` random queries, half
       leave-one-genome-out and half leave-one-species-out, in :func:`verify_leave_out`."""
    from omnitax.loaders import gtdb_links, load

    gdir = Path(args.gtdb_dir)
    ncbi = load("ncbi", "current", files=[args.taxdump])
    gtdb = load("gtdb", "232", files=sorted(gdir.glob("*_taxonomy_r232.tsv.gz")))
    links = list(gtdb_links("232", files=sorted(gdir.glob("*_metadata_r232.tsv.gz"))))
    target = ncbi.with_links(links)
    rng = random.Random(seed)
    plain = tables[False]
    clades = sorted(k for k in plain.members if k[0] >= 3 and sum(plain.n[s] for s in plain.members[k]) >= 2)
    checked = bad = 0
    for lvl, cid in rng.sample(clades, min(n, len(clades))):
        for mode in MODES:
            for abstain, guards in ((False, (None,)), (True, (0.0, 0.2, 0.3))):
                for thr in (0.5, 0.9):
                    for g in guards:
                        t = tables[abstain]
                        mine = int(t.clade(mode, (lvl, cid)).place(t, {}, {}, 0.0, [thr], [g if g is not None else -1.0], abstain)[0, 0])
                        for cap in (False, True):
                            hit = int(capped(t.judge, np.array([[mine]]), np.array([[lvl]]))[0, 0]) if cap else mine
                            ref = gtdb.translate(cid, target, weight=mode, threshold=thr, min_informative=False if g is None else g, ranks=base.LEVELS, exclude=ncbi.uninformative, cap=cap)
                            if abstain and g == 0.3 and cap:  # the library default is this configuration
                                default = gtdb.translate(cid, target, weight=mode, threshold=thr, **({} if base.LEVELS == GTDB_RANKS else {"ranks": base.LEVELS}))  # nothing else given: the pair's defaults
                                checked += 1
                                if (default.id if default else None) != (ref.id if ref else None):
                                    bad += 1
                                    log("MISMATCH default", cid, mode, thr, "omnitax default", default, "min_informative=0.3, cap", ref)
                            checked += 1
                            if (str(hit) if hit else None) != (ref.id if ref else None):
                                bad += 1
                                if bad <= 8:
                                    log("MISMATCH", cid, mode, thr, g, cap, "omnitax", ref, "bench", hit)
    lines = [f"verify, whole clades: {checked} comparisons ({min(n, len(clades))} clades, both weights, thresholds 0.5 and 0.9, off and guards 0, 0.2 and 0.3, with and without cap, plus the bare default call), {bad} mismatches"]
    log(lines[0])
    lines.append(verify_leave_out(tables, data, gtdb, ncbi, links, rng, n))
    return lines


#: The configurations of the leave-out check: (weight, threshold, guard; None: abstention off).
LEAVE_OUT_CONFIGS = (DEFAULT, PREVIOUS, ("genome", 0.5, None), ("leaf", 0.8, 0.2), ("leaf", 0.9, None), ("genome", 0.9, 0.0), ("leaf", 0.9, 0.2, True), ("genome", 0.8, None, True))
FAMILY_LIMIT = 3000  # genomes: the clade of the check is the family of the query, so only queries whose family is of this size or smaller are checked


def verify_leave_out(tables: dict, data: dict, gtdb, ncbi, links: list, rng: random.Random, n: int) -> str:  # noqa: C901
    """Hide a genome, or a species, in the library itself and compare with the benchmark's adjusted arrays.

    The library has no "hide": the links of the hidden genome(s) are left out of ``ncbi_small.with_links(...)``, a small copy of NCBI
    (the nodes of the genomes of the queries' families and their ancestors), so ``gtdb.translate(clade, that)`` votes with the remaining
    genomes, exactly the situation that ``delta_genome``/``delta_species`` and ``place(..., delta, own, dtotal)`` model.  The walk is that
    of the benchmark (genome: species, genus, family; species: genus, family), asked of the library with its defaults for the pair apart from the weight,
    the threshold and ``min_informative``.  Only queries whose answer under the default configuration comes from the family or finer are drawn
    (the family is as high as the small copy reaches), among the genomes of families of at most ``FAMILY_LIMIT`` genomes; of the other
    configurations only the answers from the family or finer are compared, the rest are counted as skipped."""
    from omnitax.links import genome_key

    species_of = {g.key: g.node for g in gtdb.store.rows().links}  # genome key -> GTDB species
    unin = {r.id for r in ncbi.store.nodes(list(ncbi.uninformative)).values()}
    plain = tables[False]
    by_family: dict = defaultdict(list)  # GTDB family -> links (accession, taxid) of its genomes
    for link in links:
        sid = species_of.get(genome_key(link.key))
        if sid in data["lineage"]:
            by_family[data["lineage"][sid][4]].append(link)
    small = {f: ls for f, ls in by_family.items() if len(ls) <= FAMILY_LIMIT}
    # the queries: random genomes (leave-one-genome-out) and random species (leave-one-species-out) of those families
    genome_queries, species_queries = [], []
    pool = [(fam, link) for fam in sorted(small) for link in small[fam]]  # a random genome of those families (so a family weighs its genomes)
    while len(genome_queries) < n // 2 or len(species_queries) < n // 2:
        fam, link = rng.choice(pool)
        sid = species_of[genome_key(link.key)]
        taxon = ncbi.get(link.node)
        chain = taxon.lineage() if taxon else []
        node = next((int(t.id) for t in reversed(chain) if t.rank in base.LEVELS), 0)
        if not node or any(t.id in unin for t in chain) or sid not in plain.tax:
            continue
        guard = [DEFAULT[2]]
        if len(genome_queries) < n // 2 and leave_one_genome_out(tables[True], DEFAULT[0], sid, node, [DEFAULT[1]], guard)[1][0, 0] >= 4:
            genome_queries.append((fam, sid, node, link))
        if len(species_queries) < n // 2 and (fam, sid) not in {(f, s) for f, s, *_ in species_queries} and leave_one_species_out(tables[True], DEFAULT[0], sid, [DEFAULT[1]], guard)[1][0, 0] >= 4:
            species_queries.append((fam, sid, None, None))
    wanted = sorted({fam for fam, *_ in genome_queries + species_queries})
    ncbi_small = ncbi.subset([link.node for fam in wanted for link in small[fam]])
    log(f"leave-out check: {len(genome_queries)} genome and {len(species_queries)} species queries in {len(wanted)} families; copy of NCBI with {ncbi_small.stats()['nodes']} nodes")
    checked = bad = skipped = 0
    for kind, queries in (("genome", genome_queries), ("species", species_queries)):
        for fam, sid, node, link in queries:
            hidden = {link.key} if kind == "genome" else {lk.key for lk in small[fam] if species_of[genome_key(lk.key)] == sid}
            target = ncbi_small.with_links([lk for lk in small[fam] if lk.key not in hidden])
            for mode, thr, g, *cap in LEAVE_OUT_CONFIGS:
                abstain = g is not None
                t, guards = tables[abstain], [g if g is not None else -1.0]
                found, at = leave_one_genome_out(t, mode, sid, node, [thr], guards) if kind == "genome" else leave_one_species_out(t, mode, sid, [thr], guards)
                if cap:
                    found = capped(t.judge, found, at)
                mine, level = int(found[0, 0]), int(at[0, 0])
                if level < 4:  # nothing found at the family or finer (the copy holds no more than the family)
                    skipped += 1
                    continue
                ref = None
                for lvl in range(6 if kind == "genome" else 5, 3, -1):  # the walk, in the library
                    ref = gtdb.translate(data["lineage"][sid][lvl], target, weight=mode, threshold=thr, min_informative=False if g is None else g, ranks=base.LEVELS, cap=bool(cap))
                    if ref:
                        break
                if (mode, thr, g, cap) == ("leaf", 0.9, 0.3, [True]):  # the library default: nothing but the clade and the target given
                    bare = None
                    for lvl in range(6 if kind == "genome" else 5, 3, -1):
                        bare = gtdb.translate(data["lineage"][sid][lvl], target, **({} if base.LEVELS == GTDB_RANKS else {"ranks": base.LEVELS}))
                        if bare:
                            break
                    checked += 1
                    if (bare.id if bare else None) != (ref.id if ref else None):
                        bad += 1
                        log("MISMATCH bare default in the leave-out", kind, sid, "omnitax", bare, "explicit", ref)
                checked += 1
                if (str(mine), level) != ((ref.id, lvl) if ref else (None, None)):
                    bad += 1
                    if bad <= 8:
                        log("MISMATCH leave-out", kind, sid, mode, thr, g, "omnitax", ref, "bench", mine, "at level", level)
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
    ap.add_argument("--cache", help="pickle of the prepared tables (shared with consensus.py)")
    ap.add_argument("--verify", type=int, default=0, help="cross-check N random clades against Taxonomy.translate")
    ap.add_argument("--limit", type=int, help="only the first N queries of the small-species and species scenarios (a quick look)")
    ap.add_argument("--only", choices=("plain", "abstention"), help="run one pass only (for a quick look)")
    ap.add_argument("--ladder", choices=("gtdb", "kingdom"), default="gtdb", help="the ranks that answers and truths are lifted to: GTDB's seven, or with NCBI's kingdom between domain and phylum (use another --cache and --out)")
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    if args.ladder == "kingdom":
        base.set_ladder(("domain", "kingdom", *GTDB_RANKS[1:]))
    cache = Path(args.cache) if args.cache else None
    if cache and cache.exists():
        data = pickle.loads(cache.read_bytes())
    else:
        data = prepare(args)
        if cache:
            cache.write_bytes(pickle.dumps({k: v for k, v in data.items() if k != "ncbi"}))
    judge = Judge(data)
    res = Results(judge)
    tables = {}
    for abstain in (False, True):
        if args.only and (args.only == "abstention") != abstain:
            continue
        tables[abstain] = run(data, judge, args.sample, args.seed, abstain, res, args.limit)
        if not args.verify:
            tables[abstain] = None  # free the memory
    info = dict(species=len(tables[False].tax) if tables.get(False) else None, inputs="results/provenance.json")
    if args.verify:
        info["verify"] = verify(tables, data, args, args.verify, args.seed)
    if "provenance" in data:
        (outdir / "provenance.json").write_text(json.dumps(data["provenance"], indent=1) + "\n")
    if not args.only and not args.limit:  # the halves need both passes and every query
        (outdir / "translate_weights_heldout.md").write_text(heldout(res, judge, describe_halves(data, halves(data))))
    runtime, rss = time.perf_counter() - base.T0, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(report(res, judge, info, runtime, rss, outdir))
    log(f"runtime {runtime:.0f}s, peak RSS {rss / 1024:.0f} MB")


if __name__ == "__main__":
    main()
