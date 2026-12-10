"""Every loader on real data: the subsets of ``tests/data/real`` (cut by ``scripts/make_test_data.py``, see the README there), offline.

The hand-written fixtures say what the code should do; these say what it does on the sources as they are: NCBI's merged and deleted ids, informal species,
homonyms, the assembly summaries' columns, GTDB's placeholder names, SILVA's, Greengenes2's and Open Tree's formats, an ICTV dump.  A translation computed on a
subset can differ from one on the full data (fewer genomes of the big species): each expectation below was checked against a full build of NCBI 2026-11-26
and GTDB 232 and says where the subset differs.
"""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

import omnitax
from omnitax import GTDB_RANKS, loaders
from omnitax.taxdump import taxid_hash

REAL = Path(__file__).parent / "data" / "real"


def gtdb_files(release: int, kind: str = "taxonomy") -> list[Path]:
    return [REAL / "gtdb" / f"r{release}" / f"{prefix}_{kind}_r{release}.tsv.gz" for prefix in ("ar53", "bac120")]  # the order of the release: archaea first


@pytest.fixture(scope="module")
def ncbi(tmp_path_factory):
    """NCBI 2026-11-26 as a dump (read from its tarball) with the assembly summaries of the genomes (RefSeq and GenBank, unzipped into a cache directory as the loader finds them)."""
    cache = tmp_path_factory.mktemp("summaries")
    for name in ("refseq", "genbank"):
        with gzip.open(REAL / "ncbi" / f"assembly_summary_{name}.txt.gz", "rb") as source, open(cache / f"assembly_summary_{name}.txt", "wb") as out:
            shutil.copyfileobj(source, out)
    return omnitax.load("ncbi", files=[REAL / "ncbi" / "new_taxdump.tar.gz"], assemblies=True, cache_dir=cache)


@pytest.fixture(scope="module")
def ncbi_linked(ncbi):
    """NCBI with the NCBI taxids of GTDB 232's genomes as links of a second source."""
    return ncbi.with_links(loaders.gtdb_links("232", files=gtdb_files(232, "metadata")), source="gtdb:232")


@pytest.fixture(scope="module")
def gtdb():
    return omnitax.load("gtdb", "232", files=gtdb_files(232))


@pytest.fixture(scope="module")
def gtdb226():
    return omnitax.load("gtdb", "226", files=gtdb_files(226))


# -- every loader -------------------------------------------------------------------


def test_every_loader_builds_from_its_real_files(ncbi, gtdb, gtdb226) -> None:
    silva = omnitax.load("silva", "ssu_138.2", files=[REAL / "silva" / "tax_slv_ssu_138.2.txt.gz"])
    greengenes = omnitax.load("greengenes", "2024.09", files=[REAL / "greengenes" / "2024.09.taxonomy.id.tsv.gz"])
    ott = omnitax.load("ott", "3.7.3", files=[REAL / "ott" / "ott3.7.3.tgz"])
    ictv = omnitax.load("taxdump", files=[REAL / "ictv" / "ictv-taxdump.tar.gz"])
    assert ncbi.version == "2026-11-26" and ncbi.stats()["nodes"] > 400 and ncbi.stats()["links"] > 1000  # the dump's date is its version
    assert gtdb.stats()["nodes"] > 900 and gtdb226.stats()["nodes"] > 500 and gtdb.stats()["links"] == 922 and gtdb226.stats()["links"] == 610
    assert silva.stats()["nodes"] > 300 and greengenes.stats()["nodes"] > 20 and ott.stats()["nodes"] > 150 and ictv.stats()["nodes"] > 20
    assert [t.name for t in silva.search("Pseudomonas", rank="genus")[0].lineage()] == ["root", "Bacteria", "Proteobacteria", "Gammaproteobacteria", "Pseudomonadales", "Pseudomonadaceae", "Pseudomonas"]
    assert silva.ranks["major_clade"] == 4 and "superkingdom" in silva.ranks and "domain" in silva.ranks  # SILVA's own ranks
    assert greengenes["g__Escherichia"].rank == "genus"
    assert next(greengenes.of_rank("species")).lineage_string().startswith("d__Archaea;p__Nanoarchaeota;c__Nanoarchaeia;o__Woesearchaeales_590;")  # Greengenes2 keeps GTDB's suffixes of names that are not monophyletic
    assert [t.name for t in ott.lookup(["Escherichia coli"])["Escherichia coli"][0].lineage()][-3:] == ["Enterobacteriaceae", "Escherichia-Shigella", "Escherichia coli"]
    assert [t.id for t in ott.roots()] == ["805080"] and ncbi.roots()[0].id == "1" and len(ncbi.roots()) == 1  # one root each: life, NCBI's 1
    assert [(t.name, t.rank) for t in ictv.lookup(["Betacoronavirus pandemicum"])["Betacoronavirus pandemicum"][0].lineage()][1:4] == [("Riboviria", "realm"), ("Orthornavirae", "kingdom"), ("Pisuviricota", "phylum")]
    for tax in (silva, greengenes, ott, ictv):
        tax.close()


