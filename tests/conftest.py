"""Shared fixtures: the fixture taxonomies on each backend (memory, SQLite file, server)."""

from __future__ import annotations

import calendar
import os
import tarfile
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import omnitax
from omnitax import Taxonomy, api
from omnitax.client import Client
from omnitax.remote import RemoteStore
from omnitax.server import create_app

os.environ.setdefault("OMNITAX_FOREIGN_KEYS", "1")  # every file the tests write is checked against its declared foreign keys

DATA = Path(__file__).parent / "data"


def load_gtdb() -> Taxonomy:
    return omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")])


def gtdb_links() -> list[tuple]:
    return list(omnitax.loaders.gtdb_links("232", files=[DATA / "gtdb" / f"{k}_metadata_r232.tsv" for k in ("bac120", "ar53")]))


def weight_trees() -> dict[str, Taxonomy]:
    """A pseudomonas-like pair: in ``src`` genus G has species S1 (8 genomes) and S2..S4 (1 each); clade C2
    (no standard rank) under family F holds S7.  ``dst`` has the same genomes in species T1..T4, T7 of
    genus G2 (family F2).  ``plain`` has no standard ranks at all."""
    from omnitax.store import Rec, Rows

    def tree(kind: str, nodes: list[tuple], genomes: list[tuple]) -> Taxonomy:
        return Taxonomy.from_rows(Rows([Rec(i, p, r, i) for i, p, r in nodes], links=genomes), kind, "t")

    acc = lambda n: f"GCF_1000000{n:02d}.1"  # noqa: E731
    src = tree(
        "src",
        [("D", None, "domain"), ("F", "D", "family"), ("C2", "F", "clade"), ("G", "F", "genus")]
        + [(f"S{i}", "G", "species") for i in (1, 2, 3, 4)] + [("S7", "C2", "species")],
        [(acc(n), "S1") for n in range(1, 9)] + [(acc(9), "S2"), (acc(10), "S3"), (acc(11), "S4"), (acc(14), "S7")],
    )
    dst = tree(
        "dst",
        [("D2", None, "domain"), ("F2", "D2", "family"), ("G2", "F2", "genus")] + [(f"T{i}", "G2", "species") for i in (1, 2, 3, 4, 7)],
        [(acc(n), "T1") for n in range(1, 9)] + [(acc(9), "T2"), (acc(10), "T3"), (acc(11), "T4"), (acc(14), "T7")],
    )
    plain = tree(
        "plain",
        [("P0", None, "no rank"), ("Q1", "P0", "no rank"), ("Q2", "P0", "no rank")],
        [(acc(n), "Q1") for n in range(1, 9)] + [(acc(9), "Q2"), (acc(14), "Q2")],
    )
    return {"src": src, "dst": dst, "plain": plain}


