"""The NCBI taxonomy file and its objects, on a small synthetic taxdump (see conftest.py)."""

from __future__ import annotations

import pytest

from omnitax.taxdb import TaxDb, TaxDbError, build_taxdb
from omnitax.taxonomy import Taxonomy, TaxonNotFound


@pytest.fixture(scope="module")
def db(taxdb_path) -> TaxDb:
    return TaxDb(taxdb_path)


class TestBuild:
    def test_info(self, db: TaxDb) -> None:
        info = db.info()
        assert info["taxa"] == 9 and info["names"] == 14
        assert info["merged"] == 1 and info["deleted"] == 1 and info["fuzzy"] is True
        assert info["genetic_codes"][-1] == {
            "id": 11,
            "abbreviation": None,
            "name": "Bacterial, Archaeal and Plant Plastid",
            "amino_acids": "B" * 64,
            "starts": "M" * 64,
        }
        assert {d["code"] for d in info["divisions"]} >= {"BCT", "PRI"}

    def test_refuses_to_overwrite_and_leaves_no_partial_file(self, tarball, tmp_path) -> None:
        out = tmp_path / "t.sqlite"
        build_taxdb(out, taxdump=tarball)
        with pytest.raises(TaxDbError, match="exists"):
            build_taxdb(out, taxdump=tarball)
        build_taxdb(out, taxdump=tarball, force=True, fuzzy=False)
        assert TaxDb(out).info()["fuzzy"] is False
        assert [p.name for p in tmp_path.iterdir()] == ["t.sqlite"]

    def test_bad_tarball(self, tmp_path) -> None:
        bad = tmp_path / "bad.tar.gz"
        bad.write_bytes(b"not a tarball")
        with pytest.raises(TaxDbError):
            build_taxdb(tmp_path / "x.sqlite", taxdump=bad)
        assert not (tmp_path / "x.sqlite").exists()

    def test_not_a_taxonomy_file(self, tmp_path) -> None:
        other = tmp_path / "other.sqlite"
        other.write_bytes(b"")
        with pytest.raises(TaxDbError):
            TaxDb(other)
        with pytest.raises(TaxDbError, match="not found"):
            TaxDb(tmp_path / "missing.sqlite")


