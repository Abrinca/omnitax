"""`omnitax diff` on two real NCBI dumps: what it finds, how long it takes and how much memory it needs.

    uv run python -m experiments.ncbi_reused_ids.diff_ncbi --cache-dir scratch/cache-archive --work-dir scratch/diff-work

Takes the dumps of `reused_ids.py` (the archive's `new_taxdump_2025-06-01.zip` and `new_taxdump_2026-11-01.zip`: run that script first, or let this one
download nothing and fail), builds both into one file (without the fuzzy index), and runs `omnitax diff --summary` on it in a process of its own, whose
wall time and peak memory it reads.  Writes `experiments/ncbi_reused_ids/results/diff_ncbi.json` (counts, time, memory, provenance of the dumps).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

OLD, NEW = "2025-06-01", "2026-11-01"
ARCHIVE = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump_archive/"


#: Runs its arguments as a command, prints its output and then the peak memory (kB) of that one process.
MEASURE = "import resource, subprocess, sys; r = subprocess.run(sys.argv[1:], check=True); print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cache-dir", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args()
    args.work_dir.mkdir(parents=True, exist_ok=True)
    db = args.work_dir / "ncbi-two-versions.sqlite"
    omnitax = [sys.executable, "-m", "omnitax"]
    provenance = []
    for date in (OLD, NEW):
        zipped = args.cache_dir / f"new_taxdump_{date}.zip"
        provenance.append({"dump": date, "url": f"{ARCHIVE}{zipped.name}", "size": zipped.stat().st_size, "sha256": hashlib.sha256(zipped.read_bytes()).hexdigest()})
        subprocess.run([*omnitax, "build", "-q", "--no-fuzzy", "-o", str(db), f"ncbi:{date}", "--file", f"ncbi={zipped}"], check=True)
    labels = subprocess.run([*omnitax, "list", "--db", str(db)], check=True, capture_output=True, text=True).stdout.splitlines()[1:]
    nodes = {line.split("\t")[0]: int(line.split("\t")[1]) for line in labels}
    aliases = {line.split("\t")[0]: int(line.split("\t")[3]) for line in labels}
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-c", MEASURE, *omnitax, "diff", "--db", str(db), "-t", f"ncbi:{OLD}", f"ncbi:{NEW}", "--summary"], check=True, capture_output=True, text=True)
    seconds = time.perf_counter() - started
    *table, peak = done.stdout.splitlines()
    counts = {line.split("\t")[0]: int(line.split("\t")[1]) for line in table[1:]}
    result = {
        "old": OLD, "new": NEW, "nodes": nodes, "aliases": aliases, "counts": counts,
        "diff_seconds": round(seconds, 1), "diff_peak_memory_mb": round(int(peak) / 1024),
        "provenance": provenance,
    }
    results = Path(__file__).parent / "results"
    results.mkdir(exist_ok=True)
    (results / "diff_ncbi.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