def abstain_trees() -> dict[str, Taxonomy]:
    """GlobDB-like trouble: members that NCBI files as informal species ("Xanthomonadaceae bacterium", ``specified_species`` 0) under a
    family, class, phylum or domain.  ``absrc`` has three GTDB clades of one genome per species: ``Sg1`` (g__Arenimonas: 3 genomes in genus
    Arenimonas of ``abdst``, 7 informal under its family), ``Sg2`` (g__Ruminococcoides: 3 in genus Ruminococcus, 3 informal under
    the family, 2 under the class) and ``So`` (o__Aenigmatarchaeales: 6 informal under the phylum, 4 under the domain)."""
    from omnitax.store import Rec, Rows

    def real(i: str, p: str | None, rank: str, name: str | None = None) -> Rec:
        return Rec(i, p, rank, name or i)

    def informal(i: str, p: str) -> Rec:
        return Rec(i, p, "species", f"{p} bacterium {i}", {"specified_species": 0})

    dst_nodes = [
        real("D1", None, "domain"), real("PH", "D1", "phylum"), real("GC", "PH", "class"), real("XF", "GC", "family"), real("AG", "XF", "genus"), real("SG", "XF", "genus"),
        *(real(f"A{i}", "AG", "species") for i in (1, 2, 3)), real("St1", "SG", "species"), informal("PX1", "XF"), informal("PX2", "XF"),
        real("BP", "D1", "phylum"), real("CC", "BP", "class"), real("OF", "CC", "family"), real("RG", "OF", "genus"),
        *(real(f"r{i}", "RG", "species") for i in (1, 2, 3)), *(informal(f"PO{i}", "OF") for i in (1, 2, 3)), *(informal(f"PC{i}", "CC") for i in (1, 2)),
        real("D2", None, "domain"), real("AP", "D2", "phylum"), *(informal(f"PA{i}", "AP") for i in range(1, 7)), *(informal(f"PD{i}", "D2") for i in range(1, 5)),
    ]
    homes = {  # the NCBI node of each genome of the three clades, in order
        "Sg1": ["A1", "A2", "A3", "PX1", "PX1", "PX1", "PX1", "PX2", "PX2", "PX2"],
        "Sg2": ["r1", "r2", "r3", "PO1", "PO2", "PO3", "PC1", "PC2"],
        "So": ["PA1", "PA2", "PA3", "PA4", "PA5", "PA6", "PD1", "PD2", "PD3", "PD4"],
    }
    src_nodes = [real("SB", None, "domain"), real("SA", None, "domain"), real("Sg1", "SB", "genus", "g__Arenimonas"), real("Sg2", "SB", "genus", "g__Ruminococcoides"), real("So", "SA", "order", "o__Aenigmatarchaeales")]
    src_genomes, dst_genomes = [], []
    for clade, nodes in homes.items():
        for n, home in enumerate(nodes):
            species = f"{clade}s{n}"
            src_nodes.append(real(species, clade, "species"))
            src_genomes.append((f"GCF_{len(src_genomes) + 1:09d}.1", species))
            dst_genomes.append((f"GCF_{len(dst_genomes) + 1:09d}.1", home))
    return {"absrc": Taxonomy.from_rows(Rows(src_nodes, links=src_genomes), "absrc", "t"), "abdst": Taxonomy.from_rows(Rows(dst_nodes, links=dst_genomes), "abdst", "t")}


def link_trees() -> dict[str, Taxonomy]:
    """Links that are not genomes.  ``ott`` is OTT-like: its nodes carry the NCBI taxids they came from (``ncbi`` keys, one of them a merged taxid);
    ``slv`` and ``slvn`` are a SILVA-like pair that share INSDC sequence accessions (``seq`` keys, some with a region, some without)."""
    from omnitax.store import Rec, Rows

    def tree(kind: str, nodes: list[tuple], links: list[tuple]) -> Taxonomy:
        return Taxonomy.from_rows(Rows([Rec(i, p, r, i) for i, p, r in nodes], links=links), kind, "t")

    ott = tree(
        "ott",
        [("O1", None, "domain"), ("O2", "O1", "genus"), *((f"O{i}", "O2", "species") for i in (3, 4, 5, 6)), ("O7", "O1", "genus"), ("O8", "O7", "species")],
        [("562", "O3", None, "ott:t/ncbi", "ncbi"), ("12", "O4", None, "ott:t/ncbi", "ncbi"), ("564", "O5", None, "ott:t/ncbi", "ncbi"), ("999", "O6", None, "ott:t/ncbi", "ncbi"), ("9606", "O8", None, "ott:t/ncbi", "ncbi")],  # 12 was merged into 562
    )
    seq = lambda *pairs: [(key, node, None, "ena:t", "seq") for key, node in pairs]  # noqa: E731
    slv = tree(
        "slv", [("S1", None, "domain"), ("S2", "S1", "genus"), ("S3", "S1", "genus")],
        seq(("A16379.1.1485", "S2"), ("AB000278.1.1410", "S2"), ("CP001251", "S3"), ("AB000001.1.500", "S3")),
    )
    slvn = tree(
        "slvn", [("N1", None, "domain"), ("N2", "N1", "genus"), ("N3", "N2", "species"), ("N4", "N2", "species"), ("N5", "N1", "genus"), ("N6", "N5", "species")],
        seq(("A16379.1.1485", "N3"), ("AB000278.1.1410", "N4"), ("CP001251.5.1000", "N6"), ("AB000001", "N6")),  # a region against none, and the other way round
    )
    return {"ott": ott, "slv": slv, "slvn": slvn}


