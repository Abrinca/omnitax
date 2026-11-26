"""Every loader on a tiny hand-written file in the real format (no network)."""

from __future__ import annotations

import tarfile
from pathlib import Path

import pytest

import omnitax

DATA = Path(__file__).parent / "data"


def test_ncbi_directory_and_tarball(tmp_path: Path) -> None:
    tarball = tmp_path / "new_taxdump.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        for f in (DATA / "ncbi").iterdir():
            tar.add(f, arcname=f.name)
    for files in ([DATA / "ncbi"], [tarball]):
        tax = omnitax.load("ncbi", files=files)
        ecoli = tax["562"]
        assert (ecoli.name, ecoli.rank, ecoli.parent.id) == ("Escherichia coli", "species", "561")
        assert tax["2"].rank == "domain"  # superkingdom is a domain
        assert tax["1"].parent is None
        assert ecoli.attrs["genetic_code"] == 11 and ecoli.attrs["specified_species"] is True
        assert tax["999"].attrs["specified_species"] is False
        assert tax["12"].id == "562"  # merged
        assert tax.get("777") is None and tax.get("424242") is None  # deleted, unknown
        assert tax["9606"].attrs["division"] == 5


def test_ncbi_assembly_pairs() -> None:
    tax = omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=[("GCF_000005845.2", "83333"), ("GCA_1.1", "12")])
    assert tax.genome("GCF_000005845.2").id == "83333"
    assert tax.genome("GCA_1").id == "562"  # taxid 12 was merged into 562


def test_gtdb_taxonomy_and_genomes() -> None:
    tax = omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")])
    coli = tax["s__Escherichia coli"]
    assert (coli.name, coli.rank) == ("Escherichia coli", "species")
    assert [t.id for t in coli.lineage()][:3] == ["root", "d__Bacteria", "p__Pseudomonadota"]
    assert tax["d__Archaea"].parent.id == "root"
    assert "s__" not in tax  # empty ranks are skipped
    assert tax.genome("GCF_000005845.2") == coli
    assert tax.genome("GCA_000005845.9") == coli  # database prefix and version do not matter
    assert tax.genome("GCA_000000003.1").id == "g__Escherichia"  # no species: the deepest rank


def test_gtdb_links_and_translation() -> None:
    links = list(omnitax.loaders.gtdb_links("232", files=[DATA / "gtdb" / "bac120_metadata_r232.tsv"]))
    assert ("RS_GCF_000005845.2", "83333") in links
    assert all(taxid != "none" for _, taxid in links)


def test_silva() -> None:
    tax = omnitax.load("silva", files=[DATA / "silva" / "tax_slv_ssu_138.2.txt"])
    assert [t.name for t in tax["12"].lineage()] == ["root", "Bacteria", "Proteobacteria", "Gammaproteobacteria", "Escherichia"]
    assert tax["12"].rank == "genus" and tax["3"].parent.name == "Archaea"


def test_greengenes() -> None:
    tax = omnitax.load("greengenes", files=[DATA / "greengenes" / "2024.09.taxonomy.id.tsv"])
    coli = tax["s__Escherichia coli"]
    assert [t.rank for t in coli.lineage()] == ["root", "domain", "phylum", "class", "genus", "species"]
    assert tax["p__Firmicutes"].leaves() == [tax["p__Firmicutes"]]


def test_ott(tmp_path: Path) -> None:
    tarball = tmp_path / "ott3.7.3.tgz"
    with tarfile.open(tarball, "w:gz") as tar:
        for f in (DATA / "ott").iterdir():
            tar.add(f, arcname=f"ott3.7.3/{f.name}")
    tax = omnitax.load("ott", files=[tarball])
    coli = tax["474506"]
    assert [t.name for t in coli.lineage()] == ["life", "cellular organisms", "Escherichia", "Escherichia coli"]
    assert tax["111"] == coli  # forwarded id
    assert tax.search("bacterium coli") == [coli]  # synonym


def test_custom_columns() -> None:
    tax = omnitax.load("custom", files=[DATA / "custom.tsv"], columns=["id", "parent", "rank", "name"])
    assert tax["a1"].name == "Alpha one" and tax["root"].parent is None
    only_tree = omnitax.load("custom", files=[DATA / "custom.tsv"], columns=["id", "parent", "-", "-"])
    assert only_tree["a1"].name == "a1" and only_tree["a1"].parent.id == "A"
    with pytest.raises(ValueError):
        omnitax.load("custom", files=[DATA / "custom.tsv"], columns=["id"])


def test_unknown_kind_and_version() -> None:
    with pytest.raises(ValueError, match="unknown kind"):
        omnitax.load("nope")
    with pytest.raises(ValueError, match="version"):
        omnitax.load("gtdb", "1")
    with pytest.raises(ValueError, match="files"):
        omnitax.load("custom")


def test_import_loaders_module() -> None:
    assert omnitax.loaders.SPECS["gtdb"].versions[0] == "232" and omnitax.loaders.SPECS["ncbi"].versions == ("current",)
