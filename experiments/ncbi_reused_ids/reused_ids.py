"""What are the ids that `omnitax diff` calls `reused_deleted`?  Read straight from NCBI's monthly archive of taxonomy dumps (no omnitax code involved).

An id is **reused from deleted** between an OLD and a NEW dump when it is in OLD's `delnodes.dmp` and not a node in OLD, and is a node in NEW.
For these ids the script asks every earlier dump of a series: was the id a live node there (and was its scientific name then the one it has in NEW), was it
listed in `delnodes.dmp` or in `merged.dmp`, or not mentioned at all?  The question behind it: is a reused deleted id one that people could have stored
(it was public, was deleted, and is back), or one that sat in `delnodes.dmp` without ever being a node (withheld or reserved) until its taxon was published?

    uv run python -m experiments.ncbi_reused_ids.reused_ids --cache-dir scratch/cache-archive

Downloads the dumps (100 to 170 MB each) into the cache directory, once.  Writes `experiments/ncbi_reused_ids/results/reused_ids.json` and `reused_ids.md`.
The dumps are the archive's, `new_taxdump_YYYY-MM-DD.zip`, whose members are those of the day before.  A dump of the series sees an id only if the id
was live on its day: an id that lived between two dumps of the series is not seen.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

ARCHIVE = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump_archive/"
OLD, NEW = "2025-06-01", "2026-11-01"
EARLIER = ("2018-12-01", "2019-07-01", "2020-01-01", "2020-07-01", "2021-01-01", "2021-07-01", "2022-01-01", "2022-07-01", "2023-01-01", "2023-07-01", "2024-01-01", "2024-07-01", "2025-01-01")
CHANGELOG = "https://github.com/shenwei356/taxid-changelog/releases/download/v2026.05/taxid-changelog.csv.gz"  # every dump from 2013 (monthly since 2014-08) to 2026-05
LIVE = {"NEW", "REUSE_DEL", "REUSE_MER", "CHANGE_NAME", "CHANGE_RANK", "CHANGE_LIN_LIN", "CHANGE_LIN_TAX", "CHANGE_LIN_LEN", "ABSORB"}  # a row of a node that is there
RESULTS = Path(__file__).parent / "results"


def fetch(date: str, cache: Path) -> tuple[Path, dict]:
    """The dump of ``date`` in the cache (downloaded when it is not there), with its URL, size and sha256."""
    name = f"new_taxdump_{date}.zip"
    path = cache / name
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(ARCHIVE + name) as response, open(part, "wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        part.rename(path)
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return path, {"dump": date, "url": ARCHIVE + name, "size": path.stat().st_size, "sha256": digest.hexdigest()}


def history(wanted: set[str], cache: Path) -> tuple[dict, dict[str, list[tuple[str, str]]]]:
    """The taxid-changelog's rows ``(version, change)`` of the ``wanted`` ids, and the file's URL, size and sha256 (it has one row per change per version;
    its first version is the earliest dump it knows, where every id of that dump's ``delnodes.dmp`` is a ``DELETE``)."""
    name = CHANGELOG.rsplit("/", 1)[1]
    path = cache / name
    if not path.exists():
        part = path.with_suffix(".part")
        with urllib.request.urlopen(CHANGELOG) as response, open(part, "wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        part.rename(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rows: dict[str, list[tuple[str, str]]] = {}
    first, last = "9999", ""
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            taxid, version, _ = line.split(",", 2)
            first, last = min(first, version), max(last, version)
            if taxid in wanted:
                fields = next(csv.reader(io.StringIO(line)))
                rows.setdefault(taxid, []).append((fields[1], fields[2]))
    return {"url": CHANGELOG, "size": path.stat().st_size, "sha256": digest, "first_version": first, "last_version": last}, rows


def lines(path: Path, member: str):
    """The fields of every line of a member of a dump (separated by tab, bar, tab)."""
    with zipfile.ZipFile(path) as archive, archive.open(member) as raw:
        for line in raw:
            yield line.decode("utf-8").rstrip("\n").removesuffix("\t|").split("\t|\t")


def ids_of(path: Path, member: str) -> set[str]:
    return {fields[0] for fields in lines(path, member)}


def names_of(path: Path, wanted: set[str]) -> dict[str, str]:
    """The scientific names of the ``wanted`` ids."""
    return {f[0]: f[1] for f in lines(path, "names.dmp") if f[0] in wanted and f[3] == "scientific name"}


def report(result: dict) -> str:
    s, c = result["summary"], result["summary"]["taxid_changelog"]
    out = [
        "# Reused deleted NCBI taxids\n",
        "Made by `experiments/ncbi_reused_ids/reused_ids.py` from NCBI's monthly archive and the taxid-changelog; `reused_ids.json` has the numbers and the provenance (URL, size, sha256) of every file.\n",
        f"Between the dumps of {s['old']} and {s['new']}: {s['reused_from_deleted']:,} ids are in `delnodes.dmp` of the first and not nodes there, and are nodes in the second "
        f"(`omnitax diff`'s `reused_deleted`); {s['reused_from_merged']:,} are merged in the first and nodes in the second (`reused_merged`); {s['new_ids']:,} ids are new.\n",
        "## Was the id a live node in an earlier dump?\n",
        "Dumps of the archive, every half year from 2018-12-01 to 2025-01-01, for the reused deleted ids only:\n",
        "| dump | live node | in delnodes.dmp | in merged.dmp | not mentioned |", "|---|---|---|---|---|",
        *(f"| {d['dump']} | {d['live']:,} | {d['in_delnodes']:,} | {d['in_merged']:,} | {d['not_mentioned']:,} |" for d in result["per_dump"]),
        "",
        f"* Live in at least one of these dumps: **{s['live_in_some_earlier_dump']:,}**; in none of them: **{s['never_live_in_the_dumps_checked']:,}**.",
        f"* Of those live earlier, {s['live_earlier_with_the_same_name_in_every_dump_where_live']:,} had the name they have now in every dump where they were live, "
        f"{s['live_earlier_with_another_name_in_every_dump_where_live']:,} another name in every one, the rest differ between dumps.",
        f"* Of those never live, {s['never_live_and_in_delnodes_of_the_first_dump']:,} were already in `delnodes.dmp` of 2018-12-01.",
        "",
        "## The taxid-changelog (every version from " + c["first_version_of_the_changelog"] + ", monthly since 2014-08, to " + result["provenance"][-1]["last_version"] + ")\n",
        f"* Live in some version up to {s['old']}: **{c['live_in_some_version_of_the_changelog_up_to_old']:,}**; never: **{c['never_live_in_any_version_of_the_changelog_up_to_old']:,}**.",
        f"* Of the never live: {c['of_those_deleted_already_in_the_first_version']:,} were deleted already in the first version (they may have been live before it), "
        f"{c['of_those_first_deleted_later_without_ever_being_a_node_there']:,} were first listed as deleted later without having been a node in any version before.",
        "* Time from the id's last `DELETE` (up to the first dump) to the version where it is a node again, for the never live:",
        "",
        "| time | ids |", "|---|---|",
        *(f"| {k} | {v:,} |" for k, v in c["never_live_ids_by_time_in_delnodes_until_they_are_a_node"].items()),
        "",
        f"## The {s['reused_from_merged']:,} merged ids that are nodes again (`reused_merged`)\n",
        "What the id led to in the first dump, and what it is in the second:\n",
        "| id | merged into | name of that node then | name of the id now |", "|---|---|---|---|",
        *(f"| {e['id']} | {e['merged_into']} | {e['name_of_that_node_then']} | {e['name_now']} |" for e in result["reused_merged"]),
        "",
        "A dump sees an id only if it was live on its day: an id that lived between two dumps is not seen (the half-yearly series misses most of them; the changelog's monthly versions miss those that lived less than a month).",
        "",
    ]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cache-dir", required=True, type=Path)
    args = parser.parse_args()
    files = {d: fetch(d, args.cache_dir) for d in (*EARLIER, OLD, NEW)}
    old, new = files[OLD][0], files[NEW][0]

    deleted_old = ids_of(old, "delnodes.dmp")
    merged_into = {f[0]: f[1] for f in lines(old, "merged.dmp")}
    merged_old = set(merged_into)
    nodes_old = ids_of(old, "nodes.dmp")
    nodes_new = ids_of(new, "nodes.dmp")
    reused = sorted(((deleted_old & nodes_new) - nodes_old), key=int)
    reused_merged = (merged_old & nodes_new) - nodes_old
    new_ids = nodes_new - nodes_old - deleted_old - merged_old
    n_new = len(new_ids)  # ids that are nodes in NEW and neither nodes nor aliases in OLD
    print(f"{len(reused)} reused from deleted, {len(reused_merged)} from merged, {n_new} new")
    wanted = set(reused)
    name_new = names_of(new, wanted)
    merged_ids = sorted(reused_merged, key=int)
    examples_then, examples_now = names_of(old, {merged_into[i] for i in merged_ids}), names_of(new, set(merged_ids))
    examples = [{"id": i, "merged_into": merged_into[i], "name_of_that_node_then": examples_then.get(merged_into[i]), "name_now": examples_now.get(i)} for i in merged_ids]
    del nodes_old, nodes_new, deleted_old, merged_old, new_ids

    per_dump, ever_live, same_name, first_live = [], set(), {}, {}
    for date in EARLIER:
        path = files[date][0]
        live = {f[0] for f in lines(path, "nodes.dmp") if f[0] in wanted}
        deleted = ids_of(path, "delnodes.dmp") & wanted
        merged = {f[0] for f in lines(path, "merged.dmp")} & wanted
        name_then = names_of(path, live)
        for i in live:
            first_live.setdefault(i, date)
            same_name.setdefault(i, []).append(name_then.get(i) == name_new.get(i))
        ever_live |= live
        per_dump.append({"dump": date, "live": len(live), "in_delnodes": len(deleted), "in_merged": len(merged), "not_mentioned": len(wanted - live - deleted - merged)})
        print(per_dump[-1])
    in_first_deleted = ids_of(files[EARLIER[0]][0], "delnodes.dmp") & wanted
    never_live = wanted - ever_live
    live_same = sum(1 for i in ever_live if all(same_name[i]))
    live_differs = sum(1 for i in ever_live if not any(same_name[i]))
    summary = {
        "old": OLD, "new": NEW, "reused_from_deleted": len(reused), "reused_from_merged": len(reused_merged), "new_ids": n_new,
        "live_in_some_earlier_dump": len(ever_live),
        "never_live_in_the_dumps_checked": len(never_live),
        "never_live_and_in_delnodes_of_the_first_dump": len(never_live & in_first_deleted),
        "live_earlier_with_the_same_name_in_every_dump_where_live": live_same,
        "live_earlier_with_another_name_in_every_dump_where_live": live_differs,
        "id_range_of_the_ever_live": [min(map(int, ever_live), default=None), max(map(int, ever_live), default=None)],
        "id_range_of_the_never_live": [min(map(int, never_live), default=None), max(map(int, never_live), default=None)],
        "first_live_by_dump": dict(sorted(Counter(first_live.values()).items())),
    }
    source, rows = history(wanted, args.cache_dir)
    seen_live = {i for i, r in rows.items() if any(c in LIVE and v <= OLD for v, c in r)}  # a live node in some version of the changelog up to OLD
    first_delete = {i: min(v for v, c in r if c == "DELETE") for i, r in rows.items() if i not in seen_live and any(c == "DELETE" for _, c in r)}
    def months(a: str, b: str) -> int:
        return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])

    waits = Counter()  # how long an id that was never live sat in delnodes.dmp (from its last DELETE up to OLD) before the dump where it is a node again
    for i in wanted - seen_live:
        deleted_at = max(v for v, c in rows[i] if c == "DELETE" and v <= OLD)
        back = min((v for v, c in rows[i] if c == "REUSE_DEL" and v > OLD), default=None)
        wait = None if back is None else months(deleted_at, back)
        waits["not yet in the changelog (it ends 2026-05)" if wait is None else "1 month" if wait <= 1 else "2 to 3 months" if wait <= 3 else "4 to 12 months" if wait <= 12 else "13 to 60 months" if wait <= 60 else "more than 60 months"] += 1
    summary["taxid_changelog"] = {
        "never_live_ids_by_time_in_delnodes_until_they_are_a_node": dict(waits),
        "ids_in_the_changelog": len(rows),
        "live_in_some_version_of_the_changelog_up_to_old": len(seen_live),
        "never_live_in_any_version_of_the_changelog_up_to_old": len(wanted - seen_live),
        "first_version_of_the_changelog": source["first_version"],
        "of_those_deleted_already_in_the_first_version": sum(1 for v in first_delete.values() if v == source["first_version"]),
        "of_those_first_deleted_later_without_ever_being_a_node_there": sum(1 for v in first_delete.values() if v > source["first_version"]),
        "of_those_without_any_row_up_to_old": len(wanted - seen_live - first_delete.keys()),
    }
    result = {"summary": summary, "reused_merged": examples, "per_dump": per_dump, "provenance": [files[d][1] for d in (*EARLIER, OLD, NEW)] + [source]}
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "reused_ids.json").write_text(json.dumps(result, indent=1) + "\n")
    (RESULTS / "reused_ids.md").write_text(report(result))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
