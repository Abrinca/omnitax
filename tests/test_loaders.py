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
    assert ("RS_GCF_000005845.2", "83333", "Escherichia coli str. K-12 substr. MG1655") in links
    assert all(taxid.isdigit() for _, taxid, _ in links)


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


# GTDB's metadata files changed their columns over the releases: the header says which is which.
METADATA = DATA / "gtdb" / "metadata"
VARIANTS = {
    "r80_style.tsv": [("GB_GCA_000006155.2", "191218")],  # 'none' taxids are skipped
    "r86_style.tsv": [("GB_GCA_000006155.2", "191218")],  # 'n/a' too
    "r89_to_232_style.tsv": [("RS_GCF_001206855.1", "1313"), ("GB_GCA_000012145.1", "315456")],  # empty too
    "hash_header.tsv": [("GB_GCA_000012145.1", "315456")],
}


@pytest.mark.parametrize("name", VARIANTS)
def test_gtdb_links_read_every_metadata_header(name: str, tmp_path: Path) -> None:
    source = METADATA / name
    gz = tmp_path / (name + ".gz")
    gz.write_bytes(__import__("gzip").compress(source.read_bytes()))
    tar = tmp_path / "ar122_metadata_r202.tar.gz"
    with tarfile.open(tar, "w:gz") as archive:
        archive.add(source, arcname="ar122_metadata_r202.tsv")
    for files in ([source], [gz], [tar]):  # plain, .tsv.gz and .tar.gz releases
        assert [(a, t) for a, t, _ in omnitax.loaders.gtdb_links("232", files=files)] == VARIANTS[name]


def test_every_gtdb_release_has_urls_for_both_files() -> None:
    for version in omnitax.loaders._GTDB:
        taxonomy, metadata = (omnitax.loaders._gtdb_urls(version, m) for m in (False, True))
        assert len(taxonomy) == len(metadata) >= 1
        assert all(u.startswith(f"https://data.gtdb.ecogenomic.org/releases/release{version.split('.')[0]}/{version}") for u in taxonomy + metadata)


def test_gtdb_representatives_keep_only_the_representative_genomes() -> None:
    files = [DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv", "bac120_metadata_r232.tsv", "ar53_metadata_r232.tsv")]
    every = omnitax.load("gtdb", "232", files=files[:2])
    reps = omnitax.load("gtdb", "232", files=files, representatives=True)
    assert every.stats()["genomes"] == 5 and reps.stats()["genomes"] == 3  # r = t in the metadata: three genomes
    assert reps.genome("GCF_000005845.2").id == "s__Escherichia coli" and reps.genome("GCA_000000001.1") is None
    assert reps.stats()["nodes"] == every.stats()["nodes"]  # the tree is the same


def test_ncbi_assemblies_carry_the_organism(tmp_path: Path) -> None:
    columns = ["GCF_000005845.2", "PRJ", "SAMN", "na", "reference genome", "511145", "562", "Escherichia coli str. K-12 substr. MG1655"] + ["x"] * 3
    (tmp_path / "assembly_summary_refseq.txt").write_text("## header\n#assembly_accession\t...\n" + "\t".join(columns) + "\n")
    (tmp_path / "assembly_summary_genbank.txt").write_text("\t".join(["GCA_000000001.1", "", "", "", "", "562", "562", "Escherichia coli"] + ["x"]) + "\n")
    rows = list(omnitax.loaders.ncbi_assemblies(cache_dir=tmp_path))
    assert rows[0] == ("GCF_000005845.2", "511145", "Escherichia coli str. K-12 substr. MG1655") and rows[1].organism == "Escherichia coli"


def test_ncbi_division_and_genetic_code_tables_are_kept() -> None:
    meta = omnitax.load("ncbi", files=[DATA / "ncbi"]).meta
    assert meta["divisions"]["5"] == {"code": "PRI", "name": "Primates"}
    assert meta["genetic_codes"]["11"]["name"] == "Bacterial, Archaeal and Plant Plastid" and len(meta["genetic_codes"]["11"]["starts"]) == 64
