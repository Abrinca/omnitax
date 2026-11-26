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


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("ncbi", ("ncbi", None, {})),
        ("gtdb:232+representatives", ("gtdb", "232", {"representatives": True})),
        ("ncbi:current+assemblies+gtdb:232", ("ncbi", "current", {"assemblies": True, "gtdb_links": "232"})),
        ("custom:mine", ("custom", "mine", {})),
    ],
)
def test_parse_spec(spec, expected) -> None:
    assert omnitax.loaders.parse_spec(spec) == expected


@pytest.mark.parametrize("bad", ["ncbi+nope", "gtdb:232+assemblies", "ncbi+representatives"])
def test_parse_spec_rejects_unknown_modifiers(bad) -> None:
    with pytest.raises(ValueError, match="unknown modifier"):
        omnitax.loaders.parse_spec(bad)


def test_overlapping_link_sources_are_all_kept() -> None:
    links = [DATA / "gtdb" / f"{k}_metadata_r232.tsv" for k in ("bac120", "ar53")]
    assemblies = [omnitax.store.Link("GCF_000005845.2", "562", None, "ncbi-assemblies")]
    with omnitax.loaders.source("ncbi", files=[DATA / "ncbi"], assemblies=assemblies, gtdb_links="232", link_files=links) as (rows, _, _):
        tax = omnitax.Taxonomy.from_rows(rows)
    assert list(tax.store.link_sources) == ["ncbi-assemblies", "gtdb:232"]  # in the order they came
    assert tax.genome("GCF_000005845.2") is None  # the sources disagree (562 and 83333)
    assert tax.genome("GCF_000005845.2", sources=["ncbi-assemblies", "gtdb:232"]).taxon.id == "562"
    assert tax.genome("GCF_000005845.2", sources="gtdb:232").taxon.id == "83333"
    assert tax.genome("GCF_000000002.1").taxon.id == "564"  # only GTDB has it


def test_ncbi_assembly_pairs() -> None:
    tax = omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=[("GCF_000005845.2", "83333"), ("GCA_1.1", "12")])
    assert tax.genome("GCF_000005845.2").taxon.id == "83333"
    assert tax.genome("GCA_1").taxon.id == "562"  # taxid 12 was merged into 562


def test_gtdb_taxonomy_and_genomes() -> None:
    tax = omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")])
    coli = tax["s__Escherichia coli"]
    assert (coli.name, coli.rank) == ("Escherichia coli", "species")
    assert [t.id for t in coli.lineage()][:3] == ["root", "d__Bacteria", "p__Pseudomonadota"]
    assert tax["d__Archaea"].parent.id == "root"
    assert "s__" not in tax  # empty ranks are skipped
    assert tax.genome("GCF_000005845.2").taxon == coli
    assert tax.genome("RS_gcf_000005845.9").taxon == coli  # database prefix, case and (as there is just one) version do not matter
    assert tax.genome("GCA_000005845.2") is None and tax.genome("GCA_000005845.2", gca_gcf=True).taxon == coli
    assert tax.genome("GCA_000000003.1").taxon.id == "g__Escherichia"  # no species: the deepest rank


def test_gtdb_links_and_translation() -> None:
    links = list(omnitax.loaders.gtdb_links("232", files=[DATA / "gtdb" / "bac120_metadata_r232.tsv"]))
    assert ("RS_GCF_000005845.2", "83333", "Escherichia coli str. K-12 substr. MG1655", "gtdb:232", "genome", None) in links
    assert all(link.node.isdigit() and link.source == "gtdb:232" for link in links)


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
        assert [(a, t) for a, t, *_ in omnitax.loaders.gtdb_links("232", files=files)] == VARIANTS[name]


def test_every_gtdb_release_has_urls_for_both_files() -> None:
    for version in omnitax.loaders._GTDB:
        taxonomy, metadata = (omnitax.loaders._gtdb_urls(version, m) for m in (False, True))
        assert len(taxonomy) == len(metadata) >= 1
        assert all(u.startswith(f"https://data.gtdb.ecogenomic.org/releases/release{version.split('.')[0]}/{version}") for u in taxonomy + metadata)


