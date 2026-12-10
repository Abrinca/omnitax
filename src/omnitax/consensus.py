"""The consensus of weighted votes on nodes: who votes, which node wins, how sure it is.

Pure functions over lineages (lists of ``Rec``, root first) and ids; they know no store.  :meth:`omnitax.core.Taxonomy.consensus` and
:meth:`~omnitax.core.Taxonomy.translate` fetch the lineages and call these.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple

from .store import GTDB_RANKS, Rec

if TYPE_CHECKING:
    from .core import Taxon

#: Relative slack of weight comparisons, so that sums of fractional weights (1/3 + 1/3 + 1/3) do not
#: turn an exact tie into a coin toss.
EPSILON = 1e-9


class Defaults(NamedTuple):
    """The rule of a conversion when the caller says nothing: the ``threshold``, the abstention guard ``min_informative`` (``False``: no
    abstention), the ``ranks`` ladder the votes and the answer are lifted to (``None``: no ladder), whether the target's
    ``uninformative`` nodes are excluded (``exclude_uninformative``) and whether the answer is never finer than the node asked (``cap``)."""

    threshold: float
    min_informative: float | Literal[False]
    ranks: tuple[str, ...] | None = None
    exclude_uninformative: bool = False
    cap: bool = False


#: What ``consensus`` and the conversions nobody measured use: plain voting at 0.9, no abstention, no ladder, nothing excluded, no cap.
FALLBACK = Defaults(0.9, False)
#: The defaults of ``translate`` by ``(kind of the source, kind of the target)``.  Only measured conversions are entered, each with its source.
DEFAULTS: dict[tuple[str, str], Defaults] = {
    # GTDB 232 -> NCBI 2026-11, bacteria and archaea, leave-one-species-out and leave-one-genome-out: experiments/gtdb_to_ncbi/translate_weights.py
    # (results/translate_weights.md; 0.9 for naming, 0.8 is better for placing novel genomes, see experiments/gtdb_to_ncbi/summary.md).  The measured
    # configuration is this whole entry: ranks and exclusion were part of it.  The owner decided on guard 0.3 and cap (it was 0.2 and no cap).  Evidence:
    # with a kingdom in the ladder the held-out check picks 0.3 on both halves and on the full set (results/kingdom/translate_weights_heldout.md); with the
    # seven ranks it picked 0.3 on half A and 0.2 on half B and on the full set (results/translate_weights_heldout.md), so the guard is still a judgement;
    # cap was measured as a gain in strict precision at no cost in yield (the yield falls by 0.02 to 0.05, which is the guard's price).  The row of this exact
    # configuration is ``leaf t=0.9 f=0.3 cap`` in the result tables.
    ("gtdb", "ncbi"): Defaults(0.9, 0.3, GTDB_RANKS, True, True),
    # ncbi -> gtdb was measured (experiments/ncbi_to_gtdb/, results/ncbi_to_gtdb_heldout.md) and nothing is entered: the best configuration
    # of the criterion (leaf, 0.9, cap) was not clearly better than FALLBACK on the held-out halves, and abstention, the ladder and exclusion do
    # nothing for a GTDB target.
    # gtdb -> gtdb, a release into another in either direction (experiments/gtdb_release_to_release/, results/gtdb_release_heldout.md): threshold 0.8,
    # leaf weights (the default of ``translate``), cap.  Every pair and half picked it except half A of 214.1 -> 232, which picked genome weights by
    # 0.01 point of strict precision; the owner entered it nonetheless (summary.md, "Decision").  The key is the kind only, so this covers every pair of
    # releases in both directions.  Abstention and the ladder do nothing between releases (every vote is a species and every node has a rank).
    ("gtdb", "gtdb"): Defaults(0.8, False, None, False, True),
    # silva -> ncbi and ncbi -> silva through the sequence links were measured (experiments/silva_to_ncbi/): nothing is entered.  For silva -> ncbi the
    # threshold with the highest yield (0.5) has 70.7% precision among answers, below the 95% of the convention (experiments/README.md), and the random
    # split is not a clade split; for ncbi -> silva the yield is flat from 0.4 to 0.9.
    # silva -> gtdb through GTDB's SSU hits was measured (experiments/gtdb_silva/): nothing is entered.  Threshold 0.8 failed the pre-registered phylum
    # split (and its random-split margin over 0.9 is 0.099 on split b, below 0.1), so the plain rule applies.
}


class Placement(NamedTuple):
    """A consensus with its evidence (``details=True``): the ``taxon`` (or ``None``), the weight
    ``support`` of the votes at or below it, the ``total`` weight that counted at its level, and every vote as
    ``(taxon, weight)``, heaviest first.  With ``min_informative`` the votes above the taxon abstained: ``abstained``
    is their weight, ``total`` the rest.  With ``ranks`` a vote whose lineage has no node of those ranks says nothing and is in neither:
    ``unplaced`` is its weight.  So ``total + abstained + unplaced`` is the weight of every vote that was cast (ids that are unknown, under
    ``exclude`` or of weight 0 do not vote).  Without a ``taxon``, ``reason`` says why: ``"no votes"``, ``"no node of the ranks"``
    (every vote lacked one) or ``"below threshold"`` (votes, but no node was held by enough of them)."""

    taxon: Taxon | None
    support: float
    total: float
    votes: list[tuple[Taxon, float]]
    abstained: float = 0.0
    unplaced: float = 0.0
    reason: str | None = None

    @property
    def share(self) -> float:
        return self.support / self.total if self.total else 0.0


def rule_for(defaults: Defaults, threshold: float | None, top: float | None, min_informative: float | Literal[False] | None) -> tuple[float | None, float | None]:
    """``(threshold, min_informative)`` to use: what was asked, else the defaults; ``top=`` has no abstention; no abstention is ``None``.
    A value out of range, ``top=`` with ``threshold=``, and ``top=`` with a ``min_informative`` that is not ``False`` are a ``ValueError``."""
    if threshold is not None and top is not None:
        raise ValueError("give threshold or top, not both")
    for name, value in (("threshold", threshold), ("top", top)):
        if value is not None and not 0 < value <= 1:  # not (a share above 0 and at most 1) also catches nan
            raise ValueError(f"{name} is a share of the weight, above 0 and at most 1 (got {value!r})")
    if min_informative is not None and min_informative is not False and (min_informative is True or not 0 <= min_informative <= 1):
        raise ValueError(f"min_informative is a share of the weight from 0 to 1, or False (got {min_informative!r})")
    if top is not None:
        if min_informative is not None and min_informative is not False:
            raise ValueError("top= has no abstention: give top or min_informative, not both")
        return None, None
    guard = defaults.min_informative if min_informative is None else min_informative
    return (defaults.threshold if threshold is None else threshold), (None if guard is False else guard)


def tidy(weight: float) -> float:
    """``weight`` without the noise of adding fractions (187784.99999999988 is 187785.0)."""
    return float(f"{weight:.12g}")


def is_formal(rec: Rec) -> bool:
    """Informal species ("Escherichia sp. X") are marked ``specified_species`` false by NCBI."""
    return not (rec.rank == "species" and rec.attrs.get("specified_species") == 0)


def votes_of(lineages: Mapping[str, list[Rec]], weights: Mapping[str, float], skip: set[str], lift: bool = False, ranks: Sequence[str] | None = None) -> tuple[list[tuple[list[Rec], float]], float]:
    """``(votes, unplaced)``: who votes, as ``(lineage, weight)`` merged per leaf node: the ids with a lineage that does not pass through
    ``skip``, and a weight above 0.  ``lift``: a vote on an informal species (or below one) is a vote for its nearest formal ancestor,
    and when ``ranks`` are given *every* vote is a vote for its nearest ancestor of one of them ("unclassified X" nodes between are
    no taxa, a strain votes for its species): it says nothing finer.  A vote with no node of those ranks in its lineage says nothing at
    all: its weight is ``unplaced``."""
    merged: dict[str, tuple[list[Rec], float]] = {}
    unplaced = 0.0
    for key, weight in weights.items():
        chain = lineages.get(key)
        if weight <= 0 or (chain and any(r.id in skip for r in chain)):  # judged on the whole lineage: lifting must not take an excluded node out of it
            continue
        if chain and lift:
            chain = chain[: next((i for i, r in enumerate(chain) if not is_formal(r)), len(chain))]
            if ranks is not None:
                chain = chain[: next((i + 1 for i in range(len(chain) - 1, -1, -1) if chain[i].rank in ranks), 0)]
                unplaced += weight * (not chain)
        if chain:
            merged[chain[-1].id] = (chain, merged.get(chain[-1].id, (chain, 0.0))[1] + weight)
    return list(merged.values()), unplaced


def _lca(paths: Sequence[Sequence[str]]) -> str | None:
    """The last id the paths (lineages, root first) share."""
    common = []
    for column in zip(*paths, strict=False):
        if len(set(column)) > 1:
            break
        common.append(column[0])
    return common[-1] if common else None


def decide(votes: Sequence[tuple[list[Rec], float]], threshold: float | None, top: float | None, min_informative: float | None = None) -> str | None:
    """The id of the consensus node of ``votes`` (see :meth:`omnitax.core.Taxonomy.consensus`)."""
    if threshold is not None and top is not None:
        raise ValueError("give threshold or top, not both")
    paths = [([r.id for r in chain], weight) for chain, weight in votes]
    total = sum(weight for _, weight in paths)
    if not paths:
        return None
    if top is not None:
        return _top(paths, top, total)
    threshold = FALLBACK.threshold if threshold is None else threshold
    if threshold >= 1.0 and min_informative is None:
        return _lca([path for path, _ in paths])
    return _plain_majority(paths, threshold, total) if min_informative is None else _abstaining_majority(paths, threshold, min_informative, total)


def _top(paths: Sequence[tuple[list[str], float]], top: float, total: float) -> str | None:
    """multitax's heuristic: the LCA of the heaviest votes that cover ``top`` of the weight."""
    chosen, covered = [], 0.0
    for path, weight in sorted(paths, key=lambda p: (-round(p[1], 9), -len(p[0]), p[0][-1])):
        chosen.append(path)
        covered += weight
        if covered >= top * total * (1 - EPSILON):
            break
    return _lca(chosen)