def test_open_tree_links_to_the_ncbi_taxids_its_nodes_carry(ncbi) -> None:
    from omnitax.loaders import ott_ncbi_links

    ott = omnitax.load("ott", "3.7.3", files=[REAL / "ott" / "ott3.7.3.tgz"])
    ott = ott.with_links(ott_ncbi_links([REAL / "ott" / "ott3.7.3.tgz"], ncbi, source="ott:3.7.3/ncbi"))
    assert ott.stats()["links"] == 104  # of the subset's 180 ncbi: entries, 104 are taxids of this NCBI subset; the other 76 are not in it, and give no link
    coli = ott.links(["562"], kind="ncbi")["562"]
    assert coli.taxon.id == "474506" and coli.source == "ott:3.7.3/ncbi"  # Escherichia coli, as in NCBI's taxid 562
    assert ncbi.get("562").name == "Escherichia coli" and ott.translate("474506", ncbi).id == "562"
    ott.close()


def test_open_tree_forwards_and_homonyms(tmp_path) -> None:
    ott = omnitax.load("ott", "3.7.3", files=[REAL / "ott" / "ott3.7.3.tgz"])
    assert [t.id for t in ott.lookup(["Morus"])["Morus"]] == ["658501", "752683"]  # two genera of one name: the mulberries and the gannets
    assert ott.get("10213").name == ott.get("10210").name and ott.get("10213") == ott.get("10210")  # a forwarded id is the one it was replaced by
    assert [t.id for t in ott.search("Bacterium coli", match="exact")] == ["474506"]  # a synonym finds the species


# -- NCBI -----------------------------------------------------------------------------


def test_ncbi_ranks_names_and_tables(ncbi) -> None:
    coli = ncbi["562"]
    assert [t.name for t in coli.lineage()][-4:] == ["Enterobacterales", "Enterobacteriaceae", "Escherichia", "Escherichia coli"]
    assert [t.name for t in coli.lineage(["domain", "kingdom", "phylum"])] == ["Bacteria", "Pseudomonadati", "Pseudomonadota"]  # the 2024 kingdom
    assert {"domain", "kingdom", "realm"} <= set(ncbi.ranks) and "superkingdom" not in ncbi.ranks and ncbi["2"].rank == "domain"
    assert "acellular root" in ncbi.ranks and "cellular root" in ncbi.ranks  # the 2025 roots
    classes = {c for _, c in coli.names}
    assert {"name", "common name", "synonym", "equivalent name", "includes", "authority"} <= classes and ("E. coli", "common name") in coli.names
    assert ncbi.meta["divisions"]["0"] == {"code": "BCT", "name": "Bacteria"} and ncbi.meta["genetic_codes"]["11"]["name"] == "Bacterial, Archaeal and Plant Plastid"
    assert ncbi.uninformative == ("12908", "28384", "48479")


