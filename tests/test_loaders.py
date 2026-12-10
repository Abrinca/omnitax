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
        tax = omnitax.Taxonomy.build(rows)
    assert list(tax.store.link_sources) == ["ncbi-assemblies", "gtdb:232"]  # in the order they came
    assert tax.link("GCF_000005845.2") is None  # the sources disagree (562 and 83333)
    assert tax.link("GCF_000005845.2", sources=["ncbi-assemblies", "gtdb:232"]).taxon.id == "562"
    assert tax.link("GCF_000005845.2", sources="gtdb:232").taxon.id == "83333"
    assert tax.link("GCF_000000002.1").taxon.id == "564"  # only GTDB has it


def test_ncbi_assembly_pairs() -> None:
    tax = omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=[("GCF_000005845.2", "83333"), ("GCA_1.1", "12")])
    assert tax.link("GCF_000005845.2").taxon.id == "83333"
    assert tax.link("GCA_1").taxon.id == "562"  # taxid 12 was merged into 562


def test_gtdb_taxonomy_and_genomes() -> None:
    tax = omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")])
    coli = tax["s__Escherichia coli"]
    assert (coli.name, coli.rank) == ("Escherichia coli", "species")
    assert [t.id for t in coli.lineage()][:3] == ["root", "d__Bacteria", "p__Pseudomonadota"]
    assert tax["d__Archaea"].parent.id == "root"
    assert "s__" not in tax  # empty ranks are skipped
    assert tax.link("GCF_000005845.2").taxon == coli
    assert tax.link("RS_gcf_000005845.9").taxon == coli  # database prefix, case and (as there is just one) version do not matter
    assert tax.link("GCA_000005845.2") is None and tax.link("GCA_000005845.2", gca_gcf=True).taxon == coli
    assert tax.link("GCA_000000003.1").taxon.id == "g__Escherichia"  # no species: the deepest rank


def test_gtdb_links_and_translation() -> None:
    links = list(omnitax.loaders.gtdb_links("232", files=[DATA / "gtdb" / "bac120_metadata_r232.tsv"]))
    assert ("RS_GCF_000005845.2", "83333", "Escherichia coli str. K-12 substr. MG1655", "gtdb:232", "genome", None) in links
    assert all(link.node.isdigit() and link.source == "gtdb:232" for link in links)


def test_greengenes_skips_empty_ranks_and_keeps_shallow_leaves(tmp_path: Path) -> None:
    path = tmp_path / "2024.09.taxonomy.id.tsv"
    path.write_text(
        "Feature ID\tTaxon\n"
        "f1\td__Bacteria; p__Proteobacteria; c__Gammaproteobacteria; o__; f__; g__Escherichia; s__Escherichia coli\n"
        "f2\td__Bacteria; p__Firmicutes; c__; o__; f__; g__; s__\n"
        "f3\td__Bacteria; p__Proteobacteria; c__Gammaproteobacteria; o__; f__; g__Escherichia; s__Escherichia coli\n"
    )
    tax = omnitax.load("greengenes", files=[path])
    coli = tax["s__Escherichia coli"]
    assert [t.rank for t in coli.lineage()] == ["root", "domain", "phylum", "class", "genus", "species"]  # empty ranks are skipped
    assert tax["p__Firmicutes"].leaves() == [tax["p__Firmicutes"]]  # a feature that stops at the phylum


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
    assert reps.link("GCF_000005845.2").taxon.id == "s__Escherichia coli" and reps.link("GCA_000000001.1") is None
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
    assert tax.link("GCF_000005845.2").attrs["assembly_level"] == "Complete Genome"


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


