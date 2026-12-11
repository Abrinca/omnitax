"""``annotate``: columns added to the rows of a table, on every store, and as a command."""

from __future__ import annotations

import logging

import pytest

from omnitax import cli
from omnitax.annotate import annotate


@pytest.fixture(scope="module")
def ncbi(backend):
    return backend("ncbi:current")


@pytest.fixture(scope="module")
def names(backend):
    return backend("names:t")


def test_by_id_follows_merged_ids_and_leaves_the_unknown_empty(ncbi, caplog) -> None:
    rows = [["a", "562"], ["b", "12"], ["c", "nope"], ["d", ""], ["e"], ["f", " 9606 "]]
    with caplog.at_level(logging.WARNING, logger="omnitax"):
        out = list(annotate(ncbi, rows, column=1, add=("id", "name", "rank", "genus", "lineage", "lineage_string")))
    coli = ["562", "Escherichia coli", "species", "Escherichia", "1|2|561|562", "d__Bacteria;p__;c__;o__;f__;g__Escherichia;s__Escherichia coli"]
    assert out == [["a", "562", *coli], ["b", "12", *coli], ["c", "nope", *[""] * 6], ["d", "", *[""] * 6], ["e", *[""] * 6], ["f", " 9606 ", "9606", "Homo sapiens", "species", "Homo", "1|2759|9605|9606", "d__Eukaryota;p__;c__;o__;f__;g__Homo;s__Homo sapiens"]]
    assert "annotate: 6 rows, 2 empty, 3 resolved (1 merged), 1 ids not found, 0 ambiguous" in caplog.text


def test_status_column_and_counts_of_merged_and_deleted_ids(backend, caplog) -> None:
    ncbi = backend("ncbi:current")
    with caplog.at_level(logging.INFO, logger="omnitax"):
        out = list(annotate(ncbi, [["562"], ["12"], ["777"], ["nope"], [""]], add=("id", "status")))
    assert out == [["562", "562", "current"], ["12", "562", "merged"], ["777", "", "deleted"], ["nope", "", "not found"], ["", "", ""]]
    assert "annotate: 5 rows, 1 empty, 2 resolved (1 merged), 1 deleted, 1 ids not found, 0 ambiguous (left empty)" in caplog.text
    with pytest.raises(ValueError, match="--by id"):
        list(annotate(ncbi, [["human"]], by="name", add=("status",)))


def test_lineage_string_can_be_filled(ncbi) -> None:
    out = list(annotate(ncbi, [["562"], ["561"]], add=("lineage_string",), fill=True))
    assert out[0][1] == "d__Bacteria;p__unclassified Bacteria phylum;c__unclassified Bacteria class;o__unclassified Bacteria order;f__unclassified Bacteria family;g__Escherichia;s__Escherichia coli"
    assert out[1][1].endswith("g__Escherichia;s__")  # nothing below the node itself
    assert next(annotate(ncbi, [["562"]], add=("lineage_string",)))[1].startswith("d__Bacteria;p__;")


def test_by_name_is_exact_and_homonyms_are_ambiguous(names, caplog) -> None:
    rows = [["human"], ["Homo sapiens"], ["Morus"], ["E. coli"], ["bakers yeast"], ["homo"], ["nothing"]]
    with caplog.at_level(logging.WARNING, logger="omnitax"):
        out = [r[1:] for r in annotate(names, rows, by="name", add=("id", "rank"))]
    assert out == [["2", "species"], ["2", "species"], ["", ""], ["13", "species"], ["7", "species"], ["3", "genus"], ["", ""]]  # Morus names two nodes
    assert "7 rows, 5 resolved, 1 names not found, 1 ambiguous" in caplog.text
    assert [r[1] for r in annotate(names, [["Morus"]], by="name", add=("id",), ambiguous="first")] == ["9"]  # the best: equal names, so the smaller id (by number)
    # within restricts --by name to selected branches, resolving cross-clade homonyms
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="omnitax"):
        scoped = [r[1:] for r in annotate(names, [["Morus"], ["E. coli"], ["bakers yeast"], ["Homo sapiens"]], by="name", add=("id", "rank"), within=["7", "10", "13"])]
    assert scoped == [["10", "genus"], ["13", "species"], ["7", "species"], ["", ""]]
    assert "4 rows, 3 resolved, 1 names not found, 0 ambiguous" in caplog.text