def test_ncbi_merged_and_deleted_ids(ncbi) -> None:
    assert ncbi.get("13137").id == "28248" and ncbi.get("135995").id == ncbi.get("135996").id == "77133"  # several old ids, one node
    assert ncbi.get("1028655") is None and ncbi.get("115") is None  # deleted
    aliases = dict(ncbi.store.rows().aliases)
    assert aliases["13137"] == "28248" and aliases["1028655"] is None
    assert ncbi.get("28248") is not None and "13137" in ncbi  # a merged id answers as the node it was merged into


@pytest.mark.parametrize("kind", ["sqlite", "remote"])
def test_real_ncbi_lineages_and_names_of_on_both_backends(ncbi, kind, tmp_path) -> None:
    from conftest import client_for_app

    from omnitax.remote import RemoteStore
    from omnitax.server import create_app

    path = tmp_path / "ncbi.sqlite"
    ncbi.save(str(path), fuzzy=False)
    tax = omnitax.open(path) if kind == "sqlite" else omnitax.Taxonomy(RemoteStore(client_for_app(create_app(path))))
    try:
        batch = ["562", "13137", "28248", "115", "1200751", "nope", 562, 13137, "562", tax["562"], tax["13137"]]
        for ranks in (None, GTDB_RANKS, ("domain", "kingdom", "phylum", "genus", "species")):
            assert tax.lineages(batch, ranks=ranks) == [tax[i].lineage(ranks) if tax.get(i) is not None else None for i in batch]
        assert tax.lineages(["13137"])[0] == tax["28248"].lineage()
        assert tax.lineages(["115", "nope"]) == [None, None]
        assert tax.names_of(batch) == [tax[i].names if tax.get(i) is not None else None for i in batch]
        assert tax.names_of(["13137"])[0] == tax["28248"].names
        assert tax.names_of(["115", "nope"]) == [None, None]
        assert tax.lineages([]) == [] and tax.names_of([]) == []
    finally:
        tax.close()


def test_ncbi_homonyms_and_unique_names(ncbi) -> None:
    assert [t.id for t in ncbi.lookup(["Morus"])["Morus"]] == ["3497", "37577"]  # a plant genus and a bird genus
    assert [t.id for t in ncbi.search("Morus <birds>", match="exact", classes=["unique name"])] == ["37577"]
    assert [t.id for t in ncbi.search("Morus <eudicots>", match="exact")] == ["3497"]
    assert ("Morus <birds>", "unique name") in ncbi["37577"].names


def test_informal_species_are_placeholders(ncbi) -> None:
    informal = [t for t in ncbi.of_rank("species") if t.attrs.get("specified_species") == 0]
    assert len(informal) > 100 and "uncultured archaeon" in {t.name for t in informal}
    uncultured = ncbi.lookup(["uncultured archaeon"])["uncultured archaeon"][0]
    assert uncultured.closest(["species"], formal=True) is None and uncultured.closest(["domain"], formal=True).name == "Archaea"  # it says nothing below its domain
    assert "environmental samples" in [t.name for t in uncultured.lineage()]  # under an uninformative node