def test_ott_sourceinfo_gives_links_to_ncbi_taxids(tmp_path: Path, caplog) -> None:
    """``ncbi:VALUE`` in ``sourceinfo`` is the link VALUE -> node, read against NCBI (``ott_ncbi_links``).  A retired taxid (``12``, merged into
    562) is followed to its current node.  A taxid that NCBI does not have, one that is not a taxid, and one that two OTT nodes come to are
    no links, and each gets a warning.  A taxid a node lists twice is one link; other labels are no links."""
    from omnitax.loaders import ott_ncbi_links

    head = "uid\t|\tparent_uid\t|\tname\t|\trank\t|\tsourceinfo\t|\tuniqname\t|\tflags\t|\n"
    rows = [
        "1\t|\t\t|\tlife\t|\tno rank\t|\tsilva:0,ncbi:1,gbif:0\t|\t\t|\t\t|\n",
        "2\t|\t1\t|\tBacteria\t|\tdomain\t|\tncbi:2,additions-1-2\t|\t\t|\t\t|\n",
        "3\t|\t2\t|\tEscherichia coli\t|\tspecies\t|\tncbi:564,gbif:9\t|\t\t|\t\t|\n",
        "4\t|\t2\t|\tEscherichia\t|\tgenus\t|\tncbi:561,ncbi:561\t|\t\t|\t\t|\n",  # 561 twice on one node: one link
        "5\t|\t2\t|\tHomo\t|\tgenus\t|\tncbi:7x\t|\t\t|\t\t|\n",  # not an integer: no link, and a warning
        "6\t|\t2\t|\tLeading\t|\tgenus\t|\tncbi:0562\t|\t\t|\t\t|\n",  # a leading zero is not NCBI's 562: no link, and a warning
        "7\t|\t2\t|\tShigella\t|\tgenus\t|\tncbi:12\t|\t\t|\t\t|\n",  # 12 is merged into 562: the link is 562 -> 7
        "8\t|\t2\t|\tUnknown\t|\tgenus\t|\tncbi:424242\t|\t\t|\t\t|\n",  # NCBI does not have it: no link, and a warning
        "9\t|\t2\t|\tTwo\t|\tgenus\t|\tncbi:999\t|\t\t|\t\t|\n",
        "10\t|\t2\t|\tThree\t|\tgenus\t|\tncbi:999\t|\t\t|\t\t|\n",  # 999 on two nodes: ambiguous, no link
    ]
    (tmp_path / "taxonomy.tsv").write_text(head + "".join(rows), encoding="utf-8")
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    with caplog.at_level("WARNING", logger="omnitax"):
        tax = omnitax.load("ott", "3.7.3", files=[tmp_path])
        tax = tax.with_links(ott_ncbi_links([tmp_path], ncbi, source="ott:3.7.3/ncbi"))
    assert "2 sourceinfo entries ncbi:VALUE have a value that is not a taxid" in caplog.text and "'7x'" in caplog.text and "'0562'" in caplog.text
    assert "1 NCBI taxids of the OTT nodes are not in the NCBI taxonomy" in caplog.text
    assert "1 NCBI nodes are carried by more than one OTT node" in caplog.text and "999" in caplog.text
    found = tax.links(["561", "2", "1", "564", "562", "999", "9"], kind="ncbi")
    assert set(found) == {"561", "2", "1", "564", "562"}  # 999 is ambiguous; 9 is gbif's
    assert (found["561"].taxon.id, found["561"].source) == ("4", "ott:3.7.3/ncbi")  # one node: a Linked
    assert found["562"].taxon.id == "7"  # the retired 12, followed to 562
    assert tax.stats()["links"] == 5


def test_a_blank_line_at_the_end_of_a_dump_or_of_forwards_is_ignored(tmp_path) -> None:
    import shutil

    for name, source in (("ncbi", DATA / "ncbi"), ("ott", MT / "ott")):
        copy = tmp_path / name
        shutil.copytree(source, copy)
        for file in copy.iterdir():
            file.write_text(file.read_text() + "\n\n")
        assert omnitax.load(name, files=[copy]).stats() == omnitax.load(name, files=[source]).stats()