def test_gtdb_representatives_keep_only_the_representative_genomes() -> None:
    files = [DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv", "bac120_metadata_r232.tsv", "ar53_metadata_r232.tsv")]
    every = omnitax.load("gtdb", "232", files=files[:2])
    reps = omnitax.load("gtdb", "232", files=files, representatives=True)
    assert every.stats()["links"] == 5 and reps.stats()["links"] == 3  # r = t in the metadata: three genomes
    assert reps.genome("GCF_000005845.2").taxon.id == "s__Escherichia coli" and reps.genome("GCA_000000001.1") is None
    assert reps.stats()["nodes"] == every.stats()["nodes"]  # the tree is the same


def test_ncbi_assemblies_carry_the_organism_and_what_kind_of_assembly_they_are(tmp_path: Path) -> None:
    columns = ["GCF_000005845.2", "PRJ", "SAMN", "na", "reference genome", "511145", "562", "Escherichia coli str. K-12 substr. MG1655", "na", "na", "latest", "Complete Genome", "Major", "Full", "2013-09-26", "ASM584v2", "sub", "GCA_1.2", "identical", "https://x/GCF_000005845.2_ASM584v2/", "na", "assembly from type material", "na", "haploid", "bacteria", "4641652", "4641652", "50.8"]
    (tmp_path / "assembly_summary_refseq.txt").write_text("## header\n#assembly_accession\t...\n" + "\t".join(columns) + "\n")
    (tmp_path / "assembly_summary_genbank.txt").write_text("\t".join(["GCA_000000001.1", "", "", "", "", "562", "562", "Escherichia coli", "x"]) + "\n")   # a short line: only what it has
    rows = list(omnitax.loaders.ncbi_assemblies(cache_dir=tmp_path))
    assert rows[0][:5] == ("GCF_000005845.2", "511145", "Escherichia coli str. K-12 substr. MG1655", "ncbi-assemblies", "genome") and rows[1].name == "Escherichia coli" and rows[1].attrs == {"species_taxid": 562}
    assert rows[0].attrs == {  # na and empty are left out; the sizes, the GC and the FTP path are not kept (they would cost the file half its size again)
        "refseq_category": "reference genome", "species_taxid": 562, "version_status": "latest", "assembly_level": "Complete Genome", "release_type": "Major", "genome_rep": "Full",
        "seq_rel_date": "2013-09-26", "relation_to_type_material": "assembly from type material", "assembly_type": "haploid", "group": "bacteria",
    }
    tax = omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=[rows[0]._replace(node="562")])  # and they come out of a taxonomy with the link
    assert tax.genome("GCF_000005845.2").attrs["assembly_level"] == "Complete Genome"


def test_ncbi_division_and_genetic_code_tables_are_kept() -> None:
    meta = omnitax.load("ncbi", files=[DATA / "ncbi"]).meta
    assert meta["divisions"]["5"] == {"code": "PRI", "name": "Primates"}
    assert meta["genetic_codes"]["11"]["name"] == "Bacterial, Archaeal and Plant Plastid" and len(meta["genetic_codes"]["11"]["starts"]) == 64


# -- ported from multitax: real-format extracts (tests/data/multitax) ------------------------------------------------

MT = DATA / "multitax"
GTDB_FILES = ["gtdb/ar_taxonomy.tsv", "gtdb/bac_taxonomy.tsv"]


def names(taxa) -> list[str]:
    return [t.name for t in taxa]


@pytest.mark.parametrize(
    ("kind", "files"),
    [
        ("gtdb", GTDB_FILES),
        ("silva", ["silva.txt"]),
        ("custom", ["custom_ncbi_lineages.tsv", "custom_gtdb_lineages.tsv"]),
        ("ncbi", ["ncbi/nodes.dmp", "ncbi/names.dmp", "ncbi/merged.dmp"]),
        ("ott", ["ott/taxonomy.tsv", "ott/forwards.tsv", "ott/synonyms.tsv"]),
    ],
)
def test_plain_gzip_and_tarball_sources_load_the_same(kind: str, files: list[str], tmp_path: Path) -> None:
    import gzip

    def rows(paths):
        r = omnitax.load(kind, files=paths).store.rows()
        return sorted(r.nodes, key=lambda n: n.id), sorted(r.names), sorted(r.aliases, key=str), sorted(r.links)

    plain = [MT / f for f in files]
    zipped = []
    for f in plain:
        zipped.append(tmp_path / (f.name + ".gz"))
        zipped[-1].write_bytes(gzip.compress(f.read_bytes()))
    tarball = tmp_path / "all.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        for f in plain:
            tar.add(f, arcname=f"dump/{f.name}")
    assert len(rows(plain)[0]) > 1 and rows(plain) == rows(zipped) == rows([tarball])