def test_link_attributes_of_the_assembly_summaries(ncbi) -> None:
    k12 = ncbi.link("GCF_000005845.2")
    assert (k12.taxon.id, k12.taxon.name, k12.name) == ("511145", "Escherichia coli str. K-12 substr. MG1655", "Escherichia coli str. K-12 substr. MG1655")
    assert k12.attrs == {"assembly_level": "Complete Genome", "assembly_type": "haploid", "genome_rep": "Full", "group": "bacteria", "refseq_category": "reference genome", "release_type": "Major",
                         "seq_rel_date": "2013-09-26", "species_taxid": 562, "version_status": "latest"}
    twin = ncbi.link("GCA_000005845.2")  # the GenBank twin is a genome of its own
    assert twin.key == "GCA_000005845.2" and twin.taxon == k12.taxon and ncbi.link("GCF_000005845", gca_gcf=True) is None  # (two versions of one number: ambiguous across the databases)
    assert ncbi.link("GCF_000001405.40").attrs["group"] == "vertebrate_mammalian" and ncbi.link("GCF_000001405.40").taxon.name == "Homo sapiens"
    assert ncbi.link("GCF_000146045.2").attrs["species_taxid"] == 4932 and ncbi.link("GCF_000146045.2").taxon.name == "Saccharomyces cerevisiae S288C"
    assert ncbi.link("GCF_009858895.2").taxon.name == "Severe acute respiratory syndrome coronavirus 2" and ncbi.link("GCF_009858895.2").attrs["group"] == "viral"
    chosen = [g.key for g in ncbi.store.rows().links if (a := g.attrs) and a.get("refseq_category") == "reference genome" and a.get("assembly_level") == "Complete Genome" and g.key.startswith("GCF_")]
    assert "GCF_000005845.2" in chosen and "GCF_000001405.40" not in chosen  # the human one is not a complete genome of a bacterium


def test_a_genome_whose_taxid_was_merged_is_at_the_current_node(ncbi_linked) -> None:
    merged = dict(ncbi_linked.store.rows().aliases)
    rows = [g for g in loaders.gtdb_links("232", files=gtdb_files(232, "metadata")) if merged.get(g.node)]
    assert rows, "the subset keeps the genomes whose taxids were merged"
    assert all(ncbi_linked.link(g.key, sources="gtdb:232").taxon.id == merged[g.node] for g in rows[:10])


def test_ncbi_lineage_strings_can_be_filled(ncbi) -> None:
    """Real NCBI lineages have gaps (no phylum above an uncultured archaeon, no genus above a species of a family)."""
    assert ncbi["1200751"].lineage_string(fill=True) == "d__Bacteria;p__Bacillota;c__Clostridia;o__Eubacteriales;f__Oscillospiraceae;g__unclassified Oscillospiraceae genus;s__Ruminococcaceae bacterium P7"
    assert ncbi["115547"].lineage_string(fill=True) == "d__Archaea;" + ";".join(f"{rank[0]}__unclassified Archaea {rank}" for rank in GTDB_RANKS[1:6]) + ";s__uncultured archaeon"
    assert ncbi["1200751"].lineage_string() == "d__Bacteria;p__Bacillota;c__Clostridia;o__Eubacteriales;f__Oscillospiraceae;g__;s__Ruminococcaceae bacterium P7"
    assert ncbi["2"].lineage_string(fill=True) == "d__Bacteria;p__;c__;o__;f__;g__;s__"  # the ranks after the last named one are not its gaps
    assert ncbi["1200751"].lineage_string(prefixes=False, fill=True).split(";")[5] == "unclassified Oscillospiraceae genus"


def test_fill_is_the_text_of_taxonkit_for_every_node_but_two(ncbi) -> None:
    """``tests/data/real/ncbi/taxonkit-reformat-v0.20.0.tsv.gz`` is TaxonKit v0.20.0's ``reformat -F -T -P`` of every node of the subset (see the README there).
    Ours is the same text, but that an empty rank keeps its prefix (``g__``, TaxonKit writes nothing), and but for the realm Riboviria and the kingdom Orthornavirae,
    which have no named standard rank and which TaxonKit gives ``d__unclassified Viruses domain`` (``lineage_string`` is empty there: see its docstring)."""
    import re

    with gzip.open(REAL / "ncbi" / "taxonkit-reformat-v0.20.0.tsv.gz", "rt") as f:
        expected = dict(line.rstrip("\n").split("\t") for line in f)
    assert len(expected) == 461 == sum(1 for _ in ncbi.store.rows().nodes)
    different = {}
    for id, text in expected.items():
        ours = ";".join(re.sub(r"^[a-z]__$", "", part) for part in ncbi[id].lineage_string(fill=True).split(";"))
        if ours != text:
            different[id] = (ours, text)
    assert different == {
        "2559587": (";;;;;;", "d__unclassified Viruses domain;;;;;;"),
        "2732396": (";;;;;;", "d__unclassified Viruses domain;;;;;;"),
    }