class TestQueries:
    def test_nodes_carry_every_field(self, db: TaxDb) -> None:
        node = db.nodes([562])[0]
        assert node["name"] == "Escherichia coli" and node["rank"] == "species"
        assert (node["genetic_code_id"], node["mito_genetic_code_id"]) == (11, 0)
        assert node["hidden"] is True and node["parent"] == 561
        yeast = db.nodes([4932])[0]
        assert (yeast["genetic_code_id"], yeast["mito_genetic_code_id"]) == (1, 3)
        assert yeast["plastid_genetic_code_id"] == 11 and yeast["division_id"] == 2
        assert db.nodes([2])[0]["unique_name"] == "Bacteria <bacteria>"

    def test_merged_unknown_and_deleted(self, db: TaxDb) -> None:
        merged, unknown, deleted = db.nodes([12, 424242, 777])
        assert merged["taxid"] == 562 and merged["merged_from"] == 12
        assert unknown is None and deleted is None

    def test_lineage_runs_root_first(self, db: TaxDb) -> None:
        names = [step["name"] for step in db.lineage([562])[0]]
        assert names == ["root", "Bacteria", "Escherichia", "Escherichia coli"]
        assert db.lineage([1])[0] == [{"taxid": 1, "name": "root", "rank": "no rank"}]
        assert db.lineage([424242]) == [None]

    def test_children_and_descendants(self, db: TaxDb) -> None:
        direct = db.children(561)
        assert [t["taxid"] for t in direct["taxa"]] == [550, 562] and not direct["truncated"]
        everything = db.children(1, descendants=True)
        assert len(everything["taxa"]) == 8  # the root is not its own descendant
        species = db.children(1, descendants=True, rank="species")
        assert {t["taxid"] for t in species["taxa"]} == {550, 562, 9606, 4932}
        assert db.children(1, descendants=True, limit=3)["truncated"] is True
        assert db.children(424242)["taxa"] is None

    def test_names(self, db: TaxDb) -> None:
        classes = {n["name_class"] for n in db.names([562])[0]}
        assert classes == {"scientific name", "common name", "synonym", "authority"}
        assert db.names([424242]) == [None]

    def test_lookup_is_exact_and_case_insensitive(self, db: TaxDb) -> None:
        results = db.lookup(["escherichia COLI", "E. coli", "Bacteria <bacteria>", "Escherich"])
        assert [m["taxid"] for m in results[0]["matches"]] == [562]
        assert results[1]["matches"][0]["name_class"] == "common name"
        assert results[1]["matches"][0]["scientific_name"] == "Escherichia coli"
        assert [m["taxid"] for m in results[2]["matches"]] == [2]
        assert results[3]["matches"] == []

    def test_prefix_search(self, db: TaxDb) -> None:
        hits = db.search("escherichia")
        assert [h["taxid"] for h in hits] == [561, 562, 550]  # the exact name, then the shortest
        assert db.search("escherichia", rank="species")[0]["taxid"] == 562
        assert db.search("") == []

    def test_digits_complete_the_taxid(self, db: TaxDb) -> None:
        hits = db.search("56")
        assert [h["taxid"] for h in hits] == [561, 562]
        assert {h["name_class"] for h in hits} == {"taxid"}
        assert hits[0]["scientific_name"] == "Escherichia" and hits[0]["rank"] == "genus"
        assert hits[0]["name"] == hits[0]["scientific_name"]
        assert [h["taxid"] for h in db.search("562")] == [562]  # exact, nothing longer exists
        assert db.search("562")[0]["score"] == 1.0 and db.search("56")[0]["score"] < 1.0
        assert [h["taxid"] for h in db.search("9")] == [9605, 9606]  # no taxid 9; 96xx
        assert [h["taxid"] for h in db.search("5", rank="species")] == [550, 562]
        assert [h["taxid"] for h in db.search("1")] == [1]
        assert [h["taxid"] for h in db.search("0562")] == [562] and db.search("0") == []
        assert db.search("99999999999") == [] and db.search("424242") == []
        assert db.search("5", limit=1)[0]["taxid"] == 550 and len(db.search("5", limit=1)) == 1
        # fuzzy is irrelevant for digits
        assert db.search("56", fuzzy=True) == hits

    def test_an_old_merged_taxid_completes_to_its_replacement(self, db: TaxDb) -> None:
        hit = db.search("12")[0]
        assert (hit["taxid"], hit["name_class"], hit["name"]) == (562, "merged taxid", "12")
        assert hit["scientific_name"] == "Escherichia coli" and hit["score"] == 1.0
        assert db.search("12", rank="genus") == []

    def test_fuzzy_search_tolerates_typos(self, db: TaxDb) -> None:
        assert db.search("escherichia colli", fuzzy=True)[0]["taxid"] == 562
        assert db.search("saccharomyces cerevisae", fuzzy=True)[0]["taxid"] == 4932
        assert db.search("homo sapien", fuzzy=True, rank="species")[0]["taxid"] == 9606
        assert db.search("bacterum coli", fuzzy=True)[0]["name_class"] == "synonym"
        assert db.search("qqqqqq zzzzzz", fuzzy=True) == []
        # typos in two words, one of them short; the words in another order
        assert db.search("eschrichia cli", fuzzy=True)[0]["taxid"] == 562
        assert db.search("coli escherichia", fuzzy=True)[0]["taxid"] == 562

    def test_fuzzy_needs_its_index(self, tarball, tmp_path) -> None:
        out = tmp_path / "plain.sqlite"
        build_taxdb(out, taxdump=tarball, fuzzy=False)
        with pytest.raises(TaxDbError, match="fuzzy"):
            TaxDb(out).search("escherichia", fuzzy=True)

    def test_a_replaced_file_is_picked_up(self, tarball, tmp_path) -> None:
        out = tmp_path / "live.sqlite"
        build_taxdb(out, taxdump=tarball, fuzzy=False)
        live = TaxDb(out)
        assert live.nodes([562])[0]["name"] == "Escherichia coli"
        build_taxdb(out, taxdump=tarball, force=True, fuzzy=True)
        assert live.search("escherichia colli", fuzzy=True)[0]["taxid"] == 562