def test_by_genome_with_versions_and_sources(backend) -> None:
    multi = backend("multi:t")
    rows = [["GCF_000000001.1"], ["GCF_000000002.1"], ["RS_GCF_000000004.1"], ["GCF_9.1"]]
    assert [r[1] for r in annotate(multi, rows, by="link", add=("id",))] == ["X", "", "Z", ""]  # the sources disagree on the second
    assert [r[1] for r in annotate(multi, rows, by="link", add=("id",), ambiguous="first")] == ["X", "X", "Z", ""]
    assert [r[1] for r in annotate(multi, rows, by="link", add=("id",), sources=["B", "A"])] == ["X", "Y", "Z", ""]


def test_by_link_of_any_kind(backend) -> None:
    slv = backend("slv:t")
    rows = [["A16379.1.1485"], ["CP001251"], ["AB000001.9.9"], ["nope"]]
    assert [r[1] for r in annotate(slv, rows, by="link", kind="seq", add=("id",))] == ["S2", "S3", "S3", ""]  # a region, none, another region
    ncbi = backend("ncbi:current")
    assert [r[1] for r in annotate(ncbi, [["12"], ["564"]], by="link", kind="ncbi", add=("id",))] == ["562", "564"]  # a taxonomy's own ids, merged ones too
    assert [r[1] for r in annotate(slv, rows, by="link", add=("id",))] == [""] * 4  # genome is a kind of its own


def test_bad_options(ncbi) -> None:
    with pytest.raises(ValueError, match="cannot add nope"):
        list(annotate(ncbi, [["1"]], add=("nope",)))
    with pytest.raises(ValueError, match="by is one of"):
        list(annotate(ncbi, [["1"]], by="rank"))
    with pytest.raises(ValueError, match="within is for --by name"):
        list(annotate(ncbi, [["562"]], by="id", within="2"))
    with pytest.raises(KeyError):
        list(annotate(ncbi, [["Escherichia coli"]], by="name", within=["2", "nope"]))


def test_rows_are_looked_up_a_batch_at_a_time(ncbi, monkeypatch) -> None:
    calls = []
    status = ncbi.status
    monkeypatch.setattr(ncbi, "status", lambda ids: calls.append(len(list(ids))) or status(ids))
    out = list(annotate(ncbi, [[str(i % 3 + 561)] for i in range(25)], add=("name",), batch=10))
    assert len(out) == 25 and calls == [3, 3, 3]  # three batches, each asking for the distinct ids only