def genome_trees() -> dict[str, Taxonomy]:
    """Accession versions and sources.  ``gen`` has GCF_1 in two versions (at B and C), GCF_2 in one (at B),
    GCA_3.1 at B and GCF_3.1 at C, and GCA_4.1 at B; ``gen2`` has GCF_2.2 and GCA_3.1 at X, GCF_4.1 at Y, and GCF_1.7 at Y and GCF_1.8 at X."""
    from omnitax.store import Rec, Rows

    def tree(kind: str, nodes: list[tuple], genomes: list[tuple]) -> Taxonomy:
        return Taxonomy.from_rows(Rows([Rec(i, p, "no rank", i) for i, p in nodes], links=genomes), kind, "t")

    def link(source: str, *pairs: tuple[str, str]) -> list[tuple]:
        return [(acc, node, None, source) for acc, node in pairs]

    return {
        "multi": tree(  # two sources: A and B agree on GCF_1 and disagree on GCF_2; GCF_3 is A's alone, GCF_4 B's
            "multi", [("R", None), ("X", "R"), ("Y", "R"), ("Z", "R")],
            link("A", ("GCF_000000001.1", "X"), ("GCF_000000002.1", "X"), ("GCF_000000003.1", "X")) + link("B", ("GCF_000000001.1", "X"), ("GCF_000000002.1", "Y"), ("GCF_000000004.1", "Z")),
        ),
        "tgt": tree("tgt", [("T", None), ("U", "T"), ("V", "T")], [("GCF_000000001.1", "U"), ("GCF_000000002.1", "U"), ("GCF_000000003.1", "U"), ("GCF_000000004.1", "V")]),
        "gen": tree("gen", [("R", None), ("B", "R"), ("C", "R")], [("GCF_000000001.1", "B"), ("GCF_000000001.2", "C"), ("GCF_000000002.1", "B"), ("GCA_000000003.1", "B"), ("GCF_000000003.1", "C"), ("GCA_000000004.1", "B")]),
        "gen2": tree("gen2", [("R2", None), ("X", "R2"), ("Y", "R2")], [("GCF_000000002.2", "X"), ("GCA_000000003.1", "X"), ("GCF_000000004.1", "Y"), ("GCF_000000001.7", "Y"), ("GCF_000000001.8", "X")]),
    }


def name_tree() -> Taxonomy:
    """Names that make autocomplete hard: classes, homonyms, hyphens, brackets, apostrophes, diacritics, a hybrid sign."""
    from omnitax.store import Rec, Rows

    nodes = [("1", None, "no rank", "life"), ("2", "1", "species", "Homo sapiens"), ("3", "1", "genus", "Homo"), ("4", "2", "subspecies", "Homo sapiens neanderthalensis"),
             ("5", "1", "species", "Mentha x piperita"), ("6", "1", "no rank", "Gram-negative bacteria"), ("7", "1", "species", "Saccharomyces cerevisiae"),
             ("8", "1", "species", "Müller"), ("9", "1", "genus", "Morus"), ("10", "1", "genus", "Morus"), ("11", "1", "species", "[Clostridium] scindens"),
             ("12", "1", "species", "Candidatus Pelagibacter ubique"), ("13", "1", "species", "Escherichia coli"), ("14", "13", "strain", "Escherichia coli K-12")]
    names = [("2", "human", "common name"), ("2", "Homo sapiens Linnaeus, 1758", "authority"), ("7", "baker's yeast", "common name"), ("9", "Morus <bird>", "unique name"),
             ("10", "Morus <angiosperm>", "unique name"), ("14", "Escherichia coli str. K-12", "equivalent name"), ("13", "E. coli", "synonym"), ("13", "Escherichia coli (Migula 1895) Castellani and Chalmers 1919", "authority")]
    return Taxonomy.from_rows(Rows([Rec(i, p, r, n) for i, p, r, n in nodes], names), "names", "t")