class TestObjects:
    @pytest.fixture
    def tax(self, taxdb_path) -> Taxonomy:
        return Taxonomy.connect(db=taxdb_path)

    def test_taxon_fields(self, tax: Taxonomy) -> None:
        taxon = tax.taxid(562)
        assert (taxon.name, taxon.rank, taxon.parent_taxid) == ("Escherichia coli", "species", 561)
        assert (taxon.genetic_code_id, taxon.mito_genetic_code_id) == (11, 0)
        assert taxon.genetic_code()["name"].startswith("Bacterial")
        assert taxon.genetic_code("mito") is None  # 0 = unspecified
        assert tax.taxid(4932).genetic_code("mito")["name"] == "Yeast Mitochondrial"
        assert (taxon.division_code, taxon.division_name) == ("BCT", "Bacteria")
        assert repr(taxon) == "<Taxon 562 Escherichia coli (species)>" and int(taxon) == 562
        with pytest.raises(ValueError):
            taxon.genetic_code("nonsense")

    def test_tree(self, tax: Taxonomy) -> None:
        taxon = tax.taxid(562)
        assert taxon.parent.name == "Escherichia" and tax.taxid(1).parent is None
        assert taxon.at_rank("genus").taxid == 561 and taxon.at_rank("phylum") is None
        assert taxon.tax_at_rank("species") == taxon and taxon.depth == 3
        assert [t.taxid for t in taxon.lineage()] == [1, 2, 561, 562]
        assert [t.taxid for t in tax.taxid(561).children()] == [550, 562]
        assert {t.taxid for t in tax.taxid(1).descendants("species")} == {550, 562, 9606, 4932}

    def test_merged_unknown_and_errors(self, tax: Taxonomy) -> None:
        old = tax.taxid(12)
        assert old.taxid == 562 and old.merged_from == 12
        assert tax.taxid(562).merged_from is None  # the new id is not marked
        assert tax.get(424242) is None
        with pytest.raises(TaxonNotFound):
            tax.taxid(424242)
        with pytest.raises(ValueError):
            tax.taxid("abc")
        assert tax.taxid("562") == tax.taxid(562)

    def test_names_and_search(self, tax: Taxonomy) -> None:
        assert [t.taxid for t in tax.by_name("e. coli")] == [562]
        lookup = tax.lookup(["human", "nobody"])
        assert lookup["human"][0].taxon.taxid == 9606 and lookup["nobody"] == []
        hit = tax.search("escherichia colli", fuzzy=True)[0]
        assert hit.taxon.taxid == 562 and 0.9 < hit.score <= 1
        assert tax.search("eschericia", fuzzy=True, rank="genus")[0].taxon.taxid == 561
        assert {n["name_class"] for n in tax.taxid(562).names()} >= {"synonym"}
        by_id = tax.search(56)  # an int works, too
        assert [m.taxon.taxid for m in by_id] == [561, 562] and by_id[0].name_class == "taxid"
        old = tax.search("12")[0]
        assert (old.name, old.name_class, old.taxon.taxid) == ("12", "merged taxid", 562)

    def test_batch_fetch_and_cache(self, taxdb_path) -> None:
        calls = []

        class Counting(TaxDb):
            def nodes(self, taxids):
                calls.append(list(taxids))
                return super().nodes(taxids)

        tax = Taxonomy(Counting(taxdb_path))
        assert [t.taxid for t in tax.taxids([562, 561, 562, 424242][:3])] == [562, 561, 562]
        tax.taxid(562)
        assert calls == [[562, 561]]