def test_ncbi_names_of_every_class_and_clades() -> None:
    tax = omnitax.load("ncbi", files=[MT / "ncbi"])
    assert {t.name for t in tax.search("Xylariaceae")} == {"Xylariaceae", "Xylaria grammica"}  # the second by an "includes" name
    assert tax["715989"].rank == "clade" and tax["696749"].rank == "no rank" and tax["2759"].rank == "domain"
    assert (tax["1235230"].id, tax["1235908"].id) == ("459525", "363999")  # merged.dmp
    assert tax.stats()["aliases"] == 2 and "specified_species" not in tax["1329200"].attrs and tax["1329200"].attrs["genetic_code"] == 11  # an old taxdump: no new columns


def test_ott_synonyms_forwards_and_rank_quirks() -> None:
    tax = omnitax.load("ott", files=[MT / "ott"])
    assert tax["805080"].parent is None and tax["525972"].rank == "no rank - terminal"  # the root has no parent; ranks are kept as written
    assert (tax["5044012"].id, tax["391495"].id) == ("4603004", "391494")  # forwarded ids
    assert names(tax.search("Haemophilus sp. HK 85", match="exact")) == ["Haemophilus pittmaniae HK 85"]  # an "equivalent name"
    assert names(tax.search("CCUG 26672", match="substring")) == ["Haemophilus sputorum"] == names(tax.search("CCUG 26672"))  # an "includes" synonym, by a word of it
    assert len(tax.search("Haemophilus sp. CCUG")) == 5 and {t.id for t in tax.search("Haemophilus sp. CCUG", rank="species")} == {"4622", "4621", "158636", "391494", "788108"}


def test_silva_names_with_parentheses_and_hyphens() -> None:
    tax = omnitax.load("silva", files=[MT / "silva.txt"])
    family = tax["43183"]
    assert family.name == "Acidobacteriaceae (Subgroup 1)" and family.rank == "family"
    assert names(tax["50004"].lineage())[-3:] == ["Acidobacteriales", "Acidobacteriaceae (Subgroup 1)", "Acidipila-Silvibacterium"]
    assert tax["2"].parent.id == "root" and tax["11089"].parent.name == "Aenigmarchaeota"  # a class below a phylum, ids as SILVA numbers them


def test_gtdb_real_files_with_prefixes_suffixes_and_repeated_names() -> None:
    tax = omnitax.load("gtdb", "r", files=[MT / f for f in GTDB_FILES])
    assert tax.stats()["links"] == 16 and {t.name for t in tax.of_rank("domain")} == {"Archaea", "Bacteria"}
    assert tax.genome("GB_GCA_000341715.1").taxon == tax.genome("RS_GCF_000979595.1").taxon == tax["s__Methanosarcina mazei"]  # one species, two database prefixes
    assert tax["p__Firmicutes_A"].name == "Firmicutes_A" and tax["p__Firmicutes"].name == "Firmicutes"
    repeated = [tax[f"{p}__AABM5-125-24"] for p in "pcof"] + [tax["g__AABM5-125-24"]]  # one name at every rank, one node each
    assert [t.rank for t in repeated] == ["phylum", "class", "order", "family", "genus"] and names(repeated[-1].lineage())[-3:] == ["AABM5-125-24"] * 3
    assert tax.genome("GB_GCA_002127415.1").taxon.rank == "species" and tax.genome("RS_GCF_000478985.1").taxon.parent.name == "Peptoniphilus_B"


def test_custom_files_that_continue_each_other() -> None:
    tax = omnitax.load("custom", files=[MT / "custom_ncbi_lineages.tsv", MT / "custom_gtdb_lineages.tsv"])  # the second hangs below id 1
    assert names(tax["s__Acidithiobacillus thiooxidans"].lineage())[:3] == ["root", "Bacteria", "Proteobacteria"] and tax["1"].parent is None
    assert tax["GCF_018853795.1"].rank == "assembly" and tax["GCF_018853795.1"].parent.id == "s__Acidithiobacillus thiooxidans"
    assert tax["366602"].rank == "species" and tax["2"].rank == "superkingdom"  # ranks are free text for custom files
    assert tax["1"].parent is None and omnitax.load("custom", files=[MT / "unit_tree.tsv"])["1"].parent is None  # parent "0" names no node