# -- GTDB ---------------------------------------------------------------------------------


def test_gtdb_lineage_strings_and_placeholders(gtdb) -> None:
    k12 = gtdb.link("GCF_000005845.2")  # GTDB 232 puts K-12 in a species of its own: a placeholder name
    assert k12.taxon.lineage_string() == "d__Bacteria;p__Pseudomonadota;c__Gammaproteobacteria;o__Enterobacterales;f__Enterobacteriaceae;g__G047199095;s__G047199095 sp047199095"
    assert gtdb["g__Escherichia"].lineage_string() == "d__Bacteria;p__Pseudomonadota;c__Gammaproteobacteria;o__Enterobacterales;f__Enterobacteriaceae;g__Escherichia;s__"
    assert gtdb["o__Woesearchaeales"].lineage_string() == "d__Archaea;p__Nanobdellota;c__Nanobdellia;o__Woesearchaeales;f__;g__;s__"  # GTDB 232 renamed the phylum Nanoarchaeota (Greengenes2 has the old name); ranks below are empty slots


# the answers of `gtdb.translate(clade, ncbi, threshold=..., ranks=GTDB_RANKS, exclude=ncbi.uninformative)` with the defaults of the conversion (guard 0.3, cap) and, off, without abstention
# (the full data answers the same except where noted): clade, threshold -> (default abstention, abstention off)
TRANSLATIONS = [
    ("g__Arenimonas", 0.9, "Arenimonas", "Gammaproteobacteria"),  # 7 of 10 genomes of a species are informal species under the family: abstention says "the genus"
    ("g__Arenimonas", 0.8, "Arenimonas", "Gammaproteobacteria"),
    ("g__Ruminococcoides", 0.9, "Ruminococcus", "Clostridia"),
    ("g__Ruminococcoides", 0.8, "Ruminococcus", "Eubacteriales"),
    ("g__Thiolapillus", 0.9, "Sedimenticolaceae", "Gammaproteobacteria"),  # Thiolapillus is in NCBI's Sedimenticola, in the family Sedimenticolaceae
    ("g__Thiolapillus", 0.8, "Sedimenticola", "Sedimenticolaceae"),
    ("o__Aenigmatarchaeales", 0.9, "Archaea", "Archaea"),  # most of its genomes are filed under "Archaea" or the phylum: nothing finer is 0.9 sure
    ("o__Aenigmatarchaeales", 0.8, "Candidatus Aenigmatarchaeota", "Archaea"),  # the phylum at 0.8, with abstention
    ("g__Micavibrio", 0.9, "Micavibrio", "Micavibrio"),  # the default has cap: the species Micavibrio aeruginosavorus (the answer of guard 0.2 without cap) is finer than the genus asked
    ("g__Pseudomonas", 0.9, "Pseudomonas", "Pseudomonas"),
    ("o__Woesearchaeales", 0.9, "Archaea", "Archaea"),
    ("f__Micavibrionaceae", 0.9, "Bacteria", "Bacteria"),
    ("g__Escherichia", 0.9, "Enterobacteriaceae", "Enterobacteriaceae"),  # the subset keeps up to three genomes of each species: the full data answers Escherichia (0.96)
    ("g__Escherichia", 0.8, "Escherichia", "Escherichia"),
]


@pytest.mark.parametrize(("clade", "threshold", "default", "off"), TRANSLATIONS)
def test_gtdb_clades_into_ncbi_with_and_without_abstention(ncbi_linked, gtdb, clade, threshold, default, off) -> None:
    options = {"threshold": threshold, "ranks": GTDB_RANKS, "exclude": ncbi_linked.uninformative}
    assert gtdb.translate(clade, ncbi_linked, **options).name == default
    assert gtdb.translate(clade, ncbi_linked, threshold=threshold).name == default  # the bare call is the measured configuration: ladder and exclusion are defaults
    assert gtdb.translate(clade, ncbi_linked, min_informative=False, **options).name == off