def test_silva_names_with_parentheses_and_hyphens() -> None:
    tax = omnitax.load("silva", files=[MT / "silva.txt"])
    family = tax["43183"]
    assert family.name == "Acidobacteriaceae (Subgroup 1)" and family.rank == "family"
    assert names(tax["50004"].lineage())[-3:] == ["Acidobacteriales", "Acidobacteriaceae (Subgroup 1)", "Acidipila-Silvibacterium"]
    assert tax["2"].parent.id == "root" and tax["11089"].parent.name == "Aenigmarchaeota"  # a class below a phylum, ids as SILVA numbers them


def test_gtdb_real_files_with_prefixes_suffixes_and_repeated_names() -> None:
    tax = omnitax.load("gtdb", "r", files=[MT / f for f in GTDB_FILES])
    assert tax.stats()["links"] == 16 and {t.name for t in tax.of_rank("domain")} == {"Archaea", "Bacteria"}
    assert tax.link("GB_GCA_000341715.1").taxon == tax.link("RS_GCF_000979595.1").taxon == tax["s__Methanosarcina mazei"]  # one species, two database prefixes
    assert tax["p__Firmicutes_A"].name == "Firmicutes_A" and tax["p__Firmicutes"].name == "Firmicutes"
    repeated = [tax[f"{p}__AABM5-125-24"] for p in "pcof"] + [tax["g__AABM5-125-24"]]  # one name at every rank, one node each
    assert [t.rank for t in repeated] == ["phylum", "class", "order", "family", "genus"] and names(repeated[-1].lineage())[-3:] == ["AABM5-125-24"] * 3
    assert tax.link("GB_GCA_002127415.1").taxon.rank == "species" and tax.link("RS_GCF_000478985.1").taxon.parent.name == "Peptoniphilus_B"


def test_custom_files_that_continue_each_other() -> None:
    tax = omnitax.load("custom", files=[MT / "custom_ncbi_lineages.tsv", MT / "custom_gtdb_lineages.tsv"])  # the second hangs below id 1
    assert names(tax["s__Acidithiobacillus thiooxidans"].lineage())[:3] == ["root", "Bacteria", "Proteobacteria"] and tax["1"].parent is None
    assert tax["GCF_018853795.1"].rank == "assembly" and tax["GCF_018853795.1"].parent.id == "s__Acidithiobacillus thiooxidans"
    assert tax["366602"].rank == "species" and tax["2"].rank == "superkingdom"  # ranks are free text for custom files
    assert tax["1"].parent is None and omnitax.load("custom", files=[MT / "unit_tree.tsv"])["1"].parent is None  # parent "0" names no node


# -- wrong input is an error, not a wrong or empty taxonomy ----------------------------

