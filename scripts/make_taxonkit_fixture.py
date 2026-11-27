"""Writes ``tests/data/real/ncbi/taxonkit-reformat-v0.20.0.tsv.gz``: what TaxonKit's ``reformat -F -T -P`` makes of every node of the real NCBI subset.

The subset is exported as a taxdump with ``omnitax export-taxdump`` (TaxonKit reads it), and TaxonKit is run on the taxid of every node:

    taxonkit reformat --data-dir DUMP -I 1 -F -T -P -f "{d};{p};{c};{o};{f};{g};{s}"

(``{d}``: omnitax calls NCBI's superkingdom ``domain``.)  ``tests/test_real_data.py`` compares ``lineage_string(fill=True)`` with the file, so TaxonKit is
needed here and not in the tests.  Usage: ``uv run python scripts/make_taxonkit_fixture.py --taxonkit PATH`` (v0.20.0:
https://github.com/shenwei356/taxonkit/releases/tag/v0.20.0).
"""

import argparse
import gzip
import subprocess
import sys
import tempfile
from pathlib import Path

REAL = Path("tests/data/real/ncbi/new_taxdump.tar.gz")
OUT = Path("tests/data/real/ncbi/taxonkit-reformat-v0.20.0.tsv.gz")
FORMAT = "{d};{p};{c};{o};{f};{g};{s}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--taxonkit", required=True, type=Path)
    args = ap.parse_args()
    version = subprocess.run([args.taxonkit, "version"], capture_output=True, text=True, check=True).stdout.strip()
    if version != "taxonkit v0.20.0":
        sys.exit(f"{version}: the fixture is of taxonkit v0.20.0")
    with tempfile.TemporaryDirectory() as tmp:
        db, dump = Path(tmp, "n.sqlite"), Path(tmp, "dump")
        omnitax = [sys.executable, "-m", "omnitax"]
        subprocess.run([*omnitax, "build", "-q", "-o", db, "--file", f"ncbi={REAL}", "ncbi"], check=True)
        subprocess.run([*omnitax, "export-taxdump", "--db", db, dump], check=True, capture_output=True)
        ids = sorted({line.split("\t")[0] for line in (dump / "nodes.dmp").read_text().splitlines()}, key=int)
        done = subprocess.run(
            [args.taxonkit, "reformat", "--data-dir", dump, "-I", "1", "-F", "-T", "-P", "-f", FORMAT],
            input="\n".join(ids) + "\n", capture_output=True, text=True, check=True,
        )
    rows = [line.split("\t")[:2] for line in done.stdout.splitlines()]
    assert [r[0] for r in rows] == ids, "TaxonKit answered every id once, in order"
    with open(OUT, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as f:
        f.write("".join(f"{i}\t{text}\n" for i, text in rows).encode())
    print(f"{len(rows)} nodes -> {OUT}")


if __name__ == "__main__":
    main()