class TestCommand:
    @pytest.fixture(autouse=True)
    def db(self, ncbi_file, monkeypatch) -> None:
        monkeypatch.setenv("OMNITAX_DB", str(ncbi_file))
        monkeypatch.setenv("OMNITAX_TAXONOMY", "ncbi:current")

    def test_a_tsv_with_a_header(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.tsv"
        table.write_text("sample\tn\ns1\t562\ns2\t999\ns3\tnope\n")
        assert cli.main(["annotate", str(table), "--column", "sample", "--add", "name,genus"]) == 0  # sample is no taxon: all empty
        assert capsys.readouterr().out.splitlines()[0] == "sample\tn\tname\tgenus"
        assert cli.main(["annotate", str(table), "--column", "2", "--add", "id,genus"]) == 0
        captured = capsys.readouterr()
        assert captured.out.splitlines() == ["sample\tn\tid\tgenus", "s1\t562\t562\tEscherichia", "s2\t999\t999\tEscherichia", "s3\tnope\t\t"] and "3 rows, 2 resolved, 1 ids not found, 0 ambiguous" in captured.err

    def test_fill_is_for_the_lineage_string(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.tsv"
        table.write_text("n\n562\n")
        assert cli.main(["annotate", str(table), "--add", "lineage_string", "--fill"]) == 0
        assert capsys.readouterr().out.splitlines()[1] == "562,d__Bacteria;p__unclassified Bacteria phylum;c__unclassified Bacteria class;o__unclassified Bacteria order;f__unclassified Bacteria family;g__Escherichia;s__Escherichia coli"
        assert cli.main(["annotate", str(table), "--add", "lineage_string"]) == 0 and "p__;c__" in capsys.readouterr().out

    def test_csv_from_standard_input_into_a_file(self, tmp_path, monkeypatch, capsys) -> None:
        import io

        monkeypatch.setattr("sys.stdin", io.StringIO("Escherichia coli,1\nHomo sapiens,2\n"))
        out = tmp_path / "out.csv"
        assert cli.main(["annotate", "--by", "name", "--no-header", "--add", "id,species", "-o", str(out)]) == 0
        assert out.read_text().splitlines() == ["Escherichia coli,1,562,Escherichia coli", "Homo sapiens,2,9606,Homo sapiens"] and capsys.readouterr().out == ""
        monkeypatch.setattr("sys.stdin", io.StringIO("Morus,1\nEscherichia coli,2\nHomo sapiens,3\n"))
        scoped = tmp_path / "scoped.csv"
        assert cli.main(["annotate", "-t", "names:t", "--by", "name", "--within", "10,13", "--no-header", "--add", "id", "-o", str(scoped)]) == 0
        assert scoped.read_text().splitlines() == ["Morus,1,10", "Escherichia coli,2,13", "Homo sapiens,3,"]
        bad_out = tmp_path / "bad.csv"
        monkeypatch.setattr("sys.stdin", io.StringIO("562,1\n"))
        assert cli.main(["annotate", "--by", "id", "--within", "2", "--no-header", "-o", str(bad_out)]) == 1
        assert "within is for --by name" in capsys.readouterr().err and not bad_out.exists()

    def test_the_delimiter_can_be_given_and_a_missing_column_is_an_error(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.txt"
        table.write_text("id;x\n562;a\n")
        assert cli.main(["annotate", str(table), "--sep", ";", "--add", "rank"]) == 0 and capsys.readouterr().out == "id;x;rank\n562;a;species\n"
        assert cli.main(["annotate", str(table), "--sep", ";", "--column", "nope"]) == 1 and "no column 'nope' (the header has id, x)" in capsys.readouterr().err

    def test_a_column_of_superscript_digits_is_no_number(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.txt"
        table.write_text("id\n562\n")
        assert cli.main(["annotate", str(table), "--column", "²"]) == 1 and "no column '²'" in capsys.readouterr().err

    def test_added_columns_that_clash_with_the_header_get_a_prefix(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.tsv"
        table.write_text("id\tname\n562\tx\n")
        assert cli.main(["annotate", str(table), "--add", "id,rank,name"]) == 0
        assert capsys.readouterr().out == "id\tname\tomnitax_id\trank\tomnitax_name\n562\tx\t562\tspecies\tEscherichia coli\n"
        assert cli.main(["annotate", str(table), "--add", "id,rank", "--prefix", "tx_"]) == 0
        assert capsys.readouterr().out.splitlines()[0] == "id\tname\ttx_id\ttx_rank"

    def test_a_column_the_table_does_not_have_and_an_unknown_added_column_are_errors_before_any_output(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.tsv"
        table.write_text("sample\tn\ns1\t562\n")
        assert cli.main(["annotate", str(table), "--column", "5"]) == 1
        captured = capsys.readouterr()
        assert "column 5 does not exist: the header of" in captured.err and captured.out == ""
        table.write_text("s1\t562\n")
        assert cli.main(["annotate", str(table), "--no-header", "--column", "3"]) == 1 and "the first row of" in capsys.readouterr().err
        table.write_text("sample\tn\ns1\t562\n")
        out = tmp_path / "out.tsv"
        assert cli.main(["annotate", str(table), "--column", "2", "--add", "nope", "-o", str(out)]) == 1
        captured = capsys.readouterr()
        assert "cannot add nope" in captured.err and captured.out == "" and not out.exists()  # not even the header was written

    def test_a_table_that_is_not_utf8_is_a_clear_error(self, tmp_path, capsys) -> None:
        table = tmp_path / "latin.tsv"
        table.write_bytes("sample\tn\ncaf\xe9\t562\n".encode("latin-1"))
        assert cli.main(["annotate", str(table), "--column", "2"]) == 1
        assert f"{table} is not UTF-8 text" in capsys.readouterr().err