GTDB = [DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")]
GTDB_META = [DATA / "gtdb" / n for n in ("bac120_metadata_r232.tsv", "ar53_metadata_r232.tsv")]


def test_representatives_need_the_metadata_files() -> None:
    with pytest.raises(ValueError, match="needs the metadata files"):
        omnitax.load("gtdb", "232", files=GTDB, representatives=True)
    with pytest.raises(ValueError, match="needs the metadata files"):  # a URL of your own: refused before anything is downloaded (this one is not reachable)
        omnitax.loaders.source("gtdb", "232", urls=["http://127.0.0.1:9/bac120_taxonomy_r232.tsv"], representatives=True).__enter__()
    assert omnitax.load("gtdb", "232", files=[*GTDB, *GTDB_META], representatives=True).stats()["links"] > 0


def test_only_metadata_files_are_no_taxonomy() -> None:
    with pytest.raises(ValueError, match="no taxonomy files"):
        omnitax.load("gtdb", "232", files=GTDB_META)


def test_nothing_representative_is_an_error(tmp_path) -> None:
    meta = tmp_path / "bac120_metadata_r232.tsv"
    meta.write_text("accession\tgtdb_representative\nRS_GCF_000005845.2\tf\n")
    with pytest.raises(ValueError, match="species representative"):
        omnitax.load("gtdb", "232", files=[*GTDB, meta], representatives=True)


def test_custom_rows_that_are_short_are_an_error_with_file_and_line(tmp_path) -> None:
    table = tmp_path / "t.tsv"
    table.write_text("r\t\tno rank\troot\nA\tr\tgenus\tAlpha\n\nshort\tr\n")
    with pytest.raises(ValueError, match=r"t\.tsv:4 has 2 columns, not the 4"):
        omnitax.load("custom", files=[table])
    table.write_text("id,parent,rank,name\nr,,no rank,root\nA,r,genus,Alpha\n")  # a wrong separator reads one column
    with pytest.raises(ValueError, match=r"t\.tsv:1 has 1 columns.*wrong separator"):
        omnitax.load("custom", files=[table])
    tax = omnitax.load("custom", files=[table], sep=",", header=True)  # the blank line of the first table was no problem; this one is right
    assert tax["A"].parent.id == "r" and tax.stats()["nodes"] == 2


def test_a_build_that_reads_no_nodes_is_an_error(tmp_path) -> None:
    empty = tmp_path / "empty.tsv"
    empty.write_text("")
    dump = tmp_path / "dump"
    dump.mkdir()
    for name in ("nodes.dmp", "names.dmp"):
        (dump / name).write_text("")
    for kind, files in (("custom", [empty]), ("ncbi", [dump]), ("gtdb", [empty]), ("silva", [empty]), ("greengenes", [empty])):
        with pytest.raises(ValueError, match=r"no .* nodes were read"):
            omnitax.load(kind, files=files)
    with pytest.raises(ValueError, match=r"no file names\.dmp among the files given"):  # a required file that is not there is named
        omnitax.load("ncbi", files=[empty])


def test_links_that_were_asked_for_and_are_none_are_an_error(tmp_path, monkeypatch) -> None:
    nolinks = tmp_path / "bac120_metadata_r232.tsv"
    nolinks.write_text("accession\tncbi_taxid\nRS_GCF_000005845.2\tnone\n")
    with pytest.raises(ValueError, match=r"\+gtdb:232: .* no genomes"):
        omnitax.load("ncbi", files=[DATA / "ncbi"], gtdb_links="232", link_files=[nolinks])
    monkeypatch.setattr(omnitax.loaders, "ncbi_assemblies", lambda *a: iter(()))
    with pytest.raises(ValueError, match=r"\+assemblies"):
        omnitax.load("ncbi", files=[DATA / "ncbi"], assemblies=True)


def test_specs_and_versions_are_checked_before_anything_is_read() -> None:
    check = omnitax.loaders.check_specs
    for bad, match in (("ncbi+gtdb:999", "gtdb version '999'"), ("gtdb:999", "gtdb version '999'"), ("nope", "unknown kind"), ("ncbi:march", "a date"), ("ncbi+gtdb:", "needs a GTDB version"), ("custom:mine", "--file custom=PATH"), ("silva:x", "silva version")):
        with pytest.raises(ValueError, match=match):
            check([bad])
    check(["custom:mine", "ncbi:whatever"], own=["custom", "ncbi"])  # files of your own: the version is a label
    check(["ncbi:2019-01-01+assemblies+gtdb:232", "gtdb:232+representatives", "silva", "custom:x"], own=["custom"])
    with pytest.raises(ValueError, match="gtdb version '999'"):  # not after NCBI has been parsed
        omnitax.loaders.source("ncbi", files=[DATA / "ncbi"], gtdb_links="999").__enter__()


def test_files_of_a_directory_and_duplicates(tmp_path) -> None:
    folder = tmp_path / "dump"
    folder.mkdir()
    for f in (DATA / "ncbi").iterdir():
        (folder / f.name).write_bytes(f.read_bytes())
    (folder / "old").mkdir()
    (folder / "old" / "nodes.dmp").write_text("garbage")  # a subdirectory is not entered
    assert omnitax.load("ncbi", files=[folder])["562"].name == "Escherichia coli"
    with pytest.raises(ValueError, match="two files are called"):
        omnitax.load("ncbi", files=[folder, DATA / "ncbi"])
    other = tmp_path / "other"
    other.mkdir()
    (other / "x.txt").write_text("a")
    with pytest.raises(FileNotFoundError, match="nope"):
        omnitax.load("custom", files=[tmp_path / "nope"])


def test_a_file_that_is_not_utf8_is_named(tmp_path) -> None:
    table = tmp_path / "latin.tsv"
    table.write_bytes("r\t\tno rank\tcaf\xe9\n".encode("latin-1"))
    with pytest.raises(ValueError, match=r"latin\.tsv is not UTF-8"):
        omnitax.load("custom", files=[table])


# -- aliases of GTDB releases ("the old name now means X") ----------------------------


def test_the_aliases_modifier_is_parsed_and_checked() -> None:
    assert omnitax.loaders.parse_spec("gtdb:232+aliases:226+aliases:214.1") == ("gtdb", "232", {"aliases": ["226", "214.1"]})
    assert omnitax.loaders.parse_spec("gtdb:232+representatives+aliases:226")[2] == {"representatives": True, "aliases": ["226"]}
    for bad, message in (("gtdb:232+aliases:", "needs a GTDB version"), ("gtdb:232+aliases:232", "another GTDB release"), ("gtdb:232+aliases:999", "another GTDB release"), ("ncbi+aliases:226", "unknown modifier")):
        with pytest.raises(ValueError, match=message):
            omnitax.loaders.check_spec(bad)
    omnitax.loaders.check_spec("gtdb:232+aliases:226")


def _release(entries: list[tuple[str, str]]):
    """``(nodes, links)`` of a GTDB release from ``(accession, lineage)`` rows, as the taxonomy files give them."""
    rows = omnitax.loaders._lineages(entries, ";", links=True)
    return list(rows.nodes), list(rows.links)


def test_an_old_name_that_is_gone_gets_an_alias_and_one_that_exists_never_does() -> None:
    top = "d__B;p__P;c__C;o__O;f__F"
    new_nodes, new_links = _release(
        [(f"RS_GCF_00000000{i}.1", f"{top};g__G1;s__S{i}") for i in range(1, 6)]  # five genomes of g__G1, in five species
        + [("RS_GCF_000000020.2", f"{top};g__G3;s__U1"), ("RS_GCF_000000021.1", f"{top};g__G3;s__U2")]
    )
    old = (
        [(f"RS_GCF_00000000{i}.1", f"{top};g__Old;s__O{i}") for i in range(1, 6)]  # g__Old: all five genomes are in g__G1 now (the genus was renamed)
        + [("RS_GCF_000000020.1", f"{top};g__G1;s__V1"), ("RS_GCF_000000021.1", f"{top};g__G1;s__V2")]  # g__G1 exists in the new release, but these genomes are in g__G3 now
    )
    aliases, counts = omnitax.loaders.gtdb_aliases(new_nodes, new_links, old)
    assert aliases == {"g__Old": "g__G1"}  # the species have one genome each: too few; g__G1 and the ranks above exist, so they are no aliases
    assert counts == {"shared": 7, "exist": 6, "alias": 1, "few": 7, "split": 0}  # exist: d p c o f and g__G1; few: the species O1-O5, V1 and V2
    from omnitax.store import Rows

    new = omnitax.Taxonomy.build(Rows(new_nodes, links=new_links, aliases=list(aliases.items())), "gtdb", "new")
    assert new.status(["g__Old", "g__G1", "g__Nowhere"])[0].status == "merged" and new.get("g__Old").id == "g__G1"
    assert [s.status for s in new.status(["g__Old", "g__G1", "g__Nowhere"])] == ["merged", "current", "not found"]  # a node wins over an alias: status of g__G1 is current


def test_the_rule_wants_enough_genomes_and_enough_of_the_weight() -> None:
    top = "d__B;p__P;c__C;o__O;f__F"
    new_nodes, new_links = _release([(f"GCF_0000000{i:02d}.1", f"{top};g__{'X' if i < 9 else 'Y'};s__{'X' if i < 9 else 'Y'}{i}") for i in range(1, 13)])
    # old genus A: 4 species, 3 of them (weight 3 of 4 = 75 %) now in g__X, one in g__Y  -> more than 0.7: an alias
    # old genus B: 3 species, 2 in g__X, one in g__Y (66.7 %) -> split, no alias
    # old genus C: one species with one genome -> too few genomes
    old = [("GCF_000000001.1", f"{top};g__A;s__a1"), ("GCF_000000002.1", f"{top};g__A;s__a2"), ("GCF_000000003.1", f"{top};g__A;s__a3"), ("GCF_000000009.1", f"{top};g__A;s__a4")]
    old += [("GCF_000000004.1", f"{top};g__B;s__b1"), ("GCF_000000005.1", f"{top};g__B;s__b2"), ("GCF_000000010.1", f"{top};g__B;s__b3")]
    old += [("GCF_000000006.1", f"{top};g__C;s__c1")]
    aliases, counts = omnitax.loaders.gtdb_aliases(new_nodes, new_links, old)
    assert aliases["g__A"] == "g__X" and "g__B" not in aliases and "g__C" not in aliases
    assert counts["split"] >= 1 and counts["few"] >= 1  # g__B; s__c1 and the species with one genome each
    assert "s__a1" not in aliases and "s__c1" not in aliases  # one genome each: too few


def test_a_genome_whose_version_changed_is_still_the_same_genome() -> None:
    top = "d__B;p__P;c__C;o__O;f__F"
    new_nodes, new_links = _release([("RS_GCF_000000001.2", f"{top};g__New;s__n1"), ("RS_GCF_000000002.2", f"{top};g__New;s__n2")])
    _, counts = omnitax.loaders.gtdb_aliases(new_nodes, new_links, [("RS_GCF_000000001.1", f"{top};g__Old;s__o1"), ("GB_GCA_000000002.1", f"{top};g__Old;s__o2")])
    assert counts["shared"] == 1  # GCF_000000001.1 finds the one stored version of its number; a GCA_ accession is another genome
    new_nodes, new_links = _release([("RS_GCF_000000001.2", f"{top};g__New;s__n1"), ("RS_GCF_000000001.3", f"{top};g__New;s__n2"), ("RS_GCF_000000002.1", f"{top};g__New;s__n3")])
    _, counts = omnitax.loaders.gtdb_aliases(new_nodes, new_links, [("RS_GCF_000000001.1", f"{top};g__Old;s__o1")])
    assert counts["shared"] == 0  # two stored versions of the number: ambiguous, the genome does not vote


def test_ott_sourceinfo_takes_a_very_long_digit_string_without_crashing(tmp_path: Path) -> None:
    """A long digits-only value (no leading zero) is a taxid like any other: no exception (``int()`` refuses such strings, so neither the check
    nor the sort uses it), and an overlaid non-numeric target id in NCBI sorts cleanly too."""
    from omnitax import Taxonomy
    from omnitax.loaders import ott_ncbi_links
    from omnitax.store import Rec, Rows

    long_id = "1" * 5000
    head = "uid\t|\tparent_uid\t|\tname\t|\trank\t|\tsourceinfo\t|\tuniqname\t|\tflags\t|\n"
    row = f"1\t|\t\t|\tlife\t|\tno rank\t|\tncbi:{long_id},ncbi:562,ncbi:99\t|\t\t|\t\t|\n"
    (tmp_path / "taxonomy.tsv").write_text(head + row, encoding="utf-8")
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    tax = omnitax.load("ott", "3.7.3", files=[tmp_path]).with_links(ott_ncbi_links([tmp_path], ncbi))
    assert tax.stats()["links"] == 1
    custom_ncbi = Taxonomy.build(Rows([Rec("1", None, "no rank", "life"), Rec(long_id, "1", "species", "Long"), Rec("custom_node", "1", "species", "Custom")], aliases=[("99", "custom_node")]), "ncbi", "1")
    assert [link.key for link in ott_ncbi_links([tmp_path], custom_ncbi)] == [long_id, "custom_node"]


def test_silva_sequence_links_meet_ncbi_through_the_shared_accessions(tmp_path: Path, caplog) -> None:
    """The SILVA and ENA taxmaps (header, then ``acc, start, stop, path, name, taxid``): a key is a link on each side, a taxid that NCBI does
    not have (or is not a number) gives no link and one warning, and the SILVA node answers with the NCBI node that holds most of its keys."""
    from omnitax import Taxonomy
    from omnitax.loaders import ena_seq_links, silva_seq_links
    from omnitax.store import Rec, Rows

    head = "primaryAccession\tstart\tstop\tpath\tname\ttaxid\n"
    silva_map = tmp_path / "taxmap_slv_ssu_ref_nr_138.2.txt"
    silva_map.write_text(head + "A1\t1\t100\tBacteria;\tx\t2\nA2\t1\t100\tBacteria;\tx\t2\n")
    ena_map = tmp_path / "taxmap_embl-ebi_ena_ssu_ref_nr99_138.2.txt"
    ena_map.write_text(head + "A1\t1\t100\tp\tn\t562\nA2\t1\t100\tp\tn\t561\nA3\t1\t100\tp\tn\tabc\nA4\t1\t100\tp\tn\t999\n")

    silva = Taxonomy.build(Rows([Rec("1", None, "no rank", "root"), Rec("2", "1", "genus", "Escherichia")]), "silva", "ssu_138.2")
    ncbi = Taxonomy.build(Rows([Rec("1", None, "no rank", "life"), Rec("561", "1", "genus", "Escherichia"), Rec("562", "561", "species", "Escherichia coli")]), "ncbi", "2026-11-26")
    assert [link.key for link in silva_seq_links([silva_map])] == ["A1.1.100", "A2.1.100"]
    with caplog.at_level("WARNING", logger="omnitax"):
        ncbi = ncbi.with_links(ena_seq_links([ena_map], ncbi))
    assert "2 sequences have an NCBI taxid that the NCBI taxonomy does not have" in caplog.text
    silva = silva.with_links(silva_seq_links([silva_map]))
    assert silva.translate("2", ncbi).id == "561"  # half of the keys on 562, half on 561: the genus is the deepest node above the threshold


def test_gtdb_ssu_hits_give_genome_links_to_silva_above_an_identity_cut(tmp_path: Path) -> None:
    """GTDB's metadata: a genome links to the SILVA node of its best SSU hit when that sequence is in the SILVA taxmap and the identity is
    at least the cut (``none`` and an unknown sequence give nothing)."""
    from omnitax.loaders import gtdb_silva_links

    taxmap = tmp_path / "taxmap_slv_ssu_ref_nr_138.2.txt"
    taxmap.write_text("primaryAccession\tstart\tstop\tpath\tname\ttaxid\nA1\t1\t100\tBacteria;\tx\t2\nA2\t1\t100\tBacteria;\tx\t3\n")
    metadata = tmp_path / "bac120_metadata_r232.tsv"
    metadata.write_text(
        "accession\tssu_silva_blast_subject_id\tssu_silva_blast_perc_identity\n"
        "RS_GCF_1.1\tA1.1.100\t98.5\n"
        "RS_GCF_2.1\tA2.1.100\t96.0\n"
        "RS_GCF_3.1\tnone\tnone\n"
        "RS_GCF_4.1\tZ9.1.100\t99.0\n"
    )
    links = [(link.key, link.node, link.kind) for link in gtdb_silva_links([metadata], [taxmap])]
    assert links == [("RS_GCF_1.1", "2", "genome"), ("RS_GCF_2.1", "3", "genome")]
    assert [link.key for link in gtdb_silva_links([metadata], [taxmap], min_identity=97.0)] == ["RS_GCF_1.1"]
