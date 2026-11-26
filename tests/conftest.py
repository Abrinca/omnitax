"""Shared fixtures: a small synthetic NCBI taxdump, as a tarball and as a built SQLite file."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from omnitax.taxdb import build_taxdb


def _dmp(*rows: tuple) -> bytes:
    return "".join("\t|\t".join(str(c) for c in row) + "\t|\n" for row in rows).encode()


def _node(taxid, parent, rank, *, div=0, gc=11, mgc=0, hidden=0, pgc="", comments=""):
    return (taxid, parent, rank, "", div, 1, gc, 1, mgc, 1, hidden, 0, comments, pgc, "", 0, 0, 1)


NODES = _dmp(
    _node(1, 1, "no rank", div=8, gc=1),
    _node(2, 1, "domain"),
    _node(561, 2, "genus"),
    _node(562, 561, "species", hidden=1),
    _node(550, 561, "species"),
    _node(2759, 1, "domain", div=1, gc=1, mgc=2),
    _node(9605, 2759, "genus", div=5, gc=1, mgc=2),
    _node(9606, 9605, "species", div=5, gc=1, mgc=2),
    _node(4932, 2759, "species", div=2, gc=1, mgc=3, pgc=11),
)
NAMES = _dmp(
    (1, "root", "", "scientific name"),
    (2, "Bacteria", "Bacteria <bacteria>", "scientific name"),
    (2, "eubacteria", "", "genbank common name"),
    (561, "Escherichia", "", "scientific name"),
    (562, "Escherichia coli", "", "scientific name"),
    (562, "E. coli", "", "common name"),
    (562, "Bacterium coli", "", "synonym"),
    (562, '"Bacillus coli" Migula 1895', "", "authority"),
    (550, "Escherichia albertii", "", "scientific name"),
    (2759, "Eukaryota", "", "scientific name"),
    (9605, "Homo", "Homo <genus>", "scientific name"),
    (9606, "Homo sapiens", "", "scientific name"),
    (9606, "human", "", "genbank common name"),
    (4932, "Saccharomyces cerevisiae", "", "scientific name"),
)
FILES = {
    "nodes.dmp": NODES,
    "names.dmp": NAMES,
    "merged.dmp": _dmp((12, 562)),
    "delnodes.dmp": _dmp((777,)),
    "division.dmp": _dmp((0, "BCT", "Bacteria", " "), (1, "INV", "Invertebrates", " "),
                          (2, "MAM", "Mammals", " "), (5, "PRI", "Primates", " "),
                          (8, "UNA", "Unassigned", " ")),
    "gencode.dmp": _dmp((1, "", "Standard", "F" * 64, "-" * 64),
                        (2, "", "Vertebrate Mitochondrial", "V" * 64, "M" * 64),
                        (3, "", "Yeast Mitochondrial", "Y" * 64, "M" * 64),
                        (11, "", "Bacterial, Archaeal and Plant Plastid", "B" * 64, "M" * 64)),
    "citations.dmp": b"unused\n",
}


@pytest.fixture(scope="session")
def tarball(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("dump") / "new_taxdump.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        for name, data in FILES.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


@pytest.fixture(scope="module")
def taxdb_path(tarball, tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("db") / "taxdump.sqlite"
    build_taxdb(path, taxdump=tarball)
    return path


@pytest.fixture(scope="session")
def taxdb_path(tarball, tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("db") / "taxdump.sqlite"
    build_taxdb(path, taxdump=tarball)
    return path