def multitax_trees() -> dict[str, Taxonomy]:
    """Fixtures taken from multitax (tests/data/multitax): a 14-node tree with leaves at mixed depth, an NCBI
    and a GTDB taxonomy sharing genomes, and two GTDB releases (``v1`` keeps only its representative genomes)."""
    base = DATA / "multitax"
    links = [line.split("\t") for line in (base / "gtdb" / "links.tsv").read_text().splitlines()]
    gtdb = lambda v, *names, **kw: omnitax.load("gtdb", v, files=[base / "gtdb" / n for n in names], **kw)  # noqa: E731
    return {
        "unit": omnitax.load("custom", "unit", files=[base / "unit_tree.tsv"]),
        "mt-ncbi": omnitax.load("ncbi", "mt", files=[base / "ncbi"], assemblies=[(r[0], r[3]) for r in links]),
        "mt-gtdb": gtdb("mt", "links_taxonomy.tsv"),
        "v1": gtdb("v1", "v1_taxonomy.tsv", "v1_metadata.tsv", representatives=True),
        "v2": gtdb("v2", "v2_taxonomy.tsv"),
    }


@pytest.fixture(scope="session")
def ncbi_file(tmp_path_factory) -> Path:
    """A file with the fixture NCBI (with and without links to GTDB), GTDB and a custom tree."""
    path = tmp_path_factory.mktemp("db") / "taxonomies.sqlite"
    for tree in multitax_trees().values():  # first: a bare "ncbi" or "gtdb" is the one added last
        tree.save(path)
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    ncbi.save(path)
    Taxonomy(ncbi.with_links(gtdb_links()).store, "ncbi", "linked").save(path)
    load_gtdb().save(path)
    omnitax.load("custom", "t", files=[DATA / "custom.tsv"]).save(path)
    for tree in (*weight_trees().values(), *genome_trees().values(), *abstain_trees().values(), *link_trees().values(), name_tree()):
        tree.save(path)
    return path


def client_for_app(app) -> Client:
    """A client that talks to ``app`` in process."""
    client = Client("http://testserver")
    client._client = TestClient(app)  # a TestClient is an httpx.Client
    return client


@pytest.fixture(scope="module", params=["memory", "sqlite", "remote"])
def backend(request, ncbi_file):
    """``backend("ncbi:linked")``: that taxonomy of the fixture file on this backend."""
    app = create_app(ncbi_file) if request.param == "remote" else None
    opened: list[Taxonomy] = []

    def get(label: str) -> Taxonomy:
        if request.param == "sqlite":
            tax = omnitax.open(ncbi_file, label)
        elif request.param == "remote":
            tax = api._wrap(RemoteStore(client_for_app(app), label))
        else:  # the same data, parsed into memory (raw loader rows go through test_stores.py)
            kind, _, version = label.partition(":")
            tax = Taxonomy.from_rows(omnitax.open(ncbi_file, label).store.rows(), kind, version or None)
        opened.append(tax)
        return tax

    yield get
    for tax in opened:
        tax.close()


@pytest.fixture(scope="session")
def tarball(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("dump") / "new_taxdump.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for f in (DATA / "ncbi").iterdir():
            tar.add(f, arcname=f.name, filter=_dated)
    return path


DUMP_DAY = "2026-11-26"  # the day of the members of the fixture dump
_MTIME = calendar.timegm((2026, 11, 26, 11, 40, 0))


def _dated(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.mtime = _MTIME
    return info