def _counts(paths: Sequence[tuple[list[str], float]]) -> defaultdict[str, float]:
    """The weight each node has as ancestor-or-self."""
    counts: defaultdict[str, float] = defaultdict(float)
    for path, weight in paths:
        for id in path:
            counts[id] += weight
    return counts


def _plain_majority(paths: Sequence[tuple[list[str], float]], threshold: float, total: float) -> str | None:
    """The deepest node that more than ``threshold`` of the weight has as ancestor-or-self."""
    counts = _counts(paths)
    limit = threshold * total * (1 + EPSILON)
    best = min(((-depth, -counts[id], id) for path, _ in paths for depth, id in enumerate(path) if counts[id] > limit), default=None)  # the deeper node, then the heavier, then the smaller id
    return best[2] if best else None


def _abstaining_majority(paths: Sequence[tuple[list[str], float]], threshold: float, min_informative: float, total: float) -> str | None:
    """The deepest node that more than ``threshold`` of the weight that does not abstain there has as ancestor-or-self: the votes that end
    at its proper ancestors abstain, and at least ``min_informative`` of all the weight must not."""
    counts = _counts(paths)
    own: defaultdict[str, float] = defaultdict(float)  # the weight of the votes that end at a node
    for path, weight in paths:
        own[path[-1]] += weight
    where: dict[str, tuple[int, float]] = {}  # node -> (depth, weight of the votes at its proper ancestors, which abstain there)
    for path, _ in paths:
        j = len(path)
        while j and path[j - 1] not in where:  # the nodes above the first known one are known already
            j -= 1
        above = where[path[j - 1]][1] + own[path[j - 1]] if j else 0.0
        for depth in range(j, len(path)):
            where[path[depth]] = (depth, above)
            above += own[path[depth]]
    best = None
    for id, (depth, above) in where.items():
        informative = total - above
        if informative < min_informative * total * (1 - EPSILON):
            continue
        if counts[id] >= informative * (1 - EPSILON) if threshold >= 1.0 else counts[id] > threshold * informative * (1 + EPSILON):
            key = (-depth, -counts[id], id)
            best = key if best is None or key < best else best
    return best[2] if best else None