def test_the_previous_default_is_one_argument_away(ncbi_linked, gtdb) -> None:
    """Until the owner's decision GTDB -> NCBI defaulted to guard 0.2 and no cap: ``min_informative=0.2, cap=False`` is that."""
    previous = {"min_informative": 0.2, "cap": False}
    assert gtdb.translate("g__Micavibrio", ncbi_linked, **previous).name == "Micavibrio aeruginosavorus"  # a species for a genus
    assert gtdb.translate("g__Micavibrio", ncbi_linked).name == "Micavibrio"
    for clade, threshold, name, _ in TRANSLATIONS:
        if clade != "g__Micavibrio" and threshold == 0.9:  # the other clades of the subset answer the same with both
            assert gtdb.translate(clade, ncbi_linked, **previous).name == gtdb.translate(clade, ncbi_linked).name == name


def test_placeholder_species_do_not_decide_a_clade(ncbi_linked, gtdb) -> None:
    placement = gtdb.translate("g__Arenimonas", ncbi_linked, details=True)  # nothing but the defaults
    assert placement.taxon.name == "Arenimonas" and placement.abstained > 20 and placement.support / placement.total > 0.95  # the informal species' votes abstain below their family
    plain = gtdb.translate("g__Arenimonas", ncbi_linked, details=True, min_informative=False)
    assert plain.taxon.name == "Gammaproteobacteria" and plain.abstained == 0
    bare = gtdb.translate("g__Arenimonas", ncbi_linked, details=True, ranks=(), exclude=())  # the defaults' ladder and exclusion turned off
    assert bare.taxon.name == "Gammaproteobacteria"  # without the ladder abstention has little to act on: the informal species are filed under unranked "unclassified X" nodes


def test_a_release_into_another_release(gtdb, gtdb226) -> None:
    assert gtdb.translate("g__Arenimonas", gtdb226, ranks=GTDB_RANKS).name == "Arenimonas"  # the shared genomes are the keys
    assert gtdb.translate("g__Escherichia", gtdb226).name == "Escherichia"
    assert gtdb.translate("f__Micavibrionaceae", gtdb226).name == "Micavibrionaceae"


# -- taxdumps -------------------------------------------------------------------------------


def lines_of(tar_path: Path, name: str) -> list[str]:
    import tarfile

    with tarfile.open(tar_path) as tar:
        return tar.extractfile(name).read().decode().splitlines()  # type: ignore[union-attr]


def test_taxdump_ids_of_the_gtdb_slice_are_those_of_gtdb_taxdump_r232(tmp_path) -> None:
    slice_ = REAL / "gtdb" / "gtdb-taxdump-r232-slice.tar.gz"
    gtdb = omnitax.load("gtdb", "232", files=gtdb_files(232))  # the genomes in the order of the release: the order matters where ids collide
    gtdb.write_taxdump(tmp_path)
    ours = {name: set((tmp_path / name).read_text().splitlines()) for name in ("nodes.dmp", "names.dmp", "taxid.map")}
    names = {line.split("\t|\t")[0]: line.split("\t|\t")[1] for line in lines_of(slice_, "names.dmp")}
    parent = {line.split("\t|\t")[0]: line.split("\t|\t")[1] for line in lines_of(slice_, "nodes.dmp")}
    rank = {line.split("\t|\t")[0]: line.split("\t|\t")[2] for line in lines_of(slice_, "nodes.dmp")}
    # a taxon whose id is not the hash of its rank and name was moved by a collision with a taxon of the full release that the subset does not have (and so are its children)
    moved = {i for i in names if i != "1" and rank[i] != "no rank" and int(i) != taxid_hash(rank[i], names[i])}
    skipped = moved | {i for i in names if parent[i] in moved}
    assert 0 < len(moved) <= 2
    for name in ("nodes.dmp", "names.dmp", "taxid.map"):
        expected = {line for line in lines_of(slice_, name) if (line.split("\t|\t")[0] if name != "taxid.map" else line.split("\t")[1].split(",")[0]) not in skipped}
        assert expected <= ours[name], f"{name}: {len(expected - ours[name])} of {len(expected)} lines of the real release are not reproduced, e.g. {sorted(expected - ours[name])[:2]}"
        assert len(expected) > 1500 or name == "taxid.map"
    assert len(ours["taxid.map"]) == 922 and len(skipped) <= 4  # 2 of the 922 genomes are under the moved species


def test_the_real_gtdb_taxdump_reads_back_as_a_taxonomy(tmp_path) -> None:
    taxdump = omnitax.load("taxdump", files=[REAL / "gtdb" / "gtdb-taxdump-r232-slice.tar.gz"])
    genome = taxdump.link("GCF_000005845.2")
    assert genome.taxon.rank == "no rank" and genome.taxon.name == "000005845" and genome.taxon.parent.name == "G047199095 sp047199095"  # a genome is a node named by its number
    assert [t.rank for t in genome.taxon.lineage()][-3:] == ["genus", "species", "no rank"]


def test_the_ncbi_subset_round_trips_through_a_taxdump(ncbi, tmp_path) -> None:
    ncbi.write_taxdump(tmp_path, kind="genome")
    back = omnitax.load("taxdump", files=[tmp_path])
    nodes = lambda tax: {r.id: (r.parent, r.rank, r.name) for r in tax.store.rows().nodes}  # noqa: E731
    assert nodes(back) == nodes(ncbi) and dict(back.store.rows().aliases) == dict(ncbi.store.rows().aliases)
    assert back.link("GCF_000005845.2").taxon.id == "511145" and back["37577"].names == ncbi["37577"].names


def test_aliases_of_release_226_in_232(gtdb, gtdb226, monkeypatch) -> None:
    """``gtdb:232+aliases:226`` on the real subsets: the 226 names that 232 no longer has and whose genomes went to one node of the same rank."""
    monkeypatch.setattr(loaders, "_download_all", lambda urls, cache_dir, progress, tmp, record: gtdb_files(226))  # the other release's files, offline
    new = omnitax.load("gtdb", "232", files=gtdb_files(232), aliases=["226"])
    assert dict(new.store.rows().aliases) == {"f__Sedimenticolaceae": "f__Chromatiaceae", "s__Ruminococcoides intestinalis": "s__Ruminococcoides intestinale_A"}
    record = new.provenance["aliases"]["gtdb:226"]
    assert (record["threshold"], record["min_genomes"], record["alias"], record["shared"]) == (0.7, 2, 2, 610) and "own rank" in record["rule"]
    assert [s.status for s in new.status(["f__Sedimenticolaceae", "f__Chromatiaceae", "g__Nowhere"])] == ["merged", "current", "not found"]
    assert new.get("s__Ruminococcoides intestinalis").id == "s__Ruminococcoides intestinale_A"
    for old, target in new.store.rows().aliases:  # what translate says, with the rule's own options: the alias is its answer, and no alias shadows a node
        answer = gtdb226.translate(old, gtdb, weight="leaf", threshold=0.7, ranks=(), exclude=(), min_informative=False, cap=True)
        assert answer is not None and answer.id == target and old not in gtdb and gtdb226[old].rank == new[target].rank
    merged = {c.id: c.into for c in gtdb226.diff(new) if c.change == "merged"}
    assert merged == {"f__Sedimenticolaceae": "f__Chromatiaceae", "s__Ruminococcoides intestinalis": "s__Ruminococcoides intestinale_A"}  # diff shows them as merges, not deletions
    plain = omnitax.load("gtdb", "232", files=gtdb_files(232))
    assert [c.change for c in gtdb226.diff(plain) if c.id == "f__Sedimenticolaceae"] == ["deleted"]
